# GPU Workloads

This guide describes the model overlays included in the June 2026 source snapshot. Read
[snapshot versions](../snapshot.md) before deploying: the generic engine runtimes are
pinned to tagged releases that are not the nightly builds the cluster ran, so validate them.

## Placement and Capacity

The GPU Operator supplies `nvidia.com/gpu.memory` and `nvidia.com/gpu.product` labels. Workloads
request VRAM ranges, a KAI queue and a PriorityClass rather than a node-group name. GPU nodes
carry `nvidia.com/gpu:NoSchedule`; spot nodes also carry
`node.jamandtea.net/preemptible:NoSchedule`. Review tolerations and affinity in the rendered runtime.

The supplied GPU node groups start at zero. A pending GPU pod can cause Cluster Autoscaler to
add capacity, subject to quota, instance availability and scheduling constraints. Queues and
priority determine placement; they cannot guarantee available AWS capacity.

## Included Models

KServe uses Standard mode without Knative. The included InferenceServices select a generic
`sglang` or `vllm` ClusterServingRuntime and mount the shared `model-cache` PVC.

| Engine | Model | Overlay |
|---|---|---|
| SGLang | Qwen3.5 9B | `gitops/inference/sglang/qwen35-9b` |
| SGLang | Qwen3.5 27B FP8 | `gitops/inference/sglang/qwen35-27b` |
| vLLM | Qwen3.5 9B | `gitops/inference/vllm/qwen35-9b` |
| vLLM | Qwen3.5 27B FP8 | `gitops/inference/vllm/qwen35-27b` |

Overlays patch model ID, service identity and private hostname from their engine's base. Other
model names in Bifrost's historical catalog have no overlay here. Remove unused providers or
supply and validate your own model definitions.

## Starting and Stopping a Model

The bases use `minReplicas: 0`, `maxReplicas: 1` and
`serving.kserve.io/autoscalerClass: none`. There is no active GPU watchdog to shut forgotten
models down, and requests do not automatically wake models in this configuration.

To start one model, add this operation to its existing InferenceService JSON patch in the
model overlay's `kustomization.yaml`:

```yaml
- op: replace
  path: /spec/predictor/minReplicas
  value: 1
```

Render that overlay with `kustomize build`, commit to your own repo and let ArgoCD sync it.
Watch the InferenceService, predictor pod, KAI queue and Cluster Autoscaler. Downloads and model
loading can take several minutes after capacity is available.

```bash
just inference-status
just kubectl get inferenceservices -n kserve
just kubectl get pods -n kserve
just kubectl get nodes
```

When done, set the patch value back to 0 and commit. Do not edit a shared base to start only one
model: it is reused by the engine's other overlays.

`just inference-down-all` is an emergency operation that bypasses GitOps. Push matching zero
replicas to git promptly, since ArgoCD self-heal can restore the replicas git still asks for.
The former per-model start/stop recipes are not included.

## Calling a Model

Use Bifrost for gateway access. Its example is private and has no client authentication, so
restrict both its API and administrative dashboard with tailnet policy.

```bash
curl http://bifrost-dev-tcluster/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"sglang-qwen35-9b/Qwen/Qwen3.5-9B","messages":[{"role":"user","content":"Hello!"}]}'
```

An in-cluster client uses `http://bifrost.bifrost.svc:8080/v1`; a direct predictor client uses
`http://sglang-qwen35-9b-predictor.kserve.svc:80/v1`. Calls fail while a model is stopped or not
ready. [Bifrost](12-bifrost-inference.md) describes provider/model naming and configuration.

## Adapting or Adding a Model

Copy a nearby overlay and update Kubernetes names, labels, hostname, model ID and arguments.
Check the model's license and engine support. Measure VRAM with your actual context length,
dtype and concurrency; parameter count alone is not a capacity measurement. Review runtime
images and GPU affinity, render the overlay, and update the Bifrost provider. Validate on a GPU
before relying on the model.

For Pending pods, check affinity, tolerations, queue quota, AWS quota and instance availability.
For loading failures, inspect logs, the shared cache, model access and engine compatibility.
[Model Cache](08-model-cache.md), [Observability](07-observability.md), and the
[capacity timeline](../timeline.md) cover the underlying patterns.
