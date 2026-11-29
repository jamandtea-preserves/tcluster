# RCA: LiteLLM OTEL Traces & Metrics Not Reaching Grafana Cloud

> **About this write-up.** People and AI coding agents wrote this together, at the time of the incident. Not every claim in it was checked, including claims about how other projects behave, and not every follow-up it proposes was carried out. We publish it to show how we worked with AI to diagnose and run the cluster in early 2026, not as a verified account of root cause.

> Historical record. LiteLLM is excluded from this release; Bifrost is the gateway.
> References to LiteLLM below describe the old system, not a supported deployment path.

**Date**: 2026-03-06
**Severity**: Observability gap (inference works, telemetry does not)
**Status**: Resolved

## Goal

Run inference through LiteLLM and get:
1. Prompt/response analysis in Phoenix — **WORKING**
2. Traces in Grafana Cloud Tempo (via OTEL → Alloy) — **WORKING**
3. Metrics in Grafana Cloud Mimir (gen_ai.* OTEL metrics) — **WORKING** (pending ArgoCD sync)

## Issue 1: OTEL Traces Going to Phoenix Instead of Grafana Cloud

### Timeline

- **~08:00 PST** — Configured LiteLLM callbacks in `gitops/services/litellm/base/configmap.yaml`:
  - `success_callback: ["otel"]`, `failure_callback: ["otel"]` for Grafana Cloud
  - `callbacks: ["arize_phoenix"]` for Phoenix
- **~08:30** — Discovered LiteLLM `environment_variables` config block doesn't set OS env vars at runtime. Added env vars directly to `deployment.yaml`.
- **~09:00** — Fixed OTEL endpoint: `alloy-receiver.grafana.svc` → `alloy-otlp-receiver.grafana.svc`.
- **~09:30** — Confirmed Phoenix receiving traces (14 traces visible via Phoenix GraphQL API, `POST /v1/traces 200 OK`).
- **~10:00** — Confirmed Grafana Cloud shows 0 traces in Tempo and 0 LiteLLM metrics.
- **~17:16** — Pod restarted (age 14m at investigation time). Startup logs show `Initialized Success Callbacks - ['otel']`.
- **~17:25** — `/health/readiness` confirms active callbacks: `["otel", ..., "ArizePhoenixLogger", ...]`.
- **~17:30** — Sent 4 inference requests via `deepseek-r1`. All returned 200 OK. No OTEL errors in logs.
- **~17:33** — Manual OTEL span test from LiteLLM pod to Alloy: **WORKS** (200 OK, force_flush=True). Proves network path and Alloy config are correct.
- **~17:37** — Enabled `DEBUG_OTEL=true`, sent inference. Debug logs reveal:
  ```
  OTEL config settings=OpenTelemetryConfig(endpoint='http://phoenix.phoenix.svc:6006/v1/traces', ...)
  ```
  **The `otel` callback was sending traces to Phoenix, not to Alloy!**
- **~17:50** — Root cause identified: callback instance reuse bug in LiteLLM.

### Root Cause: Instance Reuse Due to Inheritance Check

LiteLLM's callback initialization uses `isinstance()` to check for existing callback instances before creating new ones. `ArizePhoenixLogger` inherits from `OpenTelemetry`, which creates a collision:

```python
# In litellm_logging.py line 3702 (otel callback init):
for callback in _in_memory_loggers:
    if isinstance(callback, OpenTelemetry):  # <-- ArizePhoenixLogger IS an OpenTelemetry!
        return callback  # Reuses Phoenix's instance instead of creating its own
```

**Initialization order in the proxy:**

1. `litellm_settings` dict is iterated. `callbacks` key (alphabetically before `success_callback`) is processed first.
2. `callbacks: ["arize_phoenix"]` → Creates `ArizePhoenixLogger` with `endpoint=http://phoenix.phoenix.svc:6006/v1/traces`. Added to `_in_memory_loggers`.
3. `success_callback: ["otel"]` → Tries to create `OpenTelemetry`. Finds `ArizePhoenixLogger` in `_in_memory_loggers` (passes `isinstance(_, OpenTelemetry)` check). **Reuses it.**
4. Result: Both `otel` and `arize_phoenix` callbacks point to the same `ArizePhoenixLogger` instance → **all traces go to Phoenix, none to Alloy/Grafana**.

