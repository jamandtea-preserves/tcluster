# tcluster as a Distribution

I recommend thinking this as a k8s "distribution": an opinionated collection of services, working together
as a coherent cluster. At Jam & Tea, we built this cluster over three years and at least three different
iterations. Versions of it powered Retail Mage and served for development, staging and production (at times doing all three as one singular cluster).

The infrastructure ran on AWS because Jam & Tea Studios was part of the AWS Generative AI Accelerator in 2024. tcluster is the most recent iteration, from January to June 2026. Before it, our ML engineer fine-tuned models on a separate [SkyPilot](https://www.jamandtea.studio/news/moving-beyond-genai-apis-how-skypilot-kickstarted-the-ml-infra-behind-our-ai-native-game) setup across clouds while the cluster served Retail Mage inference. SkyPilot never ran against tcluster, but what we learned from it carried over.

## What I Was Trying to Do

The goal from the start was efficient use of expensive GPUs. For most of the cluster's history that meant a p4d with eight A100s, held on capacity blocks, which I wanted to slice up and use as needed rather than give whole to one application. We always expected to add GPUs beyond that set: burst into spot instances or other GPU types, run development and production side by side, and host more than one application. That makes for very mixed GPU use, so the work was matching GPUs to use cases within a budget, using whatever GPUs we could get.

The second goal was a consistent, coherent AI/ML platform for the team. The tools would already be there (model serving, training jobs, experiment tracking, agents running in the cloud), so people could build without managing infrastructure and without spinning things up directly in AWS.

We did not get all of it. By the end most of the key pieces were in place, and it had begun to feel like a platform. [timeline.md](timeline.md) shows where GPU use fell short.

## Who It Was For

This cluster was developed and maintained by one or two engineers. Development teams using the cluster were also small: no more than about a dozen, often just teams of five or less. It could support multiple applications, including production, real-time AI-native game traffic.

The two layers were meant for different people. The Pulumi layer is the generic cluster, nearly the same for a test cluster and for one dedicated to a production application. It should rarely need editing, and when it does, by someone with DevOps or SRE experience. Developers treat it as a provided cloud service. The GitOps layer says what a cluster is for, and it is where team members, usually with an agent, deploy services and try things out. The vision was enough controls that anyone could deploy into GitOps without worrying about quotas or breaking someone else's work. In practice not all of those safeguards were in place. The team used the cluster every day. I made most changes to the cluster itself; it was built so that someone new to Pulumi could open a change with an agent, but that happened only occasionally.

The other route to managing resources was applications that manage cluster resources directly, with their own policies, inside the limits the cluster sets. Our ComfyUI image-generation platform worked this way: it created GPU worker pools at runtime and decided where they ran.

### Agents on the Cluster

Agents were not only how we built the cluster; they also ran on it. JamBot is Jam & Tea's version of agents running in dev containers: a service on the cluster that starts a persistent workspace for a person, each with its own tailnet hostname, where coding agents work alongside them. Like the image-generation platform, it creates its workloads at runtime under the same scheduling rules as everything in git. Through it we ran [schmux](https://github.com/sergeknystautas/schmux), an open-source manager for agent sessions, to try agentic development and pair programming with agents. The team used both. JamBot is not part of this release.

The design supports several clusters side by side (cluster names and DNS are per cluster), and at times we ran more than one.

The current codebase is heavily AI assisted or generated, though the architecture is intentionally handcrafted. Much of it was designed to also be easy to maintain and operate with the assistance of AI coding agents such as Claude Code or OpenAI Codex.

Kubernetes suits that. Agents have seen a great deal of it, and it was built for automation. With `kubectl`, Pulumi and the AWS CLI, an agent can answer almost any question about the system, and complexity that burdens people does not burden an agent in the same way. I have never been as productive in Kubernetes.

## Components

"Assembled" means we installed upstream software with ordinary settings. "Opinionated" means the way
we configured or combined it is part of what this repo has to teach.
The Layer column uses the seven layers in the [README](../README.md#how-its-built); "Method" marks what
spans all of them.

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
| KEDA | Platform | `cluster-platform` | Assembled | Pod-level scaling to and from zero. Installed, but no ScaledObjects were active at archive; models are started and stopped by a commit |
| KServe, Standard mode | Platform, gitops | `cluster-platform`, `gitops/platform/` | Opinionated | Model serving without Knative. One Kustomize base per engine, one overlay per model, discovered by directory |
| Argo Workflows | Platform, agents and workflows | `cluster-platform`, `gitops/services/argo-workflows` | Assembled | Batch and training jobs that request GPUs the same way services do. The templates here start and stop models through git; training workflows were created by applications |
| ArgoCD and ApplicationSets | Delivery | `cluster-gitops`, `gitops/clusters/` | Opinionated | Add a directory, push, it deploys |
| SGLang, vLLM | Shared AI services | `gitops/inference/` | Assembled | Two engines on the same open models, for comparison |
| Bifrost | Shared AI services | `gitops/services/bifrost` | Assembled | One OpenAI-compatible URL in front of in-cluster and hosted models; LiteLLM is excluded from this release |
| Arize Phoenix, MLflow | Shared AI services | `gitops/services/mlflow`, `gitops/examples/phoenix` | Assembled | Phoenix is retained as an opt-in tracing example, not an established team workflow; MLflow provides experiments and artifacts |
| Homepage | Shared AI services | `gitops/services/homepage` | Example | A private, static portal for the services in this release; no internal endpoint inventory or Kubernetes discovery |
| Bento, event-bridge | Shared AI services | `gitops/services/bento-receiver`, `gitops/services/event-bridge`, `services/event-bridge` | Opinionated | An event pipeline: HTTP or direct writes to Redis Streams, batched to S3 as NDJSON for DuckDB. event-bridge is the one service in this repo that we wrote |
| BuildKit | Shared AI services | `gitops/services/buildkitd` | Assembled | In-cluster image builds |
| Bedrock behind Envoy | Shared AI services | `gitops/services/external-apis` | Example | The external API gateway pattern, with workload IAM instead of API keys |
| JamBot, with schmux | Agents and workflows | not included | Opinionated | Agent workspaces on the cluster; see [Agents on the Cluster](#agents-on-the-cluster) |
| Nix flake, direnv, just | Method | repo root | Opinionated | One pinned toolchain for people, agents and CI ([nix.md](nix.md)) |
| Agent instructions | Method | `AGENTS.md` | Opinionated | We operated the cluster with coding agents; the instructions are part of the method |

## Principles

1. **If it isn't in code, it doesn't exist.** We bring things up and down cleanly, all day. A
   manual fix during an incident is debt until it's codified.
2. **Pulumi builds what workloads depend on; git deploys the workloads.** If it can go
   in GitOps, it goes in GitOps. The split was not always clean in practice.
3. **Run it in the cluster by default; go managed when the cluster adds complexity.** 
   When running something in the cluster adds more complexity than it's worth, use a managed
   service instead (we ran RDS, for example). We were a small DevOps team, so we preferred managed
   and boring where we could, and took on complexity only where we needed it.
4. **GPU is the cost that matters.** Most of our monitoring, management and scaling
   effort went to GPUs. Some pools scale to zero; production GPUs stayed on. Queues decide who gets
   scarce GPUs.
5. **Workloads describe needs, not hardware.** A VRAM range, a queue, a priority; never an
   instance type or a custom node label. That was the direction. In practice only our
   image-generation platform placed work by VRAM, and it was a bit of a hack (see
   [LESSONS](LESSONS.md#gpu-capacity)).
6. **Private by default.** Admin UIs and model endpoints are tailnet-only. Only gateway routes
   with auth are public.
7. **Multi-tenant from the start.** GPUs are expensive, so one cluster serves several
   applications and dev, staging and production, and shares the hardware between them.
8. **The cluster is a programmable interface.** Infrastructure is code, and applications
   program against it, creating GPU workloads at runtime (dev instances, worker pools, training
   jobs). They follow the same scheduling conventions as everything in git.
9. **Self-host where it matters.** Run your own models where cost, privacy or
   control matter, use hosted models (Bedrock, for us) for breadth, and put one gateway in front of
   both so an application does not care which it gets. Managing your own GPUs and inference is not
   trivial, and not as hard as some people think.
10. **Standardize on Kubernetes.** Much ML tooling grew up outside Kubernetes. I wanted
   someone who knows Kubernetes to find nothing surprising here, so we added only what was missing.
   Kubernetes already runs jobs; Argo Workflows adds state and control over starting and stopping
   them, and MLflow adds tracking. Build in only what you need.

## What It Gets an Application

This is the contract we were working toward, and not every part held for every workload. To ship a GPU service, a developer writes a Deployment or an InferenceService that says "16 to 48 GB
of VRAM, standard queue", reads models from the shared cache, takes secrets from an
`ExternalSecret`, and pushes a directory. The cluster finds a GPU (or buys one from zero),
schedules it fairly against everything else, gives it a private hostname and records its experiments. Without the distribution, each of those is a project.
[app-contract.md](app-contract.md) writes this down as interfaces.
