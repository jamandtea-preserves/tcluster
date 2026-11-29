# 004 - Inference Service Lifecycle Management

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

> Historical record. LiteLLM is excluded from this release; Bifrost is the gateway.
> References to LiteLLM below describe the old system, not a supported deployment path.

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Implemented
- **Created:** 2026-01-27
- **Last modified:** 2026-01-27

> **Status (snapshot 2026-06):** Implemented: KServe in Standard mode, the SGLang ClusterServingRuntime, the InferenceService migration and static LiteLLM endpoints. vLLM serving was added later under `gitops/inference/` (see [012](012-inference-service-directory-restructuring.md)). At archive KEDA was installed but no ScaledObjects were active, and the gpu-watchdog CronJob was suspended, so the idle and max-duration spin-down paths described here were not running. The watchdog and the `just inference-*` recipes are described here but not included in this repository; to start a model, set `minReplicas` in git (see [running-it.md](../running-it.md)). Placement labels were later replaced by [014](014-workload-placement-labels-taints.md).

## Summary

This document extends [002 - GPU Workload Management](002-gpu-workload-management.md) to address inference service lifecycle management: how services register with LiteLLM when spinning up, and deregister when scaling down (whether from KEDA idle timeout, max duration limits, or AWS spot preemption). We evaluate KServe as a potential foundation for a more robust, Kubernetes-native approach.

## Motivation

### Developer Journey

A developer needs access to one or more models running on one or more inference backends for testing. All configurations are pre-defined in `./gitops`.

#### Multi-Application Context

The cluster serves as a shared inference platform for **several internal LLM applications** under active development (three or more at the time), with needs ranging from general LLM access to low-latency serving and image generation.

Each application team may spin up inference services independently. The platform must support concurrent usage without interference.

#### Example Configurations

| Configuration       | Description                             |
|---------------------|-----------------------------------------|
| `sglang-qwen25-7b`  | Qwen3-8B served by SGLang               |
| `vllm-qwen25-7b`    | Qwen3-8B served by vLLM                 |
| `sglang-mistral-7b` | Mistral-7B served by SGLang             |
| `sglang-multi`      | Multiple models on SGLang Model Gateway |

Developers may run multiple configurations simultaneously:

- Qwen3 on SGLang + Qwen3 on vLLM (backend comparison)
- Qwen3 + Mistral, both on SGLang (multi-model testing)
- Qwen3 on SGLang + Mistral on vLLM (mixed backends)

#### Workflow

##### 1. Spin Up

``` bash
# Developer triggers deployment (scales replicas: 0 → 1)
just inference-up sglang-qwen25-7b

# Or multiple services
just inference-up sglang-qwen25-7b vllm-mistral-7b
```

Developer knows this takes **10-20 minutes** (node provisioning + model loading).

##### 2. Check Status

``` bash
# Check what's running and get endpoints
just inference-status

# Expected output:
# === Inference Services ===
# sglang-qwen25-7b    Ready    10m
#   Tailscale: https://sglang-qwen25-7b.tail1234.ts.net
#   LiteLLM:   model=self-qwen25-7b via https://litellm.dev.example.com
#
# vllm-mistral-7b    Pending  2m (loading model...)
```

##### 3. Access Endpoints

Two access patterns:

| Access Method | Use Case | URL Pattern |
|----|----|----|
| **Tailscale** (private) | Local development, direct testing | `https://sglang-qwen25-7b.tail*.ts.net` |
| **LiteLLM** (public) | Deployed applications, unified API | `https://litellm.dev.example.com/v1/chat/completions` |

##### 4. Test Application

Developer tests their application (e.g., LangGraph agent) against the endpoints:

- **Local dev**: Application runs on developer's machine, calls Tailscale endpoint
- **Cluster deployment**: Application deployed via ArgoCD, calls LiteLLM internally

Traffic pattern is **bursty**: active testing interspersed with periods of downtime as developer writes code and debugs.

