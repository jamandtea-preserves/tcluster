# Observability and LLM Tracing

> Snapshot: June 2026. This release removes LiteLLM. Its historical OTEL incident is retained in
> the RCA collection, but its callbacks are not an active integration in this tree.

## Operational Telemetry

Grafana Alloy collects Kubernetes logs, metrics and traces. Bifrost exposes its own request
metrics and dashboard; see [Bifrost](12-bifrost-inference.md). The monitoring component retains
some historical normalization rules and the DELTA-to-CUMULATIVE receiver on port 4319. They do
not install a gateway or establish a Phoenix export path.

## Phoenix: Retained as an Optional Example

Phoenix remains in `gitops/examples/phoenix`, with a PostgreSQL database and a private service
at `http://phoenix-dev-tcluster`. It sits outside the auto-discovered `gitops/services/` tree, so
ArgoCD does not deploy it unless you apply `gitops/examples/phoenix/application.yaml`. It was
not an established part of the team's workflow.
Keeping the manifests does not mean application traces arrive there automatically. Configure
and validate an explicit application-to-Phoenix export path if you adopt it; this release makes
no claim that Bifrost exports to Phoenix out of the box.

The example has no application authentication. Restrict the service with your own tailnet
policy and treat any collected prompts and responses as sensitive. [Tailscale](10-tailscale.md)
explains the network boundary. Add application authentication if your access model needs it.

```bash
just kubectl get pods -n phoenix
just kubectl port-forward svc/phoenix -n phoenix 6006:6006
# Browse http://localhost:6006 while the port-forward is running.
```

The `phoenix` database is initialized by the ArgoCD PreSync Job. The example retains
`arizephoenix/phoenix:version-13.8.0`; review its current release and security guidance before use.

## Inference Engine Metrics

### What It Is

ServiceMonitors scrape Prometheus metrics directly from SGLang and vLLM inference pods. These metrics are picked up by Alloy and forwarded to both Grafana Cloud and the local Prometheus (used by KEDA for autoscaling).

### How It Works

Two ServiceMonitor resources in `gitops/platform/inference-metrics/` match inference pods by label:

| Engine | Label Selector | Metrics Port | Metrics Path |
|--------|---------------|--------------|--------------|
| SGLang | `tcluster.jamandtea.net/inference-engine: sglang` | 9090 | `/metrics` |
| vLLM | `tcluster.jamandtea.net/inference-engine: vllm` | 8080 | `/metrics` |

Metrics are only collected when inference pods are running (GPU nodes are up).

### Available Metrics

**SGLang metrics** (prefix `sglang_*`):
- Request counts and latency
- Tokens per second throughput
- Batch size distribution
- KV cache hit rate and utilization
- Queue depth

**vLLM metrics** (prefix `vllm_*`):
- Request counts and latency
- Generation throughput
- Cache utilization
- Pending/running request counts

### Verifying Metrics

```bash
# Check ServiceMonitors exist
just kubectl get servicemonitors -n kserve

# When an inference pod is running, check its metrics endpoint directly
just kubectl port-forward -n kserve svc/sglang-qwen35-9b-predictor 9090:9090
curl http://localhost:9090/metrics | head -50

# Check Alloy is scraping (look for the target in Alloy's /targets page)
just kubectl port-forward -n grafana svc/alloy-metrics 12345:80
# Visit http://localhost:12345/targets in your browser
```

### Key Files

| File | Purpose |
|------|---------|
| `gitops/platform/inference-metrics/servicemonitor-sglang.yaml` | SGLang ServiceMonitor |
| `gitops/platform/inference-metrics/servicemonitor-vllm.yaml` | vLLM ServiceMonitor |

## Argo Workflows UI

Argo Workflows provides a web UI for managing and monitoring workflow executions.

**URL:** http://argo-workflows-dev-tcluster (requires Tailscale)

The server UI was enabled as part of the chart upgrade to 0.47.4.

### Verifying Access

```bash
# Check Argo Workflows pods
just kubectl get pods -n argo-workflows

# Check Tailscale service
just kubectl get svc -n argo-workflows -l tailscale.com/hostname=argo-workflows-dev-tcluster
```

## Next Steps

- [Model Cache](08-model-cache.md) -- EFS shared model cache for inference
- [Accessing Services](05-accessing-services.md) -- Full list of service endpoints
