# tcluster GitOps

Snapshot: June 2026.

Everything under `gitops/` is deployed by ArgoCD. Pulumi's last step (the `tcluster-cluster-gitops`
stack) installs ArgoCD and points it at `gitops/clusters/dev/`. From then on, git is the interface:
**add an overlay directory, push, and it deploys.** Delete the directory, push, and it is removed.

Before you use this tree, replace `https://github.com/your-org/tcluster` in
`clusters/dev/*.yaml` with your fork. ArgoCD syncs from git, so it needs a repo you control.

## Layout

```
gitops/
├── clusters/
│   └── dev/                         # What ArgoCD watches for the dev cluster
│       ├── applicationset.yaml      # Discovers services/*/overlays/dev
│       ├── inference-services.yaml  # Discovers inference/<engine>/<model>
│       ├── kai-queues.yaml          # Platform Applications, one per directory below
│       ├── kai-scheduler-metrics.yaml
│       ├── kserve-runtimes.yaml
│       ├── inference-metrics.yaml
│       └── tailscale-connector.yaml
├── platform/                        # Cluster-wide pieces, one Application each (except kserve/)
│   ├── kai-queues/                  # KAI queues and PriorityClasses
│   ├── kai-scheduler-metrics/       # ServiceMonitors for KAI components
│   ├── kserve/                      # Vendored KServe manifests, applied by Pulumi (not ArgoCD)
│   ├── kserve-runtimes/             # ClusterServingRuntimes for SGLang and vLLM
│   ├── inference-metrics/           # ServiceMonitors for the inference engines
│   └── tailscale-connector/         # Optional Tailscale exit node in the cluster's region
├── inference/                       # One directory per served model
│   ├── sglang/
│   │   ├── base/                    # InferenceService + tailnet Service template
│   │   ├── qwen35-9b/
│   │   └── qwen35-27b/
│   └── vllm/
│       ├── base/
│       ├── qwen35-9b/
│       └── qwen35-27b/
└── services/                        # Shared services (Kustomize base + overlays)
    └── <service>/
        ├── base/
        └── overlays/
            └── dev/                 # Its presence is what deploys the service
```

## How Discovery Works

1. Pulumi installs ArgoCD with a bootstrap Application that watches `clusters/dev/`.
2. The bootstrap applies everything in `clusters/dev/`: two ApplicationSets and the platform
   Applications.
3. **`dev-services`** (`applicationset.yaml`) uses a git directory generator on
   `gitops/services/*/overlays/dev`. Each match becomes an Application named `<service>-dev`,
   deployed into a namespace named after the service (created on sync).
4. **`inference-services`** (`inference-services.yaml`) uses a git directory generator on
   `gitops/inference/*/*`, excluding `*/base`. Each match becomes an Application named
   `<engine>-<model>-dev`, deployed into the `kserve` namespace.
5. All generated Applications sync automatically with prune and self-heal on. A change made by
   hand with kubectl is reverted; change git instead.

The platform Applications are listed one by one rather than discovered, because each needs a
specific namespace and sync options, and because they change rarely.

## Services That Ship

| Service | What it is | Namespace | Tailnet hostname |
|---|---|---|---|
| `argo-workflows` | Service accounts, RBAC, GHCR pull secret and WorkflowTemplates for the Argo Workflows install (the controller itself comes from Pulumi) | `argo-workflows` | `argo-workflows-dev-tcluster` |
| `bifrost` | Go LLM gateway: Bedrock and self-hosted models behind one OpenAI-compatible URL, with request logs ([guide 12](../docs/guides/12-bifrost-inference.md)) | `bifrost` | `bifrost-dev-tcluster` |
| `bento-receiver` | Bento: reads events from Redis Streams and writes date-partitioned NDJSON to S3 ([guide 14](../docs/guides/14-event-pipeline.md)) | `bento-receiver` | `bento-receiver-dev-tcluster` |
| `buildkitd` | Shared BuildKit daemon for in-cluster image builds, with a 100 Gi cache volume ([guide 11](../docs/guides/11-container-registries.md)) | `buildkitd` | none |
| `event-bridge` | HTTP front door for the event pipeline: validates JSON and appends it to a Redis stream, behind a `SecurityPolicy` client key. Source in `services/event-bridge`; you build the image | `event-bridge` | none |
| `external-apis` | Envoy Gateway route to Bedrock Runtime through a SigV4 proxy, behind a `SecurityPolicy` client key ([guide 06](../docs/guides/06-external-api-gateway.md)) | `external-apis` | none |
| `mlflow` | Experiment tracking, backed by Aurora and S3 | `mlflow` | `mlflow-dev-tcluster` |

Arize Phoenix (traces and evals for LLM calls) is an opt-in example in `gitops/examples/phoenix`.
The ApplicationSet does not discover it; apply its `application.yaml` to run it.

Services that need a database (Bifrost, MLflow, and Phoenix if you enable it) create it with a `db-init-job.yaml`
against the shared Aurora cluster. Secrets come from `ExternalSecret` objects that read Pulumi ESC
through the `esc-dev-secrets` ClusterSecretStore; each one names the keys it expects.

