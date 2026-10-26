# Bifrost Inference Gateway

Snapshot: June 2026.

[Bifrost](https://github.com/maximhq/bifrost) is an AI gateway written in Go. In tcluster it gives
one OpenAI-compatible URL in front of AWS Bedrock models and the self-hosted KServe engines (SGLang
and vLLM), with built-in request logging and metrics. Bifrost is the only gateway included in this
release. The historical comparison at the end describes the earlier evaluation of LiteLLM.

## Access

| Method | URL | Purpose |
|---|---|---|
| **Tailscale** | `http://bifrost-dev-tcluster` | API and dashboard |
| **In cluster** | `http://bifrost.bifrost.svc:8080` | API for workloads |

Bifrost has no client authentication in this configuration. We used it over the tailnet, where
tailnet membership is the access check. The dashboard on the same port shows every prompt and
response and can change provider configuration, so it is an admin surface.

To expose Bifrost outside the tailnet, put it on the public gateway only with a `SecurityPolicy`
that requires a client key ([External API Gateway](06-external-api-gateway.md)), and keep the
dashboard paths off that route.

## Model Naming

Bifrost uses `provider/model`. There are three provider types:

| Provider type | Format | Example |
|---|---|---|
| AWS Bedrock | `bedrock/<friendly-name>` | `bedrock/claude-sonnet-4.5` |
| Self-hosted vLLM | `vllm-<name>/<hf-model-id>` | `vllm-qwen35-9b/Qwen/Qwen3.5-9B` |
| Self-hosted SGLang | `sglang-<name>/<hf-model-id>` | `sglang-qwen35-27b/Qwen/Qwen3.5-27B-FP8` |

Each self-hosted provider name matches a KServe InferenceService, and its base URL is that
service's predictor (`http://<engine>-<model>-predictor.kserve.svc:80`).

## Quick Start

### List Models

```bash
curl -s http://bifrost-dev-tcluster/v1/models | jq '.data[].id'
```

### Bedrock Models

Available whenever Bedrock model access is enabled in your account and region:

```bash
curl -s http://bifrost-dev-tcluster/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "bedrock/claude-sonnet-4.5",
    "messages": [{"role": "user", "content": "Hello!"}],
    "max_tokens": 100
  }'
```

Bifrost signs Bedrock calls with its ServiceAccount's IRSA role, so no AWS keys are configured.

### Self-Hosted Models

Self-hosted models run on GPU nodes that exist only while a model is scaled up. Models ship at
`minReplicas: 0`; set it to 1 in the model's overlay under `gitops/inference/<engine>/<model>/`,
commit and push ([Accessing Services](05-accessing-services.md#starting-a-model)). Then check
readiness:

```bash
esc run <org>/tcluster/dev -- kubectl get inferenceservice -n kserve \
  -o custom-columns='NAME:.metadata.name,MIN:.spec.predictor.minReplicas,READY:.status.conditions[?(@.type=="Ready")].status'
```

Once Ready:

```bash
# SGLang
curl -s http://bifrost-dev-tcluster/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "sglang-qwen35-27b/Qwen/Qwen3.5-27B-FP8",
    "messages": [{"role": "user", "content": "Explain quicksort in 2 sentences."}],
    "max_tokens": 100
  }'

# vLLM
curl -s http://bifrost-dev-tcluster/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "vllm-qwen35-9b/Qwen/Qwen3.5-9B",
    "messages": [{"role": "user", "content": "What is 2+2?"}],
    "max_tokens": 50
  }'
```

Nothing scales models down automatically in this snapshot. Set `minReplicas` back to 0 when you
are done, or the GPU node keeps running.

### Streaming

Add `"stream": true` to any request:

```bash
curl -s -N http://bifrost-dev-tcluster/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "bedrock/nova-lite",
    "messages": [{"role": "user", "content": "Count to 10."}],
    "max_tokens": 100,
    "stream": true
  }'
```

## Bedrock Models

The config in `gitops/services/bifrost/base/configmap.yaml` maps friendly names to Bedrock model
IDs and inference profiles in us-east-1, as of the snapshot:

| Family | Models |
|---|---|
| **Anthropic Claude** | `claude-opus-4.5`, `claude-opus-4.1`, `claude-sonnet-4.5`, `claude-sonnet-4`, `claude-haiku-4.5`, `claude-3.5-haiku`, `claude-3-haiku` |
| **Amazon Nova** | `nova-premier`, `nova-pro`, `nova-lite`, `nova-micro` |
| **DeepSeek** | `deepseek-r1` |
| **Meta Llama** | `llama-4-maverick`, `llama-4-scout`, `llama-3.3-70b`, `llama-3.2-90b`, `llama-3.2-11b`, `llama-3.2-3b`, `llama-3.2-1b`, `llama-3.1-70b`, `llama-3.1-8b` |
| **Mistral** | `mistral-large-3`, `pixtral-large`, `magistral-small`, `ministral-8b`, `ministral-3b`, `mixtral-8x7b` |
| **Qwen** | `qwen3-32b`, `qwen3-coder-30b` |
| **Cohere** | `command-r-plus`, `command-r` |
| **Google Gemma** | `gemma-3-27b`, `gemma-3-12b`, `gemma-3-4b` |

Call any of them as `bedrock/<name>`. Bedrock's model list changes often; check it before you
copy the map.

## Self-Hosted Models

The models with overlays in this repo:

| Provider name | Engine | HF model ID | Call as |
|---|---|---|---|
| `sglang-qwen35-9b` | SGLang | `Qwen/Qwen3.5-9B` | `sglang-qwen35-9b/Qwen/Qwen3.5-9B` |
| `sglang-qwen35-27b` | SGLang | `Qwen/Qwen3.5-27B-FP8` | `sglang-qwen35-27b/Qwen/Qwen3.5-27B-FP8` |
| `vllm-qwen35-9b` | vLLM | `Qwen/Qwen3.5-9B` | `vllm-qwen35-9b/Qwen/Qwen3.5-9B` |
| `vllm-qwen35-27b` | vLLM | `Qwen/Qwen3.5-27B-FP8` | `vllm-qwen35-27b/Qwen/Qwen3.5-27B-FP8` |

The Bifrost config also declares providers for models we ran but whose overlays are not in this
repo (Qwen3.5-35B-A3B, Mistral Small 3.1 24B, DeepSeek-R1-Distill-Qwen-14B, Gemma 2 9B). Calls to
them fail until you add an overlay; [gitops/README.md](../../gitops/README.md) shows how.

## Response Extras

Bifrost adds an `extra_fields` object with operational metadata:

```json
{
  "extra_fields": {
    "request_type": "chat_completion",
    "provider": "sglang-qwen35-27b",
    "model_requested": "Qwen/Qwen3.5-27B-FP8",
    "latency": 891,
    "chunk_index": 0
  }
}
```

It shows which provider handled a request and the upstream latency in milliseconds.

## Observability

Bifrost reports through three channels, all set up by the shipped config.

### 1. OTLP to Alloy (Traces and Metrics)

The `otel` plugin sends traces and metrics to the in-cluster Alloy receiver, which forwards them to
Grafana Cloud in our setup. Search traces by:

- `service.name = bifrost` for gateway spans;
- `service.name = vllm` or `service.name = sglang` for engine spans, while models run.

Metrics, pushed every 15 seconds:

| Metric | Type | Measures |
|---|---|---|
| `bifrost_success_requests_total` | counter | Successful requests by model and provider |
| `bifrost_error_requests_total` | counter | Failed requests by model and provider |
| `bifrost_upstream_requests_total` | counter | All upstream requests |
| `bifrost_input_tokens_total` | counter | Input tokens by model |
| `bifrost_output_tokens_total` | counter | Output tokens by model |
| `bifrost_cost_total` | counter | Estimated cost in USD, from Bifrost's price table |
| `bifrost_upstream_latency_seconds` | histogram | Backend response time |
| `bifrost_stream_first_token_latency_seconds` | histogram | Time to first token, streaming |
| `bifrost_stream_inter_token_latency_seconds` | histogram | Time between tokens, streaming |
| `bifrost_cache_hits_total` | counter | Semantic cache hits, if configured |

Labels on all of them: `model`, `provider`, `method`, `selected_key_name`.

Useful queries:

```promql
# Request rate by model
sum(rate(bifrost_success_requests_total[5m])) by (model)

# P95 upstream latency
histogram_quantile(0.95, sum(rate(bifrost_upstream_latency_seconds_bucket[5m])) by (le, model))

# Token throughput
sum(rate(bifrost_output_tokens_total[5m])) by (model)

# Estimated cost per hour
sum(rate(bifrost_cost_total[5m])) by (model) * 3600

# Error rate, percent
sum(rate(bifrost_error_requests_total[5m])) by (model) /
(sum(rate(bifrost_success_requests_total[5m])) by (model) + sum(rate(bifrost_error_requests_total[5m])) by (model)) * 100
```

### 2. Prometheus Scrape

The `telemetry` plugin serves `/metrics` on port 8080: the same metrics plus standard HTTP
middleware metrics.

```bash
# In cluster
curl http://bifrost.bifrost.svc:8080/metrics | grep bifrost_

# Over the tailnet
curl http://bifrost-dev-tcluster/metrics | grep bifrost_
```

### 3. Dashboard and Request Logs

`http://bifrost-dev-tcluster` serves the built-in dashboard:

- **Request logs:** full prompt and response for every request, searchable by provider, model,
  status, latency, tokens, cost or free text.
- **Provider management:** view and change providers at runtime.
- **Live monitoring:** request counts, error rates, estimated cost.

The `logging` plugin stores logs in Postgres (the shared Aurora cluster, through a database created
by `db-init-job.yaml`). That is everyone's prompts in one table. Set a retention period that fits
your data policy, and limit who can reach the dashboard.

### Inference Engine Signals

| Signal | vLLM | SGLang |
|---|---|---|
| **Prometheus metrics** | ServiceMonitor scrapes `:8080/metrics` | ServiceMonitor scrapes `:9090/metrics` |
| **OTEL traces** | Sent to Alloy via `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` | Sent via `--enable-trace` and OTEL env vars |
| **Logs** | Collected from stdout by the Alloy DaemonSet | Collected from stdout by the Alloy DaemonSet |

The ServiceMonitors are in `gitops/platform/inference-metrics`.

| Metric | Source | Measures |
|---|---|---|
| `vllm:num_requests_running` | vLLM | Requests in flight |
| `vllm:gpu_cache_usage_perc` | vLLM | KV cache use |
| `vllm:avg_generation_throughput_toks_per_s` | vLLM | Generation speed |
| `sglang:num_running_reqs` | SGLang | Requests in flight |
| `sglang:token_usage` | SGLang | Token throughput |
| `DCGM_FI_DEV_GPU_UTIL` | NVIDIA DCGM | GPU compute use, percent |
| `DCGM_FI_DEV_FB_USED` | NVIDIA DCGM | GPU memory used |

## Troubleshooting

### Model Returns 503

The InferenceService is at zero replicas. Scale it up through git and wait for `Ready=True`:

```bash
esc run <org>/tcluster/dev -- kubectl get inferenceservice -n kserve <name>
```

### "model should be in provider/model format"

Use the full `provider/model` name. List what is configured:

```bash
curl -s http://bifrost-dev-tcluster/v1/models | jq '.data[].id'
```

### "no keys found that support model/deployment"

The model part doesn't match the provider's configured model. For self-hosted models, use the
exact Hugging Face model ID shown by `/v1/models`.

### Slow First Request to a Self-Hosted Model

A GPU node is provisioned on demand (a few minutes), then the engine loads the model from the EFS
cache (several more, depending on size). Later requests are fast.

### Bifrost Health

```bash
curl http://bifrost-dev-tcluster/health
esc run <org>/tcluster/dev -- kubectl get pods -n bifrost
esc run <org>/tcluster/dev -- kubectl logs -n bifrost deploy/bifrost --tail=20
```

## Architecture

```
Client (tailnet or in-cluster)
    ↓
Bifrost (amd64, port 8080)
    ├── otel plugin      → Alloy → Grafana Cloud (traces, metrics)
    ├── telemetry plugin → /metrics (Prometheus scrape)
    ├── logging plugin   → Postgres (prompts and responses)
    │
    ├── bedrock/*  → AWS Bedrock (IRSA, us-east-1)
    ├── sglang-*/* → KServe SGLang InferenceService
    └── vllm-*/*   → KServe vLLM InferenceService
                        ↓
                  GPU node (from zero, via Cluster Autoscaler)
                     ├── traces  → Alloy
                     ├── metrics → ServiceMonitor → Alloy
                     └── logs    → Alloy DaemonSet
```

## Comparison with LiteLLM

Only Bifrost ships in this release. This table records the historical gateway comparison;
LiteLLM's configuration and deployment are excluded.

| | Bifrost | LiteLLM |
|---|---|---|
| **Language** | Go: lower latency and memory | Python: larger ecosystem of integrations |
| **Client auth** | None built in here; tailnet, or a gateway `SecurityPolicy` | Master key and virtual keys |
| **Model names** | `provider/model` | Friendly aliases (`claude-sonnet-4`, `self-sglang-qwen35-9b`) |
| **Dashboard** | Built in: request logs, provider management | Admin UI; prompt traces go to Phoenix |
| **Prompt logging** | Postgres | Phoenix (separate service) |
| **Metrics** | Prometheus scrape and OTLP push | OTLP |
| **Config** | Postgres, bootstrapped from `config.json` | YAML ConfigMap |
| **Tailnet URL** | `http://bifrost-dev-tcluster` | `http://litellm-dev-tcluster` |

The design record is `docs/decisions/009-bifrost-and-mlflow-deployment.md`.
