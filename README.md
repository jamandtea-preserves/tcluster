# tcluster

**An AI/ML development cluster on AWS EKS, published as a reference.** Snapshot of June 2026,
archived, not maintained.

**Before deploying:** this is a historical snapshot, including some inherited floating image
references. Review and update the full set of services and dependencies for your environment;
the versions here are not current deployment recommendations. See
[snapshot versions and deployment updates](docs/snapshot.md).

tcluster is how a team of two engineers ran GPU infrastructure for AI development: model serving,
LLM gateways, tracing, experiment tracking, batch and training jobs, and applications that create
GPU workloads at runtime. Almost every part is upstream open-source software. What we wrote is the
composition: which parts, how they depend on each other, the conventions that let a workload ask
for a GPU without knowing the hardware, and the record of what happened when the design met real
GPU capacity.

We think of it as a distribution, in the Linux sense. Read it for its choices. Borrow the parts you
need. We don't expect anyone to deploy it as-is, but [running-it.md](docs/running-it.md) says what
that would take.

Release preparation removes LiteLLM in favor of Bifrost, keeps Phoenix as an optional example,
and includes a generic private [Homepage portal](docs/guides/09-homepage.md). The
[Tailscale setup guide](docs/guides/10-tailscale.md) explains how another organization supplies
its own tailnet, policy, credentials and hostnames.

## What You Can Learn Here

- **Layered Pulumi stacks** in Python, with component resources and stack references, and the
  boundary where Pulumi hands off to ArgoCD. [docs/pulumi.md](docs/pulumi.md)
- **GPU capacity on EKS, in practice.** All-spot, spot exhaustion, capacity blocks, a region selling
  out of H100s, on-demand instances, and finally scaling standing GPU to zero. Spend fell by about
  90%. [docs/timeline.md](docs/timeline.md), [docs/decisions/013](docs/decisions/013-gpu-capacity-strategy.md)
- **Fair sharing of scarce GPUs** with NVIDIA KAI Scheduler: queues, priority classes, quotas, and
  a placement scheme where workloads ask for a VRAM range, never an instance type.
  [docs/decisions/014](docs/decisions/014-workload-placement-labels-taints.md)
- **Scale-from-zero model serving** with KServe (no Knative), SGLang and vLLM, and a shared model
  cache on EFS.
- **Private by default.** Every service on a Tailscale hostname; public routes only through a
  gateway, with auth.
- **One toolchain for people and coding agents**, from a Nix flake, with secrets from Pulumi ESC.
  [docs/nix.md](docs/nix.md)
- **What went wrong.** Five incident write-ups and a lessons doc. [docs/LESSONS.md](docs/LESSONS.md),
  [docs/rca/](docs/rca/)

## The Layers

| Layer | What it is | Where |
|---|---|---|
| Cloud | VPC, DNS, container registry, shared file storage, managed Postgres and Redis | `infra/tcluster-cloud-core`, `infra/tcluster-cloud-persistence` |
| Cluster | EKS, CPU and GPU node groups, GPU Operator, KAI Scheduler, Cluster Autoscaler | `infra/tcluster-cluster-core` |
| Platform | Networking, secrets, monitoring, KEDA, KServe, Argo Workflows | `infra/tcluster-cluster-platform` |
| Delivery | ArgoCD, installed by Pulumi and pointed at `gitops/` | `infra/tcluster-cluster-gitops` |
| Shared services | Model serving, LLM gateways, tracing, experiment tracking, in-cluster builds | `gitops/` |
| Applications | Things built on all of the above | their own repos, or `gitops/` |

The full component list, and which parts we just assembled versus composed with a point of view, is
in [docs/distribution.md](docs/distribution.md).

## Follow a GPU Pod

1. A developer adds `gitops/inference/sglang/<model>/` (a Kustomize overlay) and pushes.
2. An ArgoCD ApplicationSet finds the new directory and creates a KServe InferenceService.
3. The first request arrives. KServe asks for a pod with `nvidia.com/gpu: 1`, a VRAM range in its
   node affinity, `schedulerName: kai-scheduler` and a queue label.
4. KAI queues the pod against everything else that wants a GPU. No GPU node exists, so the pod is
   pending.
5. The Cluster Autoscaler sees the pending pod, checks it against each GPU node group's template
   (this is why node groups pre-declare `nvidia.com/gpu.memory`), and launches a node.
6. The GPU Operator labels the node and installs the device plugin. KAI places the pod.
7. The model loads from the shared EFS cache, not from the internet.
8. The service gets a tailnet hostname. Its LLM calls are traced to Phoenix; its metrics reach
   Grafana.
9. When traffic stops, the pod scales to zero, the node goes idle, and the autoscaler removes it.

## Building Applications on It

[docs/app-contract.md](docs/app-contract.md) lists what an application on tcluster can assume:
GPU nodes, hardware selection by VRAM, fair sharing, a shared model cache, workspace volumes,
object storage, Argo Workflows, secrets, private and public routes. Our image-generation platform
was built this way; it is published separately as an example of an application on this
distribution.

## Repository Map

```
infra/            Pulumi: five stacks and the components they share
gitops/           ArgoCD: platform pieces, inference models, shared services
observability/    Grafana dashboards for GPUs, scheduling, inference and gateways
docs/             distribution, app contract, Pulumi, Nix, running it, lessons, timeline,
                  decision records, incident write-ups, guides, runbooks
flake.nix         the toolchain (see docs/nix.md); deps.toml lists the tools
justfile          the operator commands
```

## Suggested Reading Order

1. [docs/distribution.md](docs/distribution.md): what's in it and why.
2. [docs/timeline.md](docs/timeline.md) and [docs/LESSONS.md](docs/LESSONS.md): what happened.
3. `infra/tcluster-cluster-core/Pulumi.example.yaml`: the node groups, with comments recording
   why each looks the way it does.
4. [docs/decisions/](docs/decisions/), starting with 013, 014 and 017.
5. [docs/pulumi.md](docs/pulumi.md), then the stacks in `infra/`.

## Status and Support

This is an archive. Nobody monitors issues or reviews pull requests, and the cluster it describes
no longer runs. Versions are pinned as of June 2026 and will age. Placeholders such as
`example.com`, `your-org` and `<ACCOUNT_ID>` mark everything you would have to supply.

## Provenance

Built at Jam & Tea Studios between January and June 2026 by J Aaron Farr and the Jam & Tea
engineering team, with Claude Code, and released by Jam & Tea Studios, Inc. under the Apache
License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
