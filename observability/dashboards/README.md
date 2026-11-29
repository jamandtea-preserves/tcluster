# Grafana Cloud Dashboards

Dashboard JSON files managed as code. Deploy to Grafana Cloud via `just` recipes.

## Dashboards

- `bifrost-gateway.json` - Bifrost Gateway: requests/sec, upstream latency, tokens, cost, cache hits, TTFT, inter-token latency
- `mlflow.json` - MLflow: API request rate/latency, error rate, pod resource usage, S3 artifact operations
- `inference-engines.json` - Inference Engines: GPU utilization, batch size, KV cache, queue depth, tokens/sec
- `genai-overview.json` - GenAI Overview: request rate, latency, time to first token and inter-token latency by model, on OTel GenAI semconv names
- `tcluster-gpu.json` - tcluster GPU: per-GPU metrics from the DCGM exporter
- `tcluster-gpu-scheduling.json` - tcluster GPU Scheduling: KAI queue and scheduling state

## Deploy

```bash
# Push all dashboards to Grafana Cloud
just dashboard-push

# Push a specific dashboard
just dashboard-push-one observability/dashboards/bifrost-gateway.json
```

## Manual Import (fallback)

1. Open Grafana Cloud at https://your-stack.grafana.net
2. Go to Dashboards → Import
3. Upload the JSON file
4. Select the appropriate data source (Prometheus for metrics, Tempo for traces)

## Adding New Dashboards

1. Create the dashboard in Grafana Cloud UI
2. Export as JSON (Share → Export → Save to file)
3. Save to this directory
4. Run `just dashboard-push` to ensure it round-trips correctly
