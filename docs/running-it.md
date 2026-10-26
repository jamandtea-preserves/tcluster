# If You Want to Run This Anyway

tcluster is published as a reference, not a product. Nobody maintains it, and it was built for
one team's AWS account. You'll learn more by reading it and borrowing the parts you need than by
deploying all of it. If you do want to bring it up, this is what you'd end up with and what it
takes.

## What You End Up With

- An EKS cluster with always-on CPU nodes (ARM and x86) and GPU node groups that sit at zero
  until a workload asks for a GPU.
- The NVIDIA GPU Operator, KAI Scheduler with critical / standard / backfill queues, and the
  Cluster Autoscaler.
- KServe (Standard mode, no Knative) and KEDA, serving open models with SGLang or vLLM, scaled to
  zero when idle.
- A shared EFS file system for model weights and workspace volumes.
- Tailscale for private access to every service; Envoy Gateway, cert-manager and external-dns
  for the few public routes.
- External Secrets reading from Pulumi ESC.
- Grafana Alloy shipping metrics, logs and traces (Grafana Cloud in our setup), plus DCGM GPU
  metrics.
- Argo Workflows, ArgoCD syncing `gitops/`, and the shared services in `gitops/services/`
  (LLM gateways, Phoenix, MLflow, BuildKit).

## What You Need First

- **An AWS account with GPU quota** in your region, for the instance types in
  `infra/tcluster-cluster-core/Pulumi.example.yaml`. GPU availability varies by region and
  changes over time; check it before you plan around a type (see `docs/timeline.md`).
- **Pulumi**: a Pulumi Cloud account, or a self-managed state backend. Pulumi ESC is how we
  handled secrets; you can substitute stack config secrets.
- **A Tailscale tailnet** with an OAuth client for the Kubernetes operator.
- **A domain** you can delegate a subdomain of to Route 53.
- **Optional:** Grafana Cloud (or your own Prometheus/Loki/Tempo), a GitHub token for ArgoCD to
  read your fork.
- **Tools**: Nix and direnv, or the tools listed in `deps.toml` installed by hand
  (see [nix.md](nix.md)).

## Configure

1. **Fork the repo.** ArgoCD syncs from git, so it needs a repo you control. Replace
   `https://github.com/your-org/tcluster` in `gitops/clusters/dev/*.yaml` and in the gitops stack
   config.
2. **Copy each stack's example config:**
   `cp infra/<stack>/Pulumi.example.yaml infra/<stack>/Pulumi.dev.yaml`, then fill in:
   - `cloud-core`: domain, VPC CIDR, ECR repositories.
   - `cloud-persistence`: Aurora and ElastiCache sizes, or turn them off.
   - `cluster-core`: your AWS principals (`access_entries`), node groups and instance types,
     availability zones that offer your GPU types.
   - `cluster-platform`: ACME email, which networking parts to enable.
   - `cluster-gitops`: your fork's URL, GitHub org and bot user.
   - every stack: `your-org/...` stack references.
3. **Secrets.** Create the ESC environments described in [pulumi.md](pulumi.md)
   (`<org>/tcluster/default` and `<org>/tcluster/dev`), or set the same values with
   `pulumi config set --secret`. The `ExternalSecret` manifests under `gitops/` list the key
   paths each service expects.
4. **Placeholders.** Search the tree for `example.com`, `your-org`, `example-tcluster-`
   (bucket names) and `<ACCOUNT_ID>` (IRSA role annotations) and replace them.

## Bring It Up

In this order; each stack reads the one before it. Times are what we saw.

| Step | Command | Time |
|---|---|---|
| 1 | `just cloud-up` (cloud-core) | ~5 min |
| 2 | `pulumi -C infra/tcluster-cloud-persistence up` | ~10 min |
| 3 | `just cluster-up` (cluster-core) | 15–20 min |
| 4 | `just platform-up` (cluster-platform) | 10–15 min |
| 5 | `just gitops-up` (cluster-gitops, installs ArgoCD) | ~5 min |

Then ArgoCD syncs `gitops/`. `just cluster-status` and `just argocd-status` show where things are.
To start a model, set `spec.predictor.minReplicas: 1` in its overlay under
`gitops/inference/<engine>/<model>/`, commit to your fork and let ArgoCD sync it. Return it to 0
when finished. The old `inference-up` recipe is not included; see
[Starting a Model](guides/05-accessing-services.md#starting-a-model).

## What It Costs

At AWS list prices in us-east-1, June 2026. Check current prices.

- **Idle** (no GPU nodes): roughly **$550/month**. That's the EKS control plane, four always-on
  CPU nodes, a NAT gateway, a load balancer and EFS. Aurora Serverless and ElastiCache add a
  little on top.
- **GPU**, only while a workload runs: from about $1–1.50/hour for an L40S spot instance
  (g6e.2xlarge) up to several dollars an hour for on-demand 96 GB cards.

GPU nodes scale to zero, but a model pinned to `minReplicas: 1`, a stuck pod, or a forgotten
workspace keeps one running. Watch the GPU dashboard.

## Tear It Down

Reverse order: gitops, platform, cluster-core, cloud-persistence, cloud-core. Scale GPU workloads
to zero first. After the last stack, check for load balancers, EBS volumes and ENIs that Kubernetes
created outside Pulumi; they are not deleted automatically, and orphaned EBS volumes keep
billing.

## What This Doesn't Cover

Production hardening, more than one environment, upgrades of a running cluster, multi-region,
and anything compliance-related. `docs/decisions/` includes a draft hardening list we never got
to.
