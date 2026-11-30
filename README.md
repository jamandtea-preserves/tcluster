# tcluster

**An AI/ML development cluster on [AWS EKS](https://aws.amazon.com/eks/), published as a reference.** 

tcluster is a snapshot (June 2026) of the development and production AI/ML
[Kubernetes](https://kubernetes.io/) cluster used by [Jam & Tea Studios](https://jamandtea.studio) for AI-native game development and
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

Release preparation removes [LiteLLM](https://github.com/BerriAI/litellm) in favor of [Bifrost](https://github.com/maximhq/bifrost) as the LLM gateway, keeps [Phoenix](https://github.com/Arize-ai/phoenix) as an
opt-in example, and includes a generic private portal built on [Homepage](https://github.com/gethomepage/homepage) ([guide](docs/guides/09-homepage.md)). The
[Tailscale setup guide](docs/guides/10-tailscale.md) explains how another organization supplies
its own tailnet, policy, credentials and hostnames.

**Before deploying:** first, don't. Again, this is a historical snapshot. Images that floated in the running cluster
(the inference runtimes and [KServe](https://github.com/kserve/kserve)) are pinned here to the nearest tagged releases, which are not
the builds we ran. If you are determined to deploy, review and update the full set of services and dependencies for your
environment; the versions here are not current deployment recommendations. See
[snapshot versions and deployment updates](docs/snapshot.md).

## What You Can Learn Here

- **Layered [Pulumi](https://github.com/pulumi/pulumi) stacks** in Python, with component resources and stack references, and the
  boundary where Pulumi hands off to [ArgoCD](https://github.com/argoproj/argo-cd). [docs/pulumi.md](docs/pulumi.md)
- **GPU capacity on EKS, in practice.** All-spot, spot exhaustion, capacity blocks, a region selling
  out of H100s, on-demand instances, and finally scaling standing GPU to zero. [docs/timeline.md](docs/timeline.md), [docs/decisions/013](docs/decisions/013-gpu-capacity-strategy.md)
- **Fair sharing of scarce GPUs** with NVIDIA [KAI Scheduler](https://github.com/kai-scheduler/KAI-Scheduler): queues, priority classes, quotas, and
  a placement scheme where workloads ask for a VRAM range, never an instance type (in practice,
  only image generation did, and it was a bit of a hack).
  [docs/decisions/014](docs/decisions/014-workload-placement-labels-taints.md)
- **Model serving on GPU nodes that scale from zero** with KServe (no [Knative](https://knative.dev/)), [SGLang](https://github.com/sgl-project/sglang) and [vLLM](https://github.com/vllm-project/vllm),
  and a shared model cache on [EFS](https://aws.amazon.com/efs/). Models are started and stopped by a commit.
- **Private by default.** Every service on a [Tailscale](https://github.com/tailscale/tailscale) hostname; public routes only through a
  gateway, with auth.
- **One toolchain for people and coding agents**, from a [Nix](https://github.com/NixOS/nix) flake, with secrets from [Pulumi ESC](https://www.pulumi.com/docs/esc/).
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
| LLM model serving | KServe runtime templates for SGLang and vLLM, one overlay per model, a shared model cache, and Bifrost as a single OpenAI-compatible URL in front of in-cluster models and [Bedrock](https://aws.amazon.com/bedrock/) | `gitops/platform/kserve-runtimes/`, `gitops/inference/`, `gitops/services/bifrost/`, guides [04](docs/guides/04-gpu-workloads.md), [08](docs/guides/08-model-cache.md), [12](docs/guides/12-bifrost-inference.md) |
| Experiments | [MLflow](https://github.com/mlflow/mlflow) tracking, backed by [Aurora](https://aws.amazon.com/rds/aurora/) and S3 | `gitops/services/mlflow/` |
| Batch and training jobs | [Argo Workflows](https://github.com/argoproj/argo-workflows). The templates here start and stop models through git; training workflows were created by applications at runtime | `gitops/services/argo-workflows/`, [decision 005](docs/decisions/005-argo-workflows-gpu-lifecycle.md) |
| Event pipeline | HTTP or direct writes to [Redis Streams](https://redis.io/docs/latest/develop/data-types/streams/), batched to S3 by [Bento](https://github.com/warpstreamlabs/bento), queried with [DuckDB](https://github.com/duckdb/duckdb) | `services/event-bridge/`, `gitops/services/bento-receiver/`, [guide 14](docs/guides/14-event-pipeline.md) |
| Running your own services | Add a directory and push: private tailnet hostname, secrets from Pulumi ESC, public routes through [Envoy Gateway](https://github.com/envoyproxy/gateway) with auth, in-cluster image builds | [app contract](docs/app-contract.md), [gitops/README.md](gitops/README.md), guides [05](docs/guides/05-accessing-services.md), [06](docs/guides/06-external-api-gateway.md), [11](docs/guides/11-container-registries.md), [13](docs/guides/13-dynamic-workloads.md) |
| Observability | [Grafana Alloy](https://github.com/grafana/alloy) for metrics, logs and traces; dashboards for GPUs, scheduling, inference and the gateway | `observability/dashboards/`, [guide 07](docs/guides/07-observability.md) |
| Image generation | A [ComfyUI](https://github.com/Comfy-Org/ComfyUI) platform that creates GPU pools at runtime | Published separately as [tcluster-art](https://github.com/jamandtea-preserves/tcluster-art); see [Building Applications on It](#building-applications-on-it) |

## How It's Built

The cluster has the seven layers pictured at the top. Pulumi builds the first four, in order, from five stacks; the rest is
deployed from git by ArgoCD.

| Layer | What it is | Where |
|---|---|---|
| Cloud | VPC, DNS, container registry, shared file storage, managed Postgres and Redis, object storage, Bedrock access | `infra/tcluster-cloud-core`, `infra/tcluster-cloud-persistence` |
| Cluster | EKS, CPU and GPU node groups, [GPU Operator](https://github.com/NVIDIA/gpu-operator), KAI Scheduler, [Cluster Autoscaler](https://github.com/kubernetes/autoscaler/tree/master/cluster-autoscaler) | `infra/tcluster-cluster-core` |
| Platform | Networking (Tailscale, Envoy Gateway), secrets, monitoring, [KEDA](https://github.com/kedacore/keda), KServe, the Argo Workflows controller | `infra/tcluster-cluster-platform` |
| Delivery | ArgoCD, installed by Pulumi and pointed at `gitops/` | `infra/tcluster-cluster-gitops` |
| Shared AI services | Model serving, the LLM gateway, experiment tracking, the event pipeline, in-cluster builds, the portal | `gitops/` |
| Agents and workflows | Argo Workflows jobs, and agent workspaces where coding agents worked on the cluster (JamBot with [schmux](https://github.com/sergeknystautas/schmux); not included) | `gitops/services/argo-workflows/`, [distribution.md](docs/distribution.md#agents-on-the-cluster) |
| Applications | Things built on all of the above, such as the image-generation platform | their own repos, or `gitops/` |

Across every layer: one Nix toolchain for people and agents, secrets from Pulumi ESC, and metrics,
logs and traces sent to [Grafana Cloud](https://grafana.com/products/cloud/).

In more detail, with how traffic reaches the services:

![tcluster architecture: Pulumi builds the AWS, cluster and platform layers and installs ArgoCD, which syncs services from git. People reach services over a tailnet, public clients through Envoy Gateway, and GPU nodes are added from zero when a pod needs one.](docs/images/architecture.svg)

The full component list, and which parts we just assembled versus composed with a point of view, is
in [docs/distribution.md](docs/distribution.md).

## Building Applications on It

[docs/app-contract.md](docs/app-contract.md) lists what an application on tcluster can assume:
GPU nodes, hardware selection by VRAM, fair sharing, a shared model cache, workspace volumes,
object storage, Argo Workflows, secrets, private and public routes. Our image-generation platform
was built this way; it is published separately as
[tcluster-art](https://github.com/jamandtea-preserves/tcluster-art), an example of an application
on this distribution. Its [deployment guide](https://github.com/jamandtea-preserves/tcluster-art/blob/main/docs/deploying.md#why-build-it-on-a-cluster-like-tcluster)
says which parts of this contract it used and what having them made easier.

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

## Related Projects

tcluster is one studio's working cluster, kept as it was. If you are choosing what to build on, these
projects cover the same ground, most of them more broadly, and are actively developed. Checked in
November 2026.

### Reference Architectures on AWS

- **[AI on EKS](https://github.com/awslabs/ai-on-eks)** ([docs](https://awslabs.github.io/ai-on-eks/)).
  Probably the closest comparison: Terraform infrastructure modules and tested blueprints for
  training, inference, Ray and MLOps on EKS. It offers a menu of architectures, where tcluster is the
  configuration one company actually ran.
- **[Guidance for Scalable Model Inference and Agentic AI on Amazon EKS](https://aws.amazon.com/solutions/guidance/scalable-model-inference-and-agentic-ai-on-amazon-eks/)**
  ([implementation guide](https://docs.aws.amazon.com/solutions/scalable-model-inference-and-agentic-ai-on-amazon-eks/)).
  An end-to-end reference architecture with Karpenter, accelerated compute, model serving behind a
  unified gateway, and agents with an MCP server. It overlaps with tcluster a good deal, but is
  written as deployment guidance rather than a record of what happened.
- **[Distributed AI on AWS](https://github.com/awslabs/awsome-distributed-ai)** (formerly AWSome
  Distributed Training) and **[AWSome Inference](https://github.com/aws-samples/awsome-inference)**.
  Reference architectures, examples and performance tuning for distributed training and inference on
  EKS, SageMaker HyperPod and ParallelCluster. Narrower than tcluster and much deeper.

### Platforms and Components

- **[Kubeflow](https://www.kubeflow.org/)**. The closest in overall ambition: a Kubernetes-native
  platform with tools for each stage of the ML lifecycle. tcluster shares its philosophy but picks
  individual components and plain Kubernetes primitives instead of adopting a whole ecosystem.
- **[SkyPilot](https://github.com/skypilot-org/skypilot)** ([docs](https://docs.skypilot.co/)).
  Jobs, clusters and serving across clouds and your own infrastructure, with far more automation
  than tcluster for finding GPUs and recovering from spot preemption. tcluster instead gives a
  persistent, shared cluster that applications are built on. We used SkyPilot before tcluster
  ([distribution.md](docs/distribution.md)).
- **[dstack](https://github.com/dstackai/dstack)** ([site](https://dstack.ai/)). A control plane for
  GPU development environments, fleets, batch jobs and model services across clouds, Kubernetes and
  on-premises machines. Worth evaluating if you want much of what tcluster does without assembling
  your own platform.
- **[NVIDIA Run:ai](https://github.com/dsx-ai-factory/run-ai)**. NVIDIA released the Run:ai platform
  as open source on 2026-10-13 ([announcement](https://developer.nvidia.com/blog/nvidia-runai-is-now-open-source-as-part-of-nvidia-dsx-ai-factory-platform/)).
  Its components cover scheduling, GPU sharing, quotas and workload management. tcluster already
  uses one of them, [KAI Scheduler](https://github.com/kai-scheduler/KAI-Scheduler), so a cluster
  built today would have much more of this available upstream.
- **[KAITO](https://github.com/kaito-project/kaito)** ([docs](https://kaito-project.github.io/kaito/docs/)).
  The Kubernetes AI Toolchain Operator, a CNCF Sandbox project that began on Azure. It automates
  model deployment, GPU node provisioning and inference-engine configuration from presets, which
  tcluster handled with conventions and hand-written manifests.