##### 5. Spin Down (One of)

| Trigger | Cause | Action |
|----|----|----|
| Manual | Developer done testing | `just inference-down sglang-qwen25-7b` |
| Idle timeout | No traffic for 1 hour | KEDA scales to 0, Cluster Autoscaler removes GPU node |
| Max duration | Running > 10 hours | gpu-watchdog scales to 0 |
| Spot preemption | AWS reclaims instance | Node terminated abruptly |

### Problem Statement

[Design 002](002-gpu-workload-management.md) established our GPU workload pattern:

- ArgoCD deploys inference services (SGLang, vLLM) with `replicas: 0`
- Developers run `just inference-up sglang-qwen25-7b` to scale up
- KEDA monitors traffic and scales down after 60-90 min idle
- gpu-watchdog enforces 10-hour max runtime

**What 002 didn't address:** How do these ephemeral inference endpoints integrate with LiteLLM (our unified API gateway)?

Current gap:

    Developer: just inference-up sglang-qwen25-7b
        → Pod starts, model loads, endpoint available
        → But LiteLLM doesn't know about it!

    User: curl litellm/v1/chat/completions -d '{"model": "self-qwen25-7b"}'
        → 404 or connection refused (model not in LiteLLM config)

The inference service and LiteLLM are decoupled. We need a mechanism for:

1.  **Registration**: When inference pod becomes Ready, tell LiteLLM
2.  **Deregistration**: When pod terminates (any reason), remove from LiteLLM

### Termination Scenarios

| Scenario | Cause | preStop Runs? | Registration Impact |
|----|----|----|----|
| KEDA idle scale-down | No traffic for 60-90 min | Yes | Graceful cleanup |
| Max duration (watchdog) | Pod running > 10 hours | Yes | Graceful cleanup |
| Manual scale-down | `just inference-down` | Yes | Graceful cleanup |
| Spot preemption | AWS reclaims instance | **No** (SIGKILL) | **Orphaned registration** |
| Node failure | Hardware/network issue | **No** | **Orphaned registration** |
| OOM kill | Memory exhaustion | **No** | **Orphaned registration** |

The "No" cases are the problem. Pod lifecycle hooks (`preStop`) don't help when the pod is killed abruptly.

### Requirements

1.  Reliable registration with LiteLLM when inference service is Ready
2.  Reliable deregistration even on ungraceful termination
3.  Kubernetes-native/idiomatic approach
4.  Minimal operational overhead (small team, one maintainer)
5.  Stable endpoints for LiteLLM configuration (ideally)
6.  Support multiple concurrent applications consuming inference services
7.  Clear visibility into what's running (`just inference-status`)

## Background: LiteLLM Dynamic Configuration

LiteLLM supports runtime model management via REST API:

| Endpoint               | Purpose                           |
|------------------------|-----------------------------------|
| `POST /model/new`      | Add model at runtime (no restart) |
| `DELETE /model/delete` | Remove model                      |
| `GET /model/info`      | List configured models            |