### Fix

Changed `litellm_settings` in configmap to use a single `callbacks` list with `otel` first:

```yaml
# Before (broken):
success_callback: ["otel"]
failure_callback: ["otel"]
callbacks: ["arize_phoenix"]

# After (fixed):
callbacks: ["otel", "arize_phoenix"]
```

**Why this works:** Within a single `callbacks` list, items are processed in order. `otel` creates its `OpenTelemetry` instance first (with Alloy endpoint from `OTEL_ENDPOINT`). Then `arize_phoenix` creates its own `ArizePhoenixLogger` instance — because the `arize_phoenix` handler checks `isinstance(_, ArizePhoenixLogger)` specifically (not the base `OpenTelemetry`), it doesn't find a match and creates a new one.

**Upstream status:** Fixed in LiteLLM v1.81.14-stable — the `otel` callback init now uses `type(callback) is OpenTelemetry` (exact type check) instead of `isinstance`. Our workaround (callback ordering) is still correct and more defensive.

## Issue 2: OTEL Metrics Rejected by Grafana Cloud

### Timeline

- **~18:00** — Enabled `LITELLM_OTEL_INTEGRATION_ENABLE_METRICS=true` on LiteLLM deployment.
- **~18:15** — Sent inference requests. No metrics appearing in Grafana Cloud Mimir.
- **~18:20** — Alloy receiver logs show:
  ```
  Exporting failed. Dropping data. error="not retryable error: Permanent error:
  rpc error: code = InvalidArgument desc = error exporting items, request to
  https://otlp-gateway-<region>.grafana.net/otlp/v1/metrics responded with
  HTTP Status Code 400, Message=otlp parse error: invalid temporality and type
  combination for metric "gen_ai.client.operation.duration"
  ```
- **~18:30** — Inspected LiteLLM source in-pod. `_get_metric_reader()` hardcodes `preferred_temporality={Histogram: AggregationTemporality.DELTA}`. Standard env var `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE` cannot override because the kwarg is passed directly.
- **~18:45** — Manual JSON metric test to Alloy also failed with same error. Confirmed: Grafana Cloud OTLP gateway requires CUMULATIVE temporality for histograms.

### Root Cause: Hardcoded DELTA Temporality in LiteLLM

LiteLLM hardcodes `AggregationTemporality.DELTA` for histogram metrics in `_get_metric_reader()` at two locations (HTTP and gRPC exporters). Grafana Cloud's OTLP gateway only accepts CUMULATIVE temporality for histograms. No upstream fix exists — no issue or PR addresses this.

### Fix: Delta-to-Cumulative Conversion in Alloy

Added a dedicated OTLP receiver on port 4319 in the Alloy pipeline with a `deltatocumulative` processor:

```
LiteLLM Pod (port 4319)
  → otelcol.receiver.otlp "delta_converter"
    → metrics: otelcol.processor.deltatocumulative "default" → Grafana Cloud
    → traces/logs: directly to Grafana Cloud exporter
```

Standard OTLP traffic on port 4318 is unaffected. Only services that need temporality conversion (currently LiteLLM) send to port 4319.

This required:
- `extraConfig` on `alloy-receiver` in the k8s-monitoring Helm chart values
- `stabilityLevel: "experimental"` on the Alloy receiver instance (deltatocumulative is experimental)
- Exposing port 4319 on the alloy-otlp-receiver Service

## Issue 3: k8s-monitoring Helm Chart Upgrade (2.1.4 → 3.8.1)

### Timeline

- **~18:50** — Version audit revealed Alloy v1.8.3 (5 minor versions behind), k8s-monitoring chart 2.1.4 (major version behind).
- **~19:00** — Changed `Pulumi.dev.yaml` from `chart_version: ^2` to `"3.8.1"`. First `pulumi up` attempt.
- **~19:15** — Alloy receiver pod CrashLoopBackOff. Three errors:
  1. `includeDestinations` duplicated destination component blocks
  2. `stabilityLevel` defaulted to `generally-available` — deltatocumulative not recognized
  3. Both `destinations` (list) and `destinationsMap` (map) generated same destination twice
