# How We Used Pulumi

tcluster is built from five Pulumi stacks, written in Python, plus a library of component
resources they share. This doc explains the layout, the conventions, and what we learned. For the
order to bring the stacks up, see [running-it.md](running-it.md).

## Stacks Are Layers

Each stack is one layer, and each layer reads what it needs from the layer below with a
`StackReference`. Nothing reaches up.

| Stack (`infra/…`) | Creates | Reads from |
|---|---|---|
| `tcluster-cloud-core` | VPC, subnets, DNS zone, ECR repositories, EFS | — |
| `tcluster-cloud-persistence` | Aurora Serverless v2 (Postgres), ElastiCache (Redis) | cloud-core |
| `tcluster-cluster-core` | EKS, node groups, GPU Operator, KAI Scheduler, Cluster Autoscaler, Prometheus CRDs | cloud-core |
| `tcluster-cluster-platform` | Networking (Tailscale, Envoy Gateway, cert-manager, external-dns, ALB controller), monitoring, External Secrets, workload IAM roles (IRSA), KEDA, KServe, Argo Workflows | cluster-core, cloud-core, cloud-persistence |
| `tcluster-cluster-gitops` | ArgoCD, pointed at `gitops/` | cluster-core |

Why layers rather than one stack:

- **Blast radius.** A change to monitoring can't touch the VPC. `pulumi up` on the platform
  stack only ever plans platform resources.
- **Speed.** A preview of the stack you're working on takes seconds, not minutes.
- **Different lifetimes.** The cloud layer changes a few times a year; the platform layer
  changes weekly. You can tear down and rebuild the cluster without touching storage or DNS.

The cost is that cross-stack values (the VPC ID, the kubeconfig, the EFS ID) must be exported
deliberately and read by name. We found that a feature: the exports are the interface between
layers.

## Components Hold the Logic; Stacks Assemble

`infra/components/` holds one Python package per concern (`tcluster-cluster-eks`,
`tcluster-cluster-gpu`, `tcluster-cluster-networking`, …). Each is a Pulumi `ComponentResource`
that takes an `args` dict and creates everything for its concern as children. A stack's
`__main__.py` reads config, creates components in dependency order and wires outputs between them.

Stacks import components by adding their directories to `sys.path`. It's crude, but it means a
component change is picked up by the next `pulumi up` with no packaging step. (We tried
generating multi-language component SDKs; nothing used them, so they're not in this repo.)

## Config Is Data; Secrets Are Elsewhere

- **Structured stack config.** Node groups, access entries, chart versions and feature flags are
  objects in `Pulumi.<stack>.yaml`, read with `config.get_object(...)`. Adding a GPU node group is
  a config change, not a code change. Each stack ships a `Pulumi.example.yaml` to copy.
- **The comments in config are documentation.** `infra/tcluster-cluster-core/Pulumi.example.yaml`
  records why each node group looks the way it does. Some of the most useful lessons in the repo
  are there.
- **Secrets come from Pulumi ESC.** Tokens (AWS, Tailscale, Grafana, GitHub, Pulumi) live in ESC
  environments, not in stack config and not in git. A stack lists its environment under
  `environment:` and Pulumi opens it at run time.

We used two environments per cluster:

| Environment | Holds | Usable |
|---|---|---|
| `<org>/tcluster/default` | Base credentials needed to create infrastructure | Always |
| `<org>/tcluster/dev` | Imports `default`, plus the kubeconfig, pulled from the cluster-core stack's outputs with `fn::open::pulumi-stacks` | Once cluster-core exists |

So `esc run <org>/tcluster/dev -- kubectl get nodes` works on any machine with ESC access, with no
kubeconfig on disk. The `justfile` wraps this.

Inside the cluster, the External Secrets Operator reads the same ESC environments, so laptops,
Pulumi and pods share one source of truth.

## Pulumi Builds What Workloads Depend On; ArgoCD Deploys Workloads

Pulumi installs everything with a Helm chart or a CRD that workloads rely on. Its last act is to
install ArgoCD and point it at `gitops/`. From then on, services, inference models and examples
are deployed by committing to git. The boundary keeps `pulumi up` from fighting with ArgoCD over
the same objects.

## Gotchas

Each of these cost us at least an afternoon. The RCAs in `docs/rca/` have the details.

- **Helm chart upgrades don't update images by themselves.** Charts default `image.tag` to the
  chart's `appVersion`, but Helm's three-way merge keeps the previously rendered tag. Set
  `image.tag` explicitly in the values you pass from Pulumi, and check running images after an
  upgrade.
- **Prefer `helm.v3.Release` over `Chart` for charts with CRDs.** `Release` uses the Helm SDK,
  which handles CRDs and hooks. `Chart` renders client-side, so new CRDs may not exist yet when
  it renders. Deleting a CRD can also garbage-collect custom resources a chart hook created.
- **`None` is not "absent".** Python `None` in a values dict becomes YAML `null`. Omit the key.
- **A duplicate key in a Python dict literal silently wins.** We lost GPU Operator tolerations
  this way. Tolerations for its DaemonSets go under `daemonsets.tolerations`.
- **`pulumi refresh` then `up` can fight the Cluster Autoscaler** over node group sizes. Ignore
  changes to `desiredSize` on autoscaled groups.
- **Services in front of DaemonSets** need the `pulumi.com/skipAwait: "true"` annotation, or
  Pulumi waits for endpoints during rolling updates and times out.
- **CRD API version removals need a coordinated rollout.** If a chart upgrade stops serving an
  API version (External Secrets dropping `v1beta1`), the GitOps manifests using the new version
  must land in git first, or ArgoCD can't sync.
- **Pin everything.** Exact chart versions, exact image tags, with the date pinned in a comment.

## Tooling

Each stack is a `uv` project (`runtime.options.toolchain: uv` in `Pulumi.yaml`), so Pulumi creates
and syncs the virtualenv itself. Python and `uv` come from the Nix shell; see [nix.md](nix.md).
