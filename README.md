# tcluster

**An AI/ML development cluster on AWS EKS, published as a reference.** 

tcluster is a snapshot (June 2026) of the development and production AI/ML
kubernetes cluster used by [Jam & Tea Studios](https://jamandtea.studio) for AI-native game development and
online services. You can think of it as an opinionated cluster distribution
specifically for AI/ML dev and prod work, including: model serving, LLM
gateways, optional tracing, experiment tracking, batch and training jobs, and
applications that create GPU workloads at runtime. Almost every part is upstream
open-source software. What we wrote is the composition: which parts, how they
depend on each other, the conventions that let a workload ask for a GPU without
knowing the hardware, and a record of some lessons learned.

![tcluster layers, bottom to top: Cloud, Cluster, Platform and Delivery, built by five Pulumi stacks; Shared AI services, Agents and workflows, and Applications, deployed from git by ArgoCD. A Nix toolchain, Pulumi ESC secrets, coding agents and Grafana Cloud span every layer.](docs/images/stack.svg)

There are two stories here. One is the cluster itself: what it
takes to host and manage your own models, open-weight or proprietary, for
internal use or as a service for your applications. Managing a cluster
with GPUs is not trivial, but it is also not as hard as some people think. That
said, the costs are real, so we share them. The other is AI coding in DevOps:
most of tcluster was written and operated with coding agents, and the decision
records, incident write-ups and lessons show how that went.

We are releasing it as a reference implementation for others to learn from. Read
it for its choices. Point your agents at it. Borrow the parts you
need. The ideas carry over to another cloud or a home lab: point your agents at tcluster and
ask them to build the parts you want for yours. We don't expect anyone to deploy it as-is, but [running-it.md](docs/running-it.md) says what
that would take.

Release preparation removes LiteLLM in favor of Bifrost as the LLM gateway, keeps Phoenix as an
opt-in example, and includes a generic private [Homepage portal](docs/guides/09-homepage.md). The
[Tailscale setup guide](docs/guides/10-tailscale.md) explains how another organization supplies
its own tailnet, policy, credentials and hostnames.

**Before deploying:** first, don't. Again, this is a historical snapshot. Images that floated in the running cluster
(the inference runtimes and KServe) are pinned here to the nearest tagged releases, which are not
the builds we ran. If you are determined to deploy, review and update the full set of services and dependencies for your
environment; the versions here are not current deployment recommendations. See
[snapshot versions and deployment updates](docs/snapshot.md).

## What You Can Learn Here

- **Layered Pulumi stacks** in Python, with component resources and stack references, and the
  boundary where Pulumi hands off to ArgoCD. [docs/pulumi.md](docs/pulumi.md)
- **GPU capacity on EKS, in practice.** All-spot, spot exhaustion, capacity blocks, a region selling
  out of H100s, on-demand instances, and finally scaling standing GPU to zero. [docs/timeline.md](docs/timeline.md), [docs/decisions/013](docs/decisions/013-gpu-capacity-strategy.md)
- **Fair sharing of scarce GPUs** with NVIDIA KAI Scheduler: queues, priority classes, quotas, and
  a placement scheme where workloads ask for a VRAM range, never an instance type (in practice,
  only image generation did, and it was a bit of a hack).
  [docs/decisions/014](docs/decisions/014-workload-placement-labels-taints.md)
- **Model serving on GPU nodes that scale from zero** with KServe (no Knative), SGLang and vLLM,
  and a shared model cache on EFS. Models are started and stopped by a commit.
- **Private by default.** Every service on a Tailscale hostname; public routes only through a
  gateway, with auth.
- **One toolchain for people and coding agents**, from a Nix flake, with secrets from Pulumi ESC.
  [docs/nix.md](docs/nix.md)
- **Working with coding agents.** How the cluster was built and run with agents, the
  guardrails that made that safe enough, and the failures we saw. [docs/LESSONS.md](docs/LESSONS.md#working-with-agents),
  [AGENTS.md](AGENTS.md)
- **What went wrong.** Five incident write-ups and a lessons doc. [docs/LESSONS.md](docs/LESSONS.md),
  [docs/rca/](docs/rca/)

## What's In It

| Feature | What it covers | Start with |
|---|---|---|
| GPU capacity and scheduling | Spot and on-demand GPU node groups that sit at zero, and the record of the capacity blocks that came before them; KAI queues and priorities; placement by VRAM range (used in practice only by the image-generation platform) | `infra/tcluster-cluster-core/Pulumi.example.yaml`, `gitops/platform/kai-queues/`, [timeline](docs/timeline.md), decisions [013](docs/decisions/013-gpu-capacity-strategy.md), [014](docs/decisions/014-workload-placement-labels-taints.md), [017](docs/decisions/017-gpu-capacity-queue-budget.md) |
| GitOps with ArgoCD | Pulumi installs ArgoCD and hands off; ApplicationSets discover services and models from directories | `infra/tcluster-cluster-gitops`, `gitops/clusters/dev/`, [gitops/README.md](gitops/README.md) |
| LLM model serving | KServe runtime templates for SGLang and vLLM, one overlay per model, a shared model cache, and Bifrost as a single OpenAI-compatible URL in front of in-cluster models and Bedrock | `gitops/platform/kserve-runtimes/`, `gitops/inference/`, `gitops/services/bifrost/`, guides [04](docs/guides/04-gpu-workloads.md), [08](docs/guides/08-model-cache.md), [12](docs/guides/12-bifrost-inference.md) |
| Experiments | MLflow tracking, backed by Aurora and S3 | `gitops/services/mlflow/` |
| Batch and training jobs | Argo Workflows. The templates here start and stop models through git; training workflows were created by applications at runtime | `gitops/services/argo-workflows/`, [decision 005](docs/decisions/005-argo-workflows-gpu-lifecycle.md) |
| Event pipeline | HTTP or direct writes to Redis Streams, batched to S3 by Bento, queried with DuckDB | `services/event-bridge/`, `gitops/services/bento-receiver/`, [guide 14](docs/guides/14-event-pipeline.md) |
| Running your own services | Add a directory and push: private tailnet hostname, secrets from Pulumi ESC, public routes through Envoy Gateway with auth, in-cluster image builds | [app contract](docs/app-contract.md), [gitops/README.md](gitops/README.md), guides [05](docs/guides/05-accessing-services.md), [06](docs/guides/06-external-api-gateway.md), [11](docs/guides/11-container-registries.md), [13](docs/guides/13-dynamic-workloads.md) |
| Observability | Grafana Alloy for metrics, logs and traces; dashboards for GPUs, scheduling, inference and the gateway | `observability/dashboards/`, [guide 07](docs/guides/07-observability.md) |
| Image generation | A ComfyUI platform that creates GPU pools at runtime | Published separately; see [Building Applications on It](#building-applications-on-it) |

## How It's Built

The cluster has the seven layers pictured at the top. Pulumi builds the first four, in order, from five stacks; the rest is
deployed from git by ArgoCD.

| Layer | What it is | Where |
|---|---|---|
| Cloud | VPC, DNS, container registry, shared file storage, managed Postgres and Redis, object storage, Bedrock access | `infra/tcluster-cloud-core`, `infra/tcluster-cloud-persistence` |
| Cluster | EKS, CPU and GPU node groups, GPU Operator, KAI Scheduler, Cluster Autoscaler | `infra/tcluster-cluster-core` |
| Platform | Networking (Tailscale, Envoy Gateway), secrets, monitoring, KEDA, KServe, the Argo Workflows controller | `infra/tcluster-cluster-platform` |
| Delivery | ArgoCD, installed by Pulumi and pointed at `gitops/` | `infra/tcluster-cluster-gitops` |
| Shared AI services | Model serving, the LLM gateway, experiment tracking, the event pipeline, in-cluster builds, the portal | `gitops/` |
| Agents and workflows | Argo Workflows jobs, and agent workspaces where coding agents worked on the cluster (JamBot with schmux; not included) | `gitops/services/argo-workflows/`, [distribution.md](docs/distribution.md#agents-on-the-cluster) |
| Applications | Things built on all of the above, such as the image-generation platform | their own repos, or `gitops/` |

Across every layer: one Nix toolchain for people and agents, secrets from Pulumi ESC, and metrics,
logs and traces sent to Grafana Cloud.

In more detail, with how traffic reaches the services:

![tcluster architecture: Pulumi builds the AWS, cluster and platform layers and installs ArgoCD, which syncs services from git. People reach services over a tailnet, public clients through Envoy Gateway, and GPU nodes are added from zero when a pod needs one.](docs/images/architecture.svg)

The full component list, and which parts we just assembled versus composed with a point of view, is
in [docs/distribution.md](docs/distribution.md).

## Building Applications on It

[docs/app-contract.md](docs/app-contract.md) lists what an application on tcluster can assume:
GPU nodes, hardware selection by VRAM, fair sharing, a shared model cache, workspace volumes,
object storage, Argo Workflows, secrets, private and public routes. Our image-generation platform
was built this way; it is published separately as an example of an application on this
distribution.

## Repository Map

```
infra/            Pulumi: five stacks and the components they share
gitops/           ArgoCD: platform pieces, inference models, shared services, opt-in examples
services/         source for event-bridge, the one service we wrote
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
`example.com`, `your-org`, `<ACCOUNT_ID>` and `<REDIS_ENDPOINT>` mark everything you would have to
supply. To report sensitive material that should not have been published, see
[SECURITY.md](SECURITY.md).

## Provenance

Built at Jam & Tea Studios between January and June 2026 by J Aaron Farr and the Jam & Tea
engineering team, with coding agents (mainly Claude Code and Codex), and released by Jam & Tea Studios, Inc. under the Apache
License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