See [LiteLLM Model Management docs](https://docs.litellm.ai/docs/proxy/model_management).

This enables programmatic registration/deregistration without config file changes.

## Design Options

### Option A: Reconciliation Job (Simple)

A CronJob periodically syncs cluster state to LiteLLM.

``` yaml
# Runs every 2 minutes
apiVersion: batch/v1
kind: CronJob
metadata:
  name: inference-litellm-sync
spec:
  schedule: "*/2 * * * *"
  jobTemplate:
    spec:
      template:
        spec:
          containers:
          - name: sync
            image: bitnami/kubectl:latest
            command: ["/bin/bash", "-c"]
            args:
            - |
              # Get running inference pods
              RUNNING=$(kubectl get pods -l tcluster.jamandtea.net/gpu-workload=true \
                --field-selector=status.phase=Running -o jsonpath='{.items[*].metadata.labels.app}')

              # Get LiteLLM registered models
              REGISTERED=$(curl -s http://litellm/model/info | jq -r '.data[].model_name' | grep '^self-')

              # Register missing
              for pod in $RUNNING; do
                if ! echo "$REGISTERED" | grep -q "$pod"; then
                  curl -X POST http://litellm/model/new -d "{...}"
                fi
              done

              # Deregister stale
              for model in $REGISTERED; do
                if ! echo "$RUNNING" | grep -q "${model#self-}"; then
                  curl -X DELETE http://litellm/model/delete -d "{...}"
                fi
              done
```

#### Pros

- Simple, no new dependencies
- Handles all termination scenarios (eventually)
- Matches existing gpu-watchdog pattern
- Easy to debug (just look at job logs)

#### Cons

- 2-5 minute delay before sync (stale data window)
- Polling is inelegant
- Another CronJob to maintain
- Doesn't address cold start (scaled-to-zero services still fail)

### Option B: KServe

[KServe](https://kserve.github.io/website/) is a CNCF incubating project providing a Kubernetes-native inference serving platform. It introduces the `InferenceService` CRD.

``` yaml
apiVersion: serving.kserve.io/v1beta1
kind: InferenceService
metadata:
  name: sglang-qwen25-7b
  annotations:
    serving.kserve.io/autoscalerClass: "keda"
spec:
  predictor:
    minReplicas: 0  # Scale to zero
    maxReplicas: 2
    containers:
    - name: sglang
      image: lmsysorg/sglang:latest
      args: ["python3", "-m", "sglang.launch_server", ...]
      resources:
        limits:
          nvidia.com/gpu: 1
```

#### Key Insight: Stable Endpoints

With KServe, **endpoints persist even when scaled to zero**:

    # This URL exists whether replicas = 0 or replicas = 1
    http://sglang-qwen25-7b.inference.svc.cluster.local/v1/chat/completions

When a request arrives at a scaled-to-zero service:

1.  KServe intercepts the request
2.  Scales up the deployment
3.  Holds the request until pod is Ready
4.  Forwards to the pod
5.  Returns response to caller

**This solves the registration problem entirely.** LiteLLM can be configured with stable KServe endpoints that never change. No dynamic registration needed.

#### Deployment Modes

KServe supports multiple deployment modes (from `pkg/constants/constants.go`):

| Mode | Backend | Scale-to-Zero | Autoscaling | Dependencies |
|----|----|----|----|----|
| **Knative** | Knative Serving | Yes | Request-based | Knative, optionally Istio |
| **Standard** | K8s Deployments | No | HPA/KEDA | None (lightweight) |
| **ModelMesh** | ModelMesh | Yes | Request-based | ModelMesh controller |

**Standard mode works without Knative.** It uses native Kubernetes Deployments and integrates with KEDA for autoscaling. However, it does NOT support scale-to-zero with automatic wake-up (that requires Knative or ModelMesh).

#### KServe Components

Core installation (`config/manager/`, `config/webhook/`):

| Component | Purpose | Resource Usage |
|----|----|----|
| kserve-controller-manager | Reconciles InferenceService CRDs | 100m CPU, 300Mi mem |
| kserve-webhook | Validates/mutates specs | (runs in controller) |
| ClusterServingRuntimes | Pre-configured runtime templates | ConfigMaps |

Optional:

- Knative Serving (for serverless mode)
- Istio (for traffic management) - can be disabled
- KEDA (for custom autoscaling metrics)
- Cert-Manager (for TLS)

#### CRDs Provided

| CRD                       | Purpose                            |
|---------------------------|------------------------------------|
| `InferenceService`        | Core resource for model deployment |
| `ServingRuntime`          | Namespace-scoped runtime template  |
| `ClusterServingRuntime`   | Cluster-wide runtime template      |
| `InferenceGraph`          | Pipelines and ensembles            |
| `TrainedModel`            | Multi-model serving                |
| `ClusterStorageContainer` | Storage backend definitions        |

#### Built-in Runtimes (`config/runtimes/`)

| Runtime                   | Frameworks               |
|---------------------------|--------------------------|
| kserve-sklearnserver      | scikit-learn             |
| kserve-xgbserver          | XGBoost                  |
| kserve-tensorflow-serving | TensorFlow               |
| kserve-torchserve         | PyTorch                  |
| kserve-tritonserver       | Triton (NVIDIA)          |
| kserve-huggingfaceserver  | HuggingFace Transformers |
| kserve-mlserver           | ONNX, LightGBM           |
| kserve-openvino           | OpenVINO                 |

SGLang and vLLM aren't built-in but work via custom containers in the `Model` spec.

#### Pros

- Stable endpoints (no registration problem)
- Knative mode: automatic scale-from-zero on traffic
- Standard mode: lightweight, no Knative needed
- CNCF incubating (mature, well-maintained)
- Built-in canary deployments, traffic splitting
- Multi-node GPU support (`WorkerSpec`)
- InferenceGraph for pipelines
- Observability built-in

#### Cons

- New component to operate
- Knative mode requires Knative stack (heavier)
- Standard mode loses scale-to-zero magic (just replaces our KEDA setup)
- Learning curve for team
- May be overkill for current scale

### Option C: Custom InferenceEndpoint CRD

Build a minimal CRD inspired by Dynamo's `DynamoWorkerMetadata`:

``` yaml
apiVersion: tcluster.jamandtea.net/v1alpha1
kind: InferenceEndpoint
metadata:
  name: sglang-qwen25-7b
spec:
  service: sglang-qwen25-7b.inference.svc:30000
  modelName: self-qwen25-7b
  litellmParams:
    model: openai/Qwen/Qwen2.5-7B-Instruct
    api_base: http://sglang-qwen25-7b.inference.svc:30000/v1
status:
  registered: true
  lastHeartbeat: "2026-01-27T12:00:00Z"
```

A controller watches pods, creates/deletes InferenceEndpoint resources, and syncs with LiteLLM.

#### Pros

- Exactly what we need, nothing more
- Real-time (controller watches, not polling)
- Clean API for the registration concept

#### Cons

- Custom controller to build and maintain
- More code than CronJob
- Reinventing what KServe already provides

### Option D: KServe + Gateway API Inference Extension

The [Kubernetes Gateway API Inference Extension](https://gateway-api-inference-extension.sigs.k8s.io/) upgrades an ext-proc capable gateway (Envoy Gateway, GKE Gateway) into an inference gateway with:

- Model-aware routing (route by model name, not just path)
- Inference scheduler (optimal endpoint selection)
- Integration with LiteLLM as upstream AI Gateway

This is the emerging standard for inference routing in Kubernetes.

#### Pros

- Standards-based (Gateway API)
- Sophisticated routing (prefix cache, LoRA adapters)
- LiteLLM integration documented

#### Cons

- Early stage project
- Requires Envoy Gateway or similar
- Additional complexity

## Analysis: Do We Need Knative?

### What Knative Provides

1.  **Activator**: Holds requests while scaling from zero
2.  **Autoscaler**: Request-based scaling (concurrency, RPS)
3.  **Queue-Proxy**: Sidecar for request metrics
4.  **Networking**: Manages VirtualServices/HTTPRoutes

### Without Knative (Standard Mode)

- No automatic wake-from-zero
- Must use `just inference-up` to start service
- KEDA/HPA for scaling (based on metrics, not requests)
- Endpoints return 503 when scaled to zero

### With Knative

- Requests to scaled-to-zero service trigger scale-up
- ~30-60s cold start delay (node + model loading still slow)
- More components to operate (Knative Serving, optionally Istio)

### Recommendation

For our dev/test use case where cold start is 15-25 minutes anyway, automatic wake-from-zero provides marginal benefit. Developers already expect to run `just inference-up` and wait.

**Start with Standard mode.** Evaluate Knative later if:

- We move to production with SLAs
- We have multiple developers needing on-demand access
- We optimize cold start (model caching, smaller models)

## Opportunities KServe Opens

If we adopt KServe, we gain access to:

1.  **InferenceGraph**: Chain models (e.g., router → specialist models)
2.  **Canary deployments**: Gradual model updates with traffic splitting
3.  **Multi-model serving**: Multiple models on one GPU (ModelMesh)
4.  **A/B testing**: Route percentage of traffic to new model version
5.  **Explainability**: Built-in SHAP/LIME explainer sidecars
6.  **Storage abstraction**: S3, GCS, Azure Blob, PVC model storage
7.  **Standardization**: Industry-standard inference platform

## Decision

**Chosen: Option B - KServe Standard mode**

### Rationale

1.  **Knative not needed**: Auto-wake from zero is designed for fast cold starts (seconds). With 15-20 minute GPU cold starts, auto-wake provides no benefit and creates worse UX (requests hang instead of failing fast).

2.  **Standard mode is sufficient**: Developers already expect to run `just inference-up` and wait. Standard mode + KEDA provides the same scale-to-zero behavior we have today.

3.  **Better abstraction**: InferenceService CRD is cleaner than raw Deployments. ServingRuntime templates reduce boilerplate across model configurations.

4.  **Stable endpoints**: KServe endpoints persist even at zero replicas (return 503). LiteLLM config can be static - no dynamic registration needed.

5.  **Industry standard**: CNCF incubating project with active development. Investment in learning pays off as we move toward production.

6.  **Future optionality**: Can add Knative later if cold starts improve (model caching, smaller models) or if we need true serverless semantics.

### What We're NOT Doing

- **Not using Knative**: Too heavy for our use case, auto-wake doesn't help
- **Not building reconciliation job**: KServe stable endpoints eliminate the need
- **Not building custom CRD**: KServe already provides the abstraction we need

## Tasks

Task list frozen at archive; open items were not carried out as tracked here.

### DONE [TC-004-01] Install KServe in Standard mode

*Closed: 2026-01-27*

Install KServe controller and CRDs (no Knative). Create Pulumi component `tcluster-cluster-kserve` in `infra/components/`:

- Deploy kserve-controller-manager
- Deploy webhook
- Install CRDs (InferenceService, ServingRuntime, ClusterServingRuntime)
- Configure for Standard deployment mode (not Knative)
- Integrate with existing KEDA installation

### DONE [TC-004-02] Create ClusterServingRuntime for SGLang

*Closed: 2026-01-27*

Define reusable runtime template for SGLang inference servers:

``` yaml
apiVersion: serving.kserve.io/v1alpha1
kind: ClusterServingRuntime
metadata:
  name: sglang
spec:
  supportedModelFormats:
    - name: huggingface
      autoSelect: true
  containers:
    - name: kserve-container
      image: lmsysorg/sglang:latest
      args: ["python3", "-m", "sglang.launch_server", ...]
```

### TODO [TC-004-03] Create ClusterServingRuntime for vLLM

Define reusable runtime template for vLLM inference servers.

### DONE [TC-004-04] Migrate sglang-qwen25-7b to InferenceService

*Closed: 2026-01-27*

Convert existing `gitops/services/sglang-qwen25-7b/` from raw Deployment to InferenceService:

- Create InferenceService manifest
- Configure KEDA ScaledObject integration
- Add Tailscale service for private access
- Verify `just inference-up/down` commands work
- Remove old Deployment-based manifests

### DONE [TC-004-05] Update LiteLLM config for KServe endpoints

*Closed: 2026-01-27*

Configure LiteLLM with stable KServe InferenceService endpoints:

``` yaml
- model_name: self-qwen25-7b
  litellm_params:
    model: openai/Qwen/Qwen2.5-7B-Instruct
    api_base: http://sglang-qwen25-7b.sglang-qwen25-7b.svc:80/v1
    api_key: "none"
```

Endpoints are stable - no dynamic registration needed.

### DONE [TC-004-06] Enhance inference-status command

*Closed: 2026-01-27*

Update `just inference-status` to query InferenceServices and show:

    === Inference Services ===
    sglang-qwen25-7b    Ready    10m
      Tailscale: https://sglang-qwen25-7b.tail1234.ts.net
      LiteLLM:   model=self-qwen25-7b

    vllm-mistral-7b    Pending  2m (loading model...)

    === GPU Nodes ===
    ip-10-0-1-23     g6e.2xlarge   Ready   12m

### DONE [TC-004-07] Update justfile for InferenceService

*Closed: 2026-01-27*

Update `just inference-up/down` to work with InferenceService:

- `inference-up`: Scale InferenceService replicas 0 → 1
- `inference-down`: Scale InferenceService replicas to 0
- Verify compatibility with KServe's scaling model

### DONE [TC-004-08] Document KServe architecture

*Closed: 2026-01-27*

Update docs/guides/04-gpu-workloads.md with:

- KServe architecture overview
- InferenceService vs raw Deployment
- ServingRuntime templates
- LiteLLM integration (stable endpoints)
- Tailscale vs public access patterns
- Developer workflow with `just` commands

### TODO [TC-004-09] Create additional model InferenceServices

Once sglang-qwen25-7b is working, create InferenceServices for other models:

- vllm-qwen25-7b (same model, different backend)
- sglang-mistral-7b
- Additional models as needed

## Questions

### DECIDED KServe Standard mode vs raw Deployments

**Decision:** Adopt KServe Standard mode.

KServe provides cleaner abstraction (InferenceService CRD), ServingRuntime templates, and stable endpoints. The controller overhead is minimal (100m CPU, 300Mi mem) and justified by the benefits.

### DECIDED Knative for this cluster

**Decision:** Do not use Knative.

Knative's auto-wake from zero is designed for fast cold starts (seconds). With 15-20 minute GPU cold starts (node provisioning + model loading), auto-wake provides no practical benefit. It would make requests hang for 15+ minutes instead of failing fast with a clear "service not running" error.

Developers already expect to manually spin up services and wait. Standard mode with KEDA provides the scale-to-zero behavior we need without Knative complexity.

**Revisit if:** Cold starts improve significantly (model caching, smaller models) or production SLAs require true serverless semantics.

### DECIDED Gateway API Inference Extension

*Closed: 2026-01-27*

Should we evaluate the Gateway API Inference Extension for model-aware routing? This could provide sophisticated routing (prefix cache awareness, LoRA adapters) in the future.

**Status:** Not needed now. LiteLLM with static KServe endpoints is sufficient. Revisit when routing complexity increases.

- Read: <https://gateway-api-inference-extension.sigs.k8s.io/>

### DECIDED LiteLLM registration approach

**Decision:** Use stable KServe endpoints. No dynamic registration needed.

KServe InferenceService endpoints persist even at zero replicas (return 503 when scaled down). LiteLLM can be configured with static endpoint URLs. This eliminates the need for a reconciliation job.

## References

- [KServe Documentation](https://kserve.github.io/website/)
- [LiteLLM Model Management](https://docs.litellm.ai/docs/proxy/model_management)
- [Gateway API Inference Extension](https://gateway-api-inference-extension.sigs.k8s.io/)
- [NVIDIA Dynamo Kubernetes](https://docs.nvidia.com/dynamo/latest/kubernetes/README.html)
- [Grove - Kubernetes AI Inference Orchestration](https://github.com/ai-dynamo/grove)
- [002 - GPU Workload Management and Scale-to-Zero](002-gpu-workload-management.md)
