# 011 - GenAI Telemetry Standardization - OTel Semantic Conventions

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

> Historical record. LiteLLM is excluded from this release; Bifrost is the gateway.
> References to LiteLLM below describe the old system, not a supported deployment path.

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Living (frozen at snapshot)
- **Created:** 2026-03-26
- **Last modified:** 2026-03-26

> **Status (snapshot 2026-06; OTel GenAI spec status as of 2026-03):** The OTel GenAI conventions have moved on since this was written; check the current spec before copying names. Implemented in code: the Alloy relabeling for Bifrost duration histograms (in `tcluster-cluster-monitoring`) and the GenAI Overview dashboard (`observability/dashboards/genai-overview.json`). Not done: the SGLang `--otlp-traces-endpoint` fix found in TC-011-04.

## Summary

Standardize tcluster's GenAI telemetry on the [OTel GenAI Semantic Conventions](https://opentelemetry.io/docs/specs/semconv/gen-ai/), the CNCF-governed specification for AI/LLM observability. This document serves as both a reference for what we currently collect and a normalization target as the cluster evolves.

This is a **Living** reference document — it will be updated as services are added, the OTel GenAI spec matures (currently Development stability), and our telemetry coverage expands.

This doc covers the **semantic standard** (what metrics/traces should look like and what attributes they carry). The pipeline background (which data goes where, why Phoenix, why no streaming layer) came from an earlier telemetry design that was retired; the parts that still apply are summarized under [Background](#background-telemetry-tracks-and-phoenix).

## Background: Telemetry Tracks and Phoenix

### Why Three Tracks?

Not all telemetry is equal, so it goes to three kinds of destination:

| Data Type | Size | Query Pattern | Right Home |
|----|----|----|----|
| Inference latency, token counts | Small (numbers) | Time-series aggregation | Grafana (Prometheus) |
| Request traces (spans) | Small-medium | Trace ID lookup, service map | Grafana (Tempo) |
| Log lines (errors, events) | Small per line | Full-text search, label filter | Grafana (Loki) |
| Full LLM prompts/responses | *Large (1-50KB each)* | Prompt replay, evaluation, debugging | *Phoenix* |
| Large structured events and binary artifacts (e.g. images) | *Large* | Lookup by ID, replay | *S3 object store* |
| Aggregate analytics | Computed | OLAP (group-by, percentiles across dimensions) | *Phoenix or DuckDB* |

### Phoenix vs Other Options Considered

| Tool | Prompt Storage | Self-Hosted | LiteLLM Native | UI | Cost |
|----|----|----|----|----|----|
| *Phoenix* | Yes (PostgreSQL) | Yes (free) | `arize_phoenix` callback | Full trace UI + playground | Free |
| Langfuse | Yes | Yes (OSS) | `langfuse` callback | Good UI | Free (OSS) / paid (cloud) |
| LiteLLM S3 | Yes (S3 JSON) | N/A | `s3` callback | None (raw files) | S3 costs only |
| Custom stream processor → S3 | Yes (Parquet) | N/A | Custom | None | S3 + compute |
| Grafana Tempo | Spans only (no prompts) | Via Alloy | `otel` callback | Tempo UI | Grafana Cloud pricing |

Phoenix wins because: native LiteLLM integration, full prompt/response storage with UI, free self-hosted, PostgreSQL backend (can use the existing RDS), and a prompt playground for iterating on prompts during development. Langfuse is a credible alternative; Phoenix was chosen because it is more evaluation-focused and has the playground.

### No Streaming Layer

Large non-LLM events go straight to S3 rather than through a streaming layer. A two-engineer team doesn't need a 3-broker Kafka cluster to log events. The upgrade path to Redpanda stays clean: the writer's input swaps from HTTP to a Kafka consumer.

## Motivation

We have four GenAI telemetry sources emitting metrics and traces with inconsistent naming conventions:

| Source  | Metric Prefix     | Traces        | Spec Alignment  |
|---------|-------------------|---------------|-----------------|
| LiteLLM | `gen_ai_client_*` | GenAI semconv | ~80%            |
| Bifrost | `bifrost_*`       | GenAI semconv | Traces only     |
| SGLang  | `sglang_*`        | OTEL to Alloy | Engine-specific |
| vLLM    | `vllm:*`          | OTEL to Alloy | Engine-specific |

This means:

- No unified dashboard can query across both proxies without hardcoding metric names
- Adding a new proxy or engine requires custom dashboard work
- We can't leverage community GenAI dashboards or tooling built on the spec

The OTel GenAI Semantic Conventions provide a vendor-neutral standard. Adopting it now — while the spec is still Development — positions us to benefit as the ecosystem matures and more tools adopt it natively.

## OTel GenAI Semantic Conventions Reference

Spec source: [open-telemetry/semantic-conventions (docs/gen-ai)](https://github.com/open-telemetry/semantic-conventions/tree/main/docs/gen-ai)

### Spec Metrics

#### Client Metrics (proxy/gateway layer)

| Metric | Type | Unit | Requirement | Description |
|----|----|----|----|----|
| `gen_ai.client.operation.duration` | Histogram | s | **Required** | End-to-end operation duration |
| `gen_ai.client.token.usage` | Histogram | {token} | Recommended | Input and output token counts |

#### Server Metrics (inference engine layer)

| Metric | Type | Unit | Requirement | Description |
|----|----|----|----|----|
| `gen_ai.server.request.duration` | Histogram | s | Recommended | Time to last byte / last token |
| `gen_ai.server.time_to_first_token` | Histogram | s | Recommended | TTFT for successful responses |
| `gen_ai.server.time_per_output_token` | Histogram | s | Recommended | TPOT after first token |

#### Required Attributes (all metrics)

| Attribute | Type | Requirement | Description |
|----|----|----|----|
| `gen_ai.operation.name` | string | Required | Operation type (chat, embeddings, etc.) |
| `gen_ai.provider.name` | string | Required | Provider identifier |
| `gen_ai.request.model` | string | Conditionally Req'd | Model name if available |
| `gen_ai.response.model` | string | Recommended | Actual model name used |
| `gen_ai.token.type` | string | Required (token.usage) | "input" or "output" |
| `error.type` | string | Conditionally Req'd | If operation errored |
| `server.address` | string | Recommended | Server host |

### Spec Spans

#### Naming Convention

Span names follow: `<operation_name> <model_name>`

Examples: `chat gpt-4`, `embeddings titan-embed-v2`, `execute_tool web_search`

#### Span Types

| Operation        | Span Kind | Required Attributes                             |
|------------------|-----------|-------------------------------------------------|
| Inference (chat) | CLIENT    | `gen_ai.operation.name`, `gen_ai.provider.name` |
| Embeddings       | CLIENT    | `gen_ai.operation.name`, `gen_ai.provider.name` |
| Tool Execution   | INTERNAL  | `gen_ai.operation.name`, `gen_ai.tool.name`     |
| Create Agent     | CLIENT    | `gen_ai.operation.name`, `gen_ai.provider.name` |
| Invoke Agent     | CLIENT    | `gen_ai.operation.name`, `gen_ai.provider.name` |

#### Recommended Span Attributes

| Attribute                        | Type       | Notes                     |
|----------------------------------|------------|---------------------------|
| `gen_ai.request.temperature`     | double     | Temperature setting       |
| `gen_ai.request.top_p`           | double     | Top-p sampling            |
| `gen_ai.request.max_tokens`      | int        | Max tokens to generate    |
| `gen_ai.usage.input_tokens`      | int        | Tokens consumed in prompt |
| `gen_ai.usage.output_tokens`     | int        | Tokens in response        |
| `gen_ai.response.id`             | string     | Unique completion ID      |
| `gen_ai.response.model`          | string     | Actual model used         |
| `gen_ai.response.finish_reasons` | string[] | Why model stopped         |

#### Opt-In Attributes (sensitive content)

| Attribute                    | Notes                                      |
|------------------------------|--------------------------------------------|
| `gen_ai.input.messages`      | Full chat history — sensitive, opt-in only |
| `gen_ai.output.messages`     | Model responses — sensitive, opt-in only   |
| `gen_ai.system_instructions` | System prompt — sensitive, opt-in only     |

### Spec Events

| Event | Purpose |
|----|----|
| `gen_ai.client.inference.operation.details` | Full request/response details (opt-in) |
| `gen_ai.evaluation.result` | Evaluation quality/accuracy results |

### Provider-Specific Conventions

The spec includes conventions for: Anthropic, AWS Bedrock, Azure AI, OpenAI, and MCP. Since our Bedrock models route through LiteLLM/Bifrost, the provider-specific conventions apply at the proxy span level (`gen_ai.provider.name` = `aws.bedrock`).

### Migration Notes

The spec provides an opt-in migration mechanism via: `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental`

Instrumentations should not change their default semconv version without this flag.

## Current State: What We Collect

### LiteLLM (Primary LLM Proxy)

#### Metrics Emitted

| Our Metric | Spec Equivalent | Status |
|----|----|----|
| `gen_ai_client_operation_duration_seconds` | `gen_ai.client.operation.duration` | **Aligned** |
| `gen_ai_client_token_usage` | `gen_ai.client.token.usage` | **Aligned** |
| `gen_ai_client_response_time_to_first_token_seconds` | `gen_ai.server.time_to_first_token` (\*) | Close |
| `gen_ai_client_response_time_per_output_token_seconds` | `gen_ai.server.time_per_output_token` (\*) | Close |
| `gen_ai_client_token_cost_USD` | — | Custom |
| `gen_ai_client_response_duration_seconds` | — | Custom |

(\*) TTFT and TPOT are emitted as `client` metrics by LiteLLM. The spec defines these as `server` metrics. Both are valid — the proxy observes these values from outside.

#### Traces

LiteLLM uses the OTel Python SDK with GenAI callbacks. Spans carry standard attributes: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, token counts, duration, cost, error details.

#### Pipeline

``` example
LiteLLM → Alloy :4319 (delta→cumulative conversion) → Grafana Cloud
LiteLLM → Phoenix :6006 (full prompt/response debugging)
```

LiteLLM hardcodes `AggregationTemporality.DELTA` for histogram metrics. Port 4319 runs a `deltatocumulative` processor. See [guide 07](../guides/07-observability.md) for pipeline details.

#### Key Attributes (from deployment env vars)

| Env Var | Value |
|----|----|
| `OTEL_EXPORTER` | `otlp_http` |
| `OTEL_ENDPOINT` | `http://alloy-otlp-receiver.grafana.svc:4319` |
| `LITELLM_OTEL_INTEGRATION_ENABLE_METRICS` | `true` |

#### Alloy Filtering

High-cardinality labels are dropped in the Alloy pipeline to prevent metric explosion: `hidden_params`, `metadata.user_api_key_*`, `metadata.requester_ip_address`, `metadata.applied_guardrails`, `spend_logs_metadata`.

### Bifrost (Fast AI Gateway)

#### Metrics Emitted

| Our Metric | Spec Equivalent | Gap |
|----|----|----|
| `bifrost_upstream_latency_seconds` | `gen_ai.client.operation.duration` | Rename needed |
| `bifrost_input_tokens_total` | `gen_ai.client.token.usage` (input) | Reshape (counter→histogram) |
| `bifrost_output_tokens_total` | `gen_ai.client.token.usage` (output) | Reshape (counter→histogram) |
| `bifrost_stream_first_token_latency_seconds` | `gen_ai.server.time_to_first_token` | Rename needed |
| `bifrost_stream_inter_token_latency_seconds` | `gen_ai.server.time_per_output_token` | Rename needed |
| `bifrost_success_requests_total` | — | Operational (derive from duration) |
| `bifrost_error_requests_total` | — | Operational (derive from error.type) |
| `bifrost_cost_total` | — | Custom (no spec equiv) |
| `bifrost_cache_hits_total` | — | Custom (no spec equiv) |

#### Traces

Bifrost traces **do** use GenAI semconv attributes:

| Attribute | Status | Source File |
|----|----|----|
| `gen_ai.provider.name` | ✓ Set | `core/schemas/trace.go` (`AttrProviderName`) |
| `gen_ai.request.model` | ✓ Set | `core/schemas/trace.go` (`AttrRequestModel`) |
| `gen_ai.usage.input_tokens` | ✓ Set | `core/schemas/trace.go` (`AttrInputTokens`) |
| `gen_ai.usage.output_tokens` | ✓ Set | `core/schemas/trace.go` (`AttrOutputTokens`) |
| `gen_ai.request.temperature` | ✓ Set | `core/schemas/trace.go` (`AttrTemperature`) |
| `gen_ai.request.max_tokens` | ✓ Set | `core/schemas/trace.go` (`AttrMaxTokens`) |
| `gen_ai.response.id` | ✓ Set | `core/schemas/trace.go` (`AttrResponseID`) |
| `gen_ai.response.model` | ✓ Set | `core/schemas/trace.go` (`AttrResponseModel`) |
| `gen_ai.response.finish_reason` | ✓ Set | `core/schemas/trace.go` (`AttrFinishReason`) |

Bifrost also sets routing-specific attributes (`gen_ai.virtual_key_*`, `gen_ai.routing_rule_*`, `gen_ai.team_*`, `gen_ai.customer_*`) which are outside the spec but useful for governance.

#### Metric Naming: No Config Toggle

Bifrost's `bifrost_*` metric names are hardcoded in `plugins/otel/metrics.go`. There is no configuration to emit `gen_ai.client.*` naming natively. The OTEL plugin's `TraceType` setting (`genai_extension`, `vercel`, `open_inference`) affects trace format only, not metrics.

#### Pipeline

``` example
Bifrost → Alloy :4318 (standard OTLP) → Grafana Cloud
Bifrost → /metrics :8080 (Prometheus scrape)
Bifrost → PostgreSQL (full request logging, 365 day retention)
```

### SGLang (Inference Engine)

#### Metrics Emitted (Prometheus)

| Metric | Type | Description | Spec Scope |
|----|----|----|----|
| `sglang_num_running_reqs` | Gauge | Active requests | Engine-specific |
| `sglang_num_queue_reqs` | Gauge | Queued requests | Engine-specific |
| `sglang_gen_throughput` | Counter | Generation token throughput | Engine-specific |
| `sglang:generation_tokens_total` | Counter | Total generated tokens | Engine-specific |

#### Traces

OTEL traces exported to `Alloy :4318` via `http/protobuf`. Enabled with `--enable-trace` flag.

#### Pipeline

``` example
SGLang → ServiceMonitor (port 9090, /metrics, 30s interval) → Prometheus → Grafana Cloud
SGLang → Alloy :4318 (OTEL traces) → Grafana Cloud Tempo
```

### vLLM (Inference Engine)

#### Metrics Emitted (Prometheus)

| Metric | Type | Description | Spec Scope |
|----|----|----|----|
| `vllm:gpu_cache_usage_perc` | Gauge | GPU KV cache utilization | Engine-specific |
| `vllm:cpu_cache_usage_perc` | Gauge | CPU KV cache utilization | Engine-specific |
| `vllm:num_requests_waiting` | Gauge | Queue depth | Engine-specific |
| `vllm:generation_tokens_total` | Counter | Total generated tokens | Engine-specific |
| `vllm:request_success_total` | Counter | Successful requests | Engine-specific |

#### Traces

OTEL traces exported to `Alloy :4318` via `http/protobuf`. Service name: `vllm`.

#### Pipeline

``` example
vLLM → ServiceMonitor (port 8080, /metrics, 30s interval) → Prometheus → Grafana Cloud
vLLM → Alloy :4318 (OTEL traces) → Grafana Cloud Tempo
```

#### Known Issue: Inconsistent Metric Exposure

Only 3 of 5 vLLM services expose metrics via tailscale-service. `vllm-deepseek-r1-14b` and `vllm-mistral-small-24b` are missing the metrics port definition.

### GPU Hardware (NVIDIA DCGM)

| Metric                 | Type  | Description               |
|------------------------|-------|---------------------------|
| `DCGM_FI_DEV_GPU_UTIL` | Gauge | GPU compute utilization % |
| `DCGM_FI_DEV_FB_USED`  | Gauge | Framebuffer memory used   |
| `DCGM_FI_DEV_FB_FREE`  | Gauge | Framebuffer memory free   |

These are infrastructure metrics, outside GenAI spec scope, but essential for the Inference Engines dashboard.

### Adjacent Tools (Not Normalized)

#### Phoenix (LLM Observability)

Phoenix is a **consumer** of GenAI telemetry, not a producer. It receives full prompt/response traces from LiteLLM via the `arize_phoenix` callback for deep debugging (prompt replay, trace inspection, evaluation). Pipeline:

``` example
LiteLLM → Phoenix :6006 (OTLP HTTP/JSON) → PostgreSQL persistence
```

Phoenix does not emit GenAI-standard metrics or traces back into the Grafana pipeline. Its role is complementary — Grafana Cloud gets operational telemetry (duration, tokens, errors), Phoenix gets the full content for debugging. No normalization needed.

#### MLflow (Experiment Tracking)

MLflow emits standard HTTP server metrics (`http_server_request_duration_seconds`) and container-level resource metrics. These are operational, not GenAI-specific. MLflow pushes OTEL traces to `Alloy :4318`, but these are HTTP request traces, not LLM inference traces.

``` example
MLflow → Alloy :4318 (OTEL traces) → Grafana Cloud Tempo
MLflow → /metrics (Prometheus) → container and HTTP metrics
```

**Future consideration:** The OTel GenAI spec defines a `gen_ai.evaluation.result` event for capturing model evaluation quality/accuracy results. If we adopt MLflow for model evaluation workflows (comparing model outputs, scoring generations), MLflow could become a producer of spec-compliant evaluation events. This would bridge experiment tracking with the GenAI telemetry standard. Not needed today, but worth noting as the spec matures and our evaluation practices evolve.

## Grafana Dashboards

Current dashboards and the metrics they consume:

| Dashboard | Primary Source | Key Metrics |
|----|----|----|
| Bifrost Gateway | Bifrost | `bifrost_{success,error}_requests_total`, `bifrost_upstream_latency_seconds`, `bifrost_{input,output}_tokens_total`, `bifrost_cost_total`, `bifrost_stream_first_token_latency_seconds` |
| LLM Gateway | LiteLLM | `gen_ai_client_operation_duration_seconds`, `gen_ai_client_token_usage`, `gen_ai_client_token_cost_USD`, `gen_ai_client_response_time_to_first_token_seconds` |
| Inference Engines | SGLang + vLLM | `sglang_num_running_reqs`, `vllm:gpu_cache_usage_perc`, `DCGM_FI_DEV_GPU_UTIL` |
| MLflow | MLflow | `http_server_request_duration_seconds`, container metrics |

## Design

### Layer Model

GenAI telemetry in tcluster operates at three distinct layers. The OTel GenAI spec covers layers 1 and 2. Layer 3 is engine-specific and outside the spec.

``` example
┌──────────────────────────────────────────────────────────┐
│ Layer 1: Client (Proxy/Gateway)                          │
│ gen_ai.client.* metrics                                  │
│ Sources: LiteLLM, Bifrost                                │
│ What: request duration, token usage, cost                │
│ Standard: OTel GenAI Semantic Conventions                │
├──────────────────────────────────────────────────────────┤
│ Layer 2: Server (Inference Engine — request-level)       │
│ gen_ai.server.* metrics                                  │
│ Sources: SGLang, vLLM (via OTEL traces)                  │
│ What: request duration, TTFT, TPOT                       │
│ Standard: OTel GenAI Semantic Conventions                │
├──────────────────────────────────────────────────────────┤
│ Layer 3: Runtime (Inference Engine — operational)         │
│ Engine-specific metrics (sglang_*, vllm:*)               │
│ Sources: SGLang, vLLM (via Prometheus)                   │
│ What: queue depth, cache usage, batch size, throughput   │
│ Standard: Engine-native (no spec coverage)               │
├──────────────────────────────────────────────────────────┤
│ Layer 4: Hardware (GPU)                                  │
│ DCGM_FI_* metrics                                        │
│ Sources: NVIDIA DCGM via GPU Operator                    │
│ What: GPU utilization, memory, temperature               │
│ Standard: NVIDIA DCGM                                    │
└──────────────────────────────────────────────────────────┘
```

### Normalization Strategy

#### Layer 1: Client Metrics — Alloy relabeling for Bifrost

LiteLLM already emits `gen_ai.client.*` metrics natively. No changes needed.

Bifrost emits `bifrost_*` metrics with no config toggle for GenAI naming. We normalize via Alloy `otelcol.processor.transform` rules to produce `gen_ai.client.*` metrics alongside the original `bifrost_*` metrics:

| Bifrost Metric | → Normalized Metric |
|----|----|
| `bifrost_upstream_latency_seconds` | `gen_ai.client.operation.duration` |
| `bifrost_input_tokens_total` | `gen_ai.client.token.usage` (type=input) |
| `bifrost_output_tokens_total` | `gen_ai.client.token.usage` (type=output) |
| `bifrost_stream_first_token_latency_seconds` | `gen_ai.server.time_to_first_token` |
| `bifrost_stream_inter_token_latency_seconds` | `gen_ai.server.time_per_output_token` |

Attribute mapping: `model` → `gen_ai.request.model`, `provider` → `gen_ai.provider.name`.

#### Layer 2: Server Metrics — Future

SGLang and vLLM don't natively emit `gen_ai.server.*` metrics. Their Prometheus metrics are engine-specific (Layer 3). However, their OTEL traces already carry request-level data (duration, tokens). Options for the future:

1.  **Derive from traces** — Use Grafana Tempo metrics generation to derive `gen_ai.server.request.duration` from trace span durations
2.  **Engine updates** — As SGLang/vLLM adopt OTel GenAI semconv natively, switch to their `gen_ai.server.*` metrics
3.  **Alloy processor** — Extract server metrics from OTEL trace spans in the Alloy pipeline

Not urgent — the proxy layer (Layer 1) captures the same request-level data from the client side.

#### Layer 3: Runtime Metrics — No change

Engine-specific metrics (`sglang_*`, `vllm:*`) remain as-is. These are operational metrics for capacity planning and debugging, not covered by the GenAI spec.

#### Layer 4: Hardware — No change

DCGM metrics remain as-is. Standard NVIDIA naming.

### Unified Dashboard Strategy

Create a new "GenAI Overview" dashboard that queries only `gen_ai.client.*` metrics, providing a single view across all proxies:

| Panel | Metric | Attributes |
|----|----|----|
| Request Rate | `rate(gen_ai_client_operation_duration_seconds_count)` | by `gen_ai_request_model` |
| Latency P50/P95/P99 | `histogram_quantile(gen_ai_client_operation_duration_seconds_bucket)` | by `gen_ai_request_model` |
| Token Usage | `rate(gen_ai_client_token_usage_sum)` | by `gen_ai_request_model`, `gen_ai_token_type` |
| TTFT | `histogram_quantile(gen_ai_client_response_time_to_first_token_seconds_bucket)` | by `gen_ai_request_model` |
| Error Rate | filter on `error_type` attribute | by `gen_ai_request_model` |

Existing per-service dashboards (Bifrost Gateway, LLM Gateway) remain for deep-dive debugging with service-specific metrics.

## Tasks

Implementation tasks for normalization. Task list frozen at archive. TC-011-02 and TC-011-03 were marked done during release preparation, to match the code; their close dates were not recorded.

### TODO [TC-011-01] Fix vLLM inconsistent metric exposure

Add missing metrics port to `vllm-deepseek-r1-14b` and `vllm-mistral-small-24b` tailscale-service manifests. Currently only 3 of 5 vLLM services expose metrics.

### DONE [TC-011-02] Alloy relabeling for Bifrost duration histograms

Add `otelcol.processor.transform` rules to the Alloy pipeline (in `tcluster-cluster-monitoring` Pulumi component) to produce `gen_ai.*` metrics from Bifrost duration histograms only (per Question 1 decision — type must match):

- `bifrost_upstream_latency_seconds` → `gen_ai.client.operation.duration`
- `bifrost_stream_first_token_latency_seconds` → `gen_ai.server.time_to_first_token`
- `bifrost_stream_inter_token_latency_seconds` → `gen_ai.server.time_per_output_token`

Token counters (`bifrost_{input,output}_tokens_total`) stay as `bifrost_*` — the spec requires Histogram type which can't be produced from counters via relabeling. Keep original `bifrost_*` metrics intact alongside normalized names.

### DONE [TC-011-03] Build unified GenAI Overview dashboard

Create a new Grafana dashboard in `observability/dashboards/` that queries only `gen_ai.client.*` metrics. Should work across both LiteLLM and Bifrost (after relabeling). Panels: request rate, latency percentiles, token usage, TTFT, error rate.

### DONE [TC-011-04] Verify inference engine trace attributes

*Closed: 2026-03-26*

Verified [2026-03-26]. Findings:

**SGLang traces are broken.** The `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` env var is ignored by SGLang — it requires `--otlp-traces-endpoint` as a CLI argument. Pod logs show: `Failed to export span batch code: None, reason: No connection adapters were found for 'localhost:4317'`

SGLang span attributes partially align with spec:

- **Aligned:** `gen_ai.request.temperature`, `gen_ai.request.top_p`, `gen_ai.request.max_tokens`, `gen_ai.response.model`, `gen_ai.response.finish_reasons`
- **Misnamed:** Uses `gen_ai.usage.completion_tokens` / `prompt_tokens` instead of spec's `output_tokens` / `input_tokens`
- **Missing (required):** `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`

**vLLM tracing unverifiable** — all vLLM pods scaled to zero. Configuration looks correct (env vars set) but could not confirm traces are generated or exported.

**Follow-up needed:** Fix SGLang `--otlp-traces-endpoint` CLI arg in `sglang-runtime.yaml`. This is out of scope for this design doc — file as a separate bug fix.

### TODO [TC-011-05] Track OTel GenAI spec maturity

The spec is currently `Development` stability. Monitor for graduation to `public-preview` or `stable`. Key milestones:

- Metric names may change before stabilization
- `OTEL_SEMCONV_STABILITY_OPT_IN` flag controls migration
- Bifrost may add native `gen_ai.*` metric support (track `TraceType` config)
- SGLang/vLLM may add native `gen_ai.server.*` metrics

## Questions

### DECIDED Only normalize metrics where the type matches (duration histograms)

The spec defines `gen_ai.client.token.usage` as a Histogram with `{token}` unit. Bifrost emits `bifrost_input_tokens_total` as a Counter. Alloy relabeling can rename the metric but can't change its type from Counter to Histogram.

Decision: Only normalize Bifrost metrics where the Prometheus type already matches the spec type — i.e., the duration histograms (`bifrost_upstream_latency_seconds`, `bifrost_stream_first_token_latency_seconds`, `bifrost_stream_inter_token_latency_seconds`). Token counters stay as `bifrost_*` until Bifrost adds native `gen_ai.*` support or the spec accommodates counters. Mixing types under spec names would confuse dashboard authors and break query semantics.

### DECIDED Defer upstream contribution to Bifrost

Bifrost is open source. We could contribute a PR to add `gen_ai.client.*` metric naming as a configuration option (alongside existing `bifrost_*` naming).

Decision: Defer. We want more time using Bifrost to confirm it stays in our stack before taking on an obligation to support upstream patches. Revisit once (a) we're confident Bifrost is a long-term keeper, and (b) the OTel GenAI spec stabilizes past Development.

### OPEN Double-counting when proxy routes to self-hosted engines

When inference flows through LiteLLM or Bifrost to a self-hosted SGLang/vLLM engine, both the proxy and the engine emit metrics for the same request. The proxy emits `gen_ai.client.*` (Layer 1) and the engine emits `sglang:*` / `vllm:*` (Layer 3).

This is by design — the layers measure different things (client-observed latency vs server-side processing). However, dashboards that aggregate across layers could double-count requests or tokens. For example, a "total requests" panel summing both `gen_ai_client_operation_duration_seconds_count` and `sglang:num_requests_total` would count proxy-to-self-hosted requests twice.

Not fixing now. The current dashboards are layer-specific (GenAI Overview for Layer 1, Inference Engines for Layer 3), so double-counting doesn't occur. If we build a combined dashboard later, we'll need to filter by source or use `job` labels to distinguish proxy vs direct traffic.

### DECIDED Cost metrics are custom and that's fine

Neither `gen_ai_client_token_cost_USD` (LiteLLM) nor `bifrost_cost_total` (Bifrost) have spec equivalents. Cost tracking is business-specific. We keep these as custom metrics.

### DECIDED Engine runtime metrics stay engine-native

`sglang_*`, `vllm:*`, and `DCGM_FI_*` metrics are outside the GenAI spec scope. They provide essential operational visibility (cache, queue, GPU) that the spec intentionally doesn't cover. No normalization needed.