Access policy: admin UIs and model endpoints are tailnet-only; only gateway routes with auth are
public. Review every `HTTPRoute` in your fork against that policy before you deploy
([guide 05](../docs/guides/05-accessing-services.md#public-https)).

## Inference Model Layout

Each engine has one `base/` and one directory per model. The base holds:

- an `InferenceService` named `inference-placeholder`: KServe Standard mode, `schedulerName:
  kai-scheduler`, queue and PriorityClass `standard`, one GPU, `minReplicas: 0`, and the shared
  `model-cache` PVC mounted at `/model-cache` (`HF_HOME=/model-cache/hub`);
- a `Service` with `loadBalancerClass: tailscale` for private access.

A model directory is a `kustomization.yaml` that includes `../base` and patches:

| Patch | Example (`sglang/qwen35-27b`) |
|---|---|
| InferenceService name | `sglang-qwen35-27b` |
| `tcluster.jamandtea.net/model` label | `qwen35-27b` |
| `MODEL_PATH` (the Hugging Face ID) | `Qwen/Qwen3.5-27B-FP8` |
| Memory request, if the default 32 Gi is not enough | `48Gi` |
| `minReplicas` | `0`, or `1` to keep it running |
| Engine arguments | `--tool-call-parser qwen3_coder` |
| Tailnet Service name, hostname and selector | `sglang-qwen35-27b-dev-tcluster` |

The models that ship:

| Directory | Model | Engine |
|---|---|---|
| `inference/sglang/qwen35-9b` | Qwen 3.5 9B | SGLang |
| `inference/sglang/qwen35-27b` | Qwen 3.5 27B (FP8) | SGLang |
| `inference/vllm/qwen35-9b` | Qwen 3.5 9B | vLLM |
| `inference/vllm/qwen35-27b` | Qwen 3.5 27B (FP8) | vLLM |

Running the same model on both engines lets you compare them on identical hardware.

### Adding a Model

```bash
cp -r gitops/inference/sglang/qwen35-9b gitops/inference/sglang/my-model
# Edit my-model/kustomization.yaml: name, model label, MODEL_PATH,
# memory, args, and the tailnet Service name, hostname and selector
git add gitops/inference/sglang/my-model
git commit -m "inference: add sglang my-model"
git push
```

ArgoCD creates `sglang-my-model-dev`. The model starts at zero replicas; set `minReplicas` to 1
in its overlay to run it. To route to it from a gateway, add it to the Bifrost config.

Models declare a VRAM need, not a node type. The GPU Operator labels nodes with
`nvidia.com/gpu.memory`, and KAI places the pod on a node that satisfies it
([decision 014](../docs/decisions/014-workload-placement-labels-taints.md)).

## Adding a Service

1. Create the structure:

   ```bash
   mkdir -p gitops/services/my-service/{base,overlays/dev}
   ```

2. Put the manifests and a `kustomization.yaml` in `base/`.

3. Create `overlays/dev/kustomization.yaml`:

   ```yaml
   apiVersion: kustomize.config.k8s.io/v1beta1
   kind: Kustomization
   resources:
   - ../../base
   labels:
   - pairs:
       tcluster.jamandtea.net/cluster: dev
       tcluster.jamandtea.net/environment: dev
     includeSelectors: false
   ```

4. Commit and push to `main`. ArgoCD deploys `my-service-dev` into the `my-service` namespace.

To remove a service from the cluster, delete its `overlays/dev/` directory and push.

## Applications from Other Repos

For an application whose manifests live in its own repo, add a standalone Application to
`clusters/dev/`:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: my-app-dev
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://github.com/example/my-repo.git
    targetRevision: main
    path: k8s/
  destination:
    server: https://kubernetes.default.svc
    namespace: my-app
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
    syncOptions:
    - CreateNamespace=true
```

ArgoCD needs read access to that repo. Give it a repository credential scoped to the repos it
deploys: a GitHub App or a read-only deploy key.

Homepage is included as a private, static portal. Its configuration contains only the generic
services shipped here; see [Homepage](../docs/guides/09-homepage.md).

## Naming Conventions

- **Service name:** lowercase and hyphenated (`my-service`).
- **Namespace:** the service name (created by ArgoCD).
- **Application name:** `<service>-<cluster>` (`my-service-dev`), or `<engine>-<model>-<cluster>`
  for models.
- **Tailnet hostname:** `<service>-<cluster>-tcluster`.

## Not Provided

Capabilities we left out, and when we would have added them:

| Capability | Tool | When |
|---|---|---|
| **Backup and restore** | Velero | When cluster state or PVCs need point-in-time recovery. Manifests are in git and the model cache can be re-downloaded, so the risk was low for us. |
| **Cost attribution** | OpenCost | When GPU spend needs splitting by workload. Kepler covers energy, not dollars. |
| **Admission policy** | Kyverno | When you need enforced rules for image provenance, resource limits or required labels. With two engineers and code review on every change, we relied on review. |
| **Service mesh** | Istio | When service-to-service traffic needs mTLS or advanced traffic management. Envoy Gateway handles ingress and Tailscale handles private access; in-cluster traffic stays inside the VPC. |
| **Progressive delivery** | Argo Rollouts | When production services need canaries with automated analysis. Our workloads were single-replica dev services or KServe models. |