- **~19:25** — Fixed: removed `includeDestinations`, set `stabilityLevel: "public-preview"`. Second `pulumi up`.
- **~19:35** — Still crashing. `public-preview` insufficient — deltatocumulative requires `experimental`. Also, duplicate destinations still present from `destinationsMap`.
- **~19:40** — Fixed: set `stabilityLevel: "experimental"`, removed `destinationsMap`. Third `pulumi up`.
- **~19:50** — All three alloy-receiver pods Running 2/2. Config valid.

### Root Causes of Upgrade Issues

1. **Duplicate destinations:** The Pulumi component provided both `destinations` (v2 list format) and `destinationsMap` (v3 map format) with the same destination name. The Helm chart treated them as two separate destinations and generated all exporter/auth/secret components twice.
2. **Stability level:** `otelcol.processor.deltatocumulative` is an experimental Alloy component. The Alloy instance must be configured with `stabilityLevel: "experimental"` to use it.
3. **`includeDestinations`:** Intended to make destination components available for `extraConfig` references, but the standard pipeline already included them — causing "block already declared" errors.

## Service Version Audit

Conducted during investigation. Prompted pinning LiteLLM and upgrading the monitoring stack.

| Service | Was | Now | Gap |
|---------|-----|-----|-----|
| LiteLLM | `main-latest` (v1.81.3) | `main-stable` | Pinned to stable release |
| Grafana Alloy | v1.8.3 | v1.13.0 | 5 minor versions (via chart upgrade) |
| k8s-monitoring Helm | 2.1.4 | 3.8.1 | Major version upgrade |
| Phoenix | 13.8.0 | 13.8.0 | Already current |
| kube-state-metrics | v2.15.0 | v2.15.0 | 3 minor versions behind (not upgraded yet) |

## What's Working

| Component | Status | Evidence |
|-----------|--------|----------|
| LiteLLM → Bedrock inference | OK | `POST /v1/chat/completions 200 OK` |
| LiteLLM → Phoenix (arize_phoenix callback) | OK | Traces visible in Phoenix UI |
| LiteLLM → Alloy traces (otel callback, port 4319) | OK | Traces confirmed in Grafana Cloud Tempo |
| LiteLLM → Alloy metrics (otel callback, port 4319) | OK | deltatocumulative processor converts DELTA→CUMULATIVE |
| Alloy receiver pods | OK | 3/3 Running, clean startup logs |
| Alloy → Grafana Cloud (pipeline config) | OK | `otlp-gateway-<region>.grafana.net/otlp` |

## Debugging Tools & Tokens Used

| Tool | Purpose | Access |
|------|---------|--------|
| `kubectl exec` | Python introspection inside LiteLLM pod | ESC `your-org/tcluster/dev` |
| `kubectl logs` | Log inspection for LiteLLM and Alloy | ESC `your-org/tcluster/dev` |
| `DEBUG_OTEL=true` env var | Enabled OTEL debug logging in LiteLLM | Added/removed from deployment.yaml |
| Grafana Cloud API | Query Tempo for traces, Mimir for metrics | Service account token (`glsa_...`) |
| Phoenix GraphQL | Verify traces received | Direct HTTP from pod |
| `helm history` | Track Helm release revisions during upgrade | ESC `your-org/tcluster/dev` |
| `pulumi up/refresh` | Deploy k8s-monitoring chart upgrade | ESC `your-org/tcluster/default` |

## Changes Made to Cluster (via git)

All changes are committed and deployed via ArgoCD + Pulumi:

| Step | File | Change |
|------|------|--------|
| 1 | `deployment.yaml` | Added OTEL/Phoenix env vars directly on pod |
| 2 | `configmap.yaml` | Fixed OTEL endpoint service name |
| 3 | `deployment.yaml` | Added DEBUG_OTEL=true (temporary) |
| 4 | `configmap.yaml` | Fix: `callbacks: ["otel", "arize_phoenix"]` |
| 5 | `deployment.yaml` | Removed DEBUG_OTEL, marked traces resolved |
| 6 | `deployment.yaml` | Enabled OTEL metrics (`LITELLM_OTEL_INTEGRATION_ENABLE_METRICS`) |
| 7 | `deployment.yaml`, `configmap.yaml` | Pinned LiteLLM to main-stable, OTEL endpoint to port 4319 |
| 7 | `tcluster_cluster_monitoring.py` | k8s-monitoring 3.8.1, deltatocumulative processor, port 4319 |
| 7 | `Pulumi.dev.yaml` | Chart version `^2` → `"3.8.1"` |

No ad-hoc `kubectl apply` or manual cluster changes remain. All state is in git.

## Follow-up Items

Items 3-7 were open at archive.

1. ~~**Remove `DEBUG_OTEL=true`**~~ — Done.
2. ~~**Pin LiteLLM version**~~ — Done: `main-stable`.
3. **Audit remaining service image tags** — kube-state-metrics is 3 minor versions behind. Survey all services for floating tags.
4. **Add ConfigMap hash annotation** — LiteLLM deployment should auto-restart when ConfigMap changes (currently requires manual `rollout restart`).
5. **Report upstream bugs:**
   - ~~isinstance callback reuse~~ — Fixed upstream in v1.81.14-stable.
   - DELTA temporality hardcoding in `_get_metric_reader()` — No upstream fix or issue. Should file one.
6. **Monitor deltatocumulative stability** — Component is experimental in Alloy. Track graduation to public-preview/GA to potentially remove `stabilityLevel: "experimental"`.
7. **Clean up `destinationsMap` code** — The `_build_destinations_map()` method in the Pulumi component is now unused. Can be removed.

## Architecture Reference

```
LiteLLM Pod
├── otel callback      → OTLPSpanExporter (http) ─┐
└── arize_phoenix      → OTLPSpanExporter (http) → Phoenix (6006)
                                                   │
Alloy Receiver (port 4319 - delta converter)       │
  otelcol.receiver.otlp "delta_converter"  ←───────┘
  ├── metrics → otelcol.processor.deltatocumulative → Grafana Cloud
  └── traces/logs → directly to Grafana Cloud

Alloy Receiver (port 4318 - standard pipeline)
  otelcol.receiver.otlp "receiver"
  → resourcedetection → k8sattributes → transform → batch
  → otelcol.exporter.otlphttp "grafana_cloud_otlp_endpoint"
    → otlp-gateway-<region>.grafana.net/otlp (basic auth)
```

## Lessons Learned

1. **Callback ordering matters in LiteLLM** — When using multiple OTEL-based callbacks (`otel`, `arize_phoenix`, `arize`, `langfuse`, etc.), the `isinstance` reuse check means the first one initialized wins. Put the one you want with a custom endpoint first.
2. **`DEBUG_OTEL=true` is essential** — Without it, the OTEL callback logs nothing about its configuration at runtime. The only way to see which endpoint it's actually using is to enable debug logging.
3. **Don't trust `success_callback` + `callbacks` separation** — These process in YAML key alphabetical order, not declaration order. Using a single `callbacks` list is more predictable.
4. **LiteLLM's `environment_variables` config doesn't work** — Must set env vars directly in the Kubernetes deployment spec.
5. **LiteLLM hardcodes DELTA temporality for metrics** — Grafana Cloud requires CUMULATIVE. The `deltatocumulative` processor in Alloy is the workaround. The standard `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE` env var cannot override the hardcoded kwarg.
6. **Don't provide both `destinations` and `destinationsMap`** in the k8s-monitoring Helm chart — they create duplicate destination components.
7. **Check component stability levels** before using experimental Alloy components — `deltatocumulative` requires `stabilityLevel: "experimental"` on the Alloy instance.
8. **Pin service images** — Floating tags like `main-latest` make debugging harder and introduce unpredictable version drift. Always pin to a specific stable release.
9. **Add `skipAwait` to Services backed by DaemonSets** — Pulumi's readiness check can time out during DaemonSet rolling updates, blocking the entire deployment even though the Helm release succeeded.
