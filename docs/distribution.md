# tcluster as a Distribution

A Linux distribution doesn't write the kernel, the shell or the compiler. It chooses them, pins
their versions, makes them work together, and adds a point of view: defaults, conventions, and the
glue that turns parts into a system. tcluster does the same for an AI/ML development cluster on
Kubernetes. This doc lists the parts, says which ones carry a point of view, and states the
principles behind the choices.

## Who It Was For

Two full-time engineers, one of whom maintained the infrastructure, and four or five internal
users. That constraint explains most of what follows: managed services where we could, conventions
instead of tooling, and nothing that needed someone on call.

## Components

"Assembled" means we installed upstream software with ordinary settings. "Opinionated" means the way
we configured or combined it is part of what this repo has to teach.

| Component | Layer | Where | | Why it's here |
|---|---|---|---|---|
| VPC, subnets, Route 53 zone | Cloud | `cloud-core` | Assembled | |
| ECR | Cloud | `cloud-core` | Assembled | |
| EFS | Cloud | `cloud-core` | Opinionated | One read-write-many file system for two jobs: workspace volumes, and a shared model cache so each model is downloaded once and read by every GPU pod |
| Aurora Serverless v2, ElastiCache | Cloud | `cloud-persistence` | Assembled | Managed, because nobody was on call. Shared by platform services through per-service init jobs |
| EKS and node groups | Cluster | `cluster-core` | Opinionated | Node groups are data in stack config. Their comments record hard-won facts: pre-set `gpu.memory` labels so the autoscaler's simulation passes VRAM affinity; pin instance types to the zones that offer them; keep the autoscaler off reserved capacity |
| NVIDIA GPU Operator | Cluster | `cluster-core` | Opinionated | Its node labels (`nvidia.com/gpu.product`, `nvidia.com/gpu.memory`) are the only hardware vocabulary workloads use |
| KAI Scheduler and queues | Cluster, gitops | `cluster-core`, `gitops/platform/kai-queues` | Opinionated | Scarce GPUs go by queue and priority (critical, standard, backfill), not by who asked first |
| Cluster Autoscaler | Cluster | `cluster-core` | Opinionated | GPU node groups sit at zero; a pending GPU pod is the only thing that buys a GPU |
| Tailscale operator | Platform | `cluster-platform` | Opinionated | Private by default: every service gets a tailnet hostname |
| Envoy Gateway, cert-manager, external-dns | Platform | `cluster-platform` | Assembled | For the few routes that must be public, each with auth |
| External Secrets, reading Pulumi ESC | Platform | `cluster-platform` | Opinionated | One secret store for laptops, Pulumi and pods; nothing secret in git or stack config |
| Grafana Alloy, DCGM exporter, Kepler | Platform | `cluster-platform` | Assembled, with conventions | One OTLP endpoint for everything, plus dedicated receivers for producers with nonstandard telemetry |
| KEDA | Platform | `cluster-platform` | Assembled | Pod-level scaling to and from zero |
| KServe, Standard mode | Platform, gitops | `cluster-platform`, `gitops/platform/` | Opinionated | Model serving without Knative. One Kustomize base per engine, one overlay per model, discovered by directory |
| Argo Workflows | Platform, gitops | `cluster-platform`, `gitops/services/argo-workflows` | Assembled | Batch and training jobs that request GPUs the same way services do |
| ArgoCD and ApplicationSets | Delivery | `cluster-gitops`, `gitops/clusters/` | Opinionated | Add a directory, push, it deploys |
| SGLang, vLLM | Shared services | `gitops/inference/` | Assembled | Two engines on the same open models, for comparison |
| Bifrost | Shared services | `gitops/services/bifrost` | Assembled | One OpenAI-compatible URL in front of in-cluster and hosted models; LiteLLM is excluded from this release |
| Arize Phoenix, MLflow | Shared services | `gitops/services/` | Assembled | Phoenix is retained as an optional tracing example, not an established team workflow; MLflow provides experiments and artifacts |
| Homepage | Shared services | `gitops/services/homepage` | Example | A private, static portal for the services in this release; no internal endpoint inventory or Kubernetes discovery |
| BuildKit | Shared services | `gitops/services/buildkitd` | Assembled | In-cluster image builds |
| Bedrock behind Envoy | Shared services | `gitops/services/external-apis` | Example | The external API gateway pattern, with workload IAM instead of API keys |
| Nix flake, direnv, just | Method | repo root | Opinionated | One pinned toolchain for people, agents and CI ([nix.md](nix.md)) |
| Agent instructions | Method | `AGENTS.md` | Opinionated | We operated the cluster with coding agents; the instructions are part of the method |

## Principles

1. **If it isn't in code, it doesn't exist.** We bring things up and down cleanly, all day. A
   manual fix during an incident is debt until it's codified.
2. **Pulumi builds what workloads depend on; git deploys the workloads.**
3. **A small team should prefer managed and boring.** Run things in the cluster only when that's
   the point: GPUs, models, and the AI services themselves.
4. **GPU is the cost that matters, so GPU scales to zero.** GPU was about 63% of our spend. Queues
   decide who gets scarce GPUs.
5. **Workloads describe needs, not hardware.** A VRAM range, a queue, a priority; never an
   instance type or a custom node label. That is what let our capacity strategy change several times
   without touching workloads.
6. **Private by default.** Admin UIs and model endpoints are tailnet-only. Only gateway routes
   with auth are public.
7. **One cluster for development and light production,** because idle GPUs are the expensive kind.
8. **Dynamic workloads are first-class.** Applications may create pods at runtime (dev instances,
   worker pools, training jobs). They follow the same scheduling conventions as everything in git.

## What It Gets an Application

To ship a GPU service, a developer writes a Deployment or an InferenceService that says "16 to 48 GB
of VRAM, standard queue", reads models from the shared cache, takes secrets from an
`ExternalSecret`, and pushes a directory. The cluster finds a GPU (or buys one from zero),
schedules it fairly against everything else, gives it a private hostname, traces its LLM calls and
records its experiments. Without the distribution, each of those is a project.
[app-contract.md](app-contract.md) writes this down as interfaces.
