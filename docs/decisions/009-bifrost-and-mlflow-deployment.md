# 009 - Bifrost and MLflow Deployment

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

> Historical record. LiteLLM is excluded from this release; Bifrost is the gateway.
> References to LiteLLM below describe the old system, not a supported deployment path.

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Implemented (migration steps 4-5 not completed)
- **Created:** 2026-03-19
- **Last modified:** 2026-03-19

> **Status (snapshot 2026-06):** Implemented: Bifrost and MLflow as gitops services on the shared Aurora instance, the MLflow S3 artifacts bucket, and the IRSA roles. Not completed: steps 4-5 of the Bifrost/LiteLLM migration; both gateways ran side by side at archive. On the running cluster Bifrost had a public HTTPS route through Envoy Gateway as well as its tailnet hostname, and both services connected to Aurora as the shared admin user. The published manifests drop the public route; the sections below say what was decided and, where we would now do it differently, what to do instead.

## Summary

Deploy two new services to tcluster:

1.  **Bifrost** ([maximhq/bifrost](https://github.com/maximhq/bifrost)) — A high-performance Go-based AI gateway that provides an OpenAI-compatible API across 15+ LLM providers. Runs side-by-side with LiteLLM initially; may eventually replace it.

2.  **MLflow** ([mlflow/mlflow](https://github.com/mlflow/mlflow)) — ML experiment tracking server for logging experiments, parameters, metrics, and artifacts. Complements Phoenix (LLM trace observability) with broader ML lifecycle tracking.

Both services follow existing tcluster gitops patterns: Kustomize manifests, ArgoCD auto-discovery, ExternalSecrets for credentials, shared Aurora PostgreSQL, and the established networking patterns (Envoy Gateway for public, Tailscale for private).

## Motivation

### Bifrost — Why Another LLM Gateway?

LiteLLM serves us well but has friction points:

- **Python overhead**: LiteLLM adds measurable latency and memory for what is fundamentally a proxy/routing task. Bifrost is Go with \<100μs added latency.
- **Configuration rigidity**: Our LiteLLM model list is a static ConfigMap (`gitops/services/litellm/base/configmap.yaml`, 400+ lines). Adding a new KServe model requires a git commit + ArgoCD sync. Bifrost supports both file-based and database-backed config.
- **Provider failover**: Bifrost has built-in weighted load balancing and automatic failover across providers — useful when we want the same model name to route to Bedrock primary / self-hosted fallback.
- **Semantic caching**: Optional vector-store-backed caching to avoid redundant API calls (future consideration).

We run Bifrost side-by-side with LiteLLM as a separate service so teams can migrate incrementally.

### MLflow — What Phoenix Doesn't Cover

Phoenix (see [011](011-genai-telemetry-standardization.md)) handles LLM prompt/response observability — trace browsing, prompt replay, evaluation. But it's specifically an **LLM observability** tool.

MLflow covers the broader ML lifecycle:

- **Experiment tracking**: Log hyperparameters, metrics, and artifacts for model training runs, fine-tuning experiments, and evaluation benchmarks
- **Model registry**: Version models with stage transitions (staging → production)
- **Artifact storage**: Store model checkpoints, datasets, evaluation results in S3
- **Comparison**: Side-by-side comparison of runs across different models/configs
- **Tracing**: MLflow 3.x has LLM tracing that integrates with experiment tracking

Use cases in tcluster:

- Track inference engine benchmarks (SGLang vs vLLM, different quant levels)
- Log internal workflow eval results
- Store and version fine-tuned model artifacts
- Compare model performance across different hardware configurations

Phoenix and MLflow are complementary: Phoenix for real-time LLM call debugging, MLflow for structured experiment tracking and model lifecycle.

## Design

### Bifrost Deployment

#### Image and Versioning

- **Image**: `maximhq/bifrost` from Docker Hub
- **Pinned version**: `1.3.45` (current latest stable app version)
- **Helm chart available** (v2.0.13) but we deploy via gitops manifests for consistency with LiteLLM, Phoenix, and other services

#### Configuration Mode

Bifrost supports two modes:

**Option A: File-based config (`config.json` via ConfigMap)**

Pros:

- GitOps-friendly, immutable, auditable
- Same pattern as current LiteLLM ConfigMap
- No config state drift

Cons:

- Adding a new KServe model requires git commit + sync (same friction as LiteLLM today)
- No web UI for config management

**Option B: Database-backed config (PostgreSQL)**

Pros:

- Web UI for managing providers, keys, and models
- Could enable dynamic model registration (e.g., when KServe spins up a model)
- Easier iteration during development

Cons:

- Config lives in database, not git — harder to audit
- Needs PostgreSQL database
- Config drift between what's in git and what's running

**Option C: Hybrid — Database-backed with GitOps seed**

Start with database mode for flexibility, but maintain a seed `config.json` in git that's loaded on first deploy. The database becomes the runtime source of truth while git captures the baseline. Changes via UI are accepted during dev; important changes get codified back to git.

This mirrors the LiteLLM pattern: the ConfigMap defines the model list, but LiteLLM's DATABASE_URL stores UI auth and team config in PostgreSQL.

#### Note on LiteLLM Config Pattern

Current LiteLLM uses a **hybrid** approach:

- Model list: ConfigMap (file-based, `--config /app/config.yaml`)
- UI/auth state: PostgreSQL via `DATABASE_URL`
- KServe endpoints: Hardcoded in ConfigMap with stable service DNS names (e.g., `http://sglang-gemma2-9b-predictor.kserve.svc:80/v1`)

KServe endpoints are "stable enough" because KServe predictor services have deterministic DNS names. The model returns 503 when scaled to zero. So the ConfigMap doesn't need to change when models scale — only when adding/removing models entirely.

For Bifrost, the same pattern works: configure KServe endpoints as providers with the predictable DNS names. The question is whether we want to add/remove models without a git commit.

#### Bedrock Provider Support (Confirmed)

Bifrost has full native Bedrock support (`core/providers/bedrock/`, 19 Go files):

- **API**: Uses Bedrock Converse API (`/model/{modelId}/converse`), not legacy InvokeModel
- **Auth**: AWS SDK v2 credential chain — supports IRSA, instance profiles, explicit keys
  - `config.LoadDefaultConfig()` with region, falls back through standard chain
  - Also supports STS AssumeRole with `role_arn`, `external_id`, `session_name`
- **Cross-region**: Handles region prefixes (`us.`, `eu.`, `ap.`, `global.`, etc.) via `findMatchingAllowedModel()` normalization
- **SigV4 signing**: Custom implementation with signing key caching
- **Config**: For IRSA, omit `access_key` and `secret_key` — Bifrost falls back to `config.LoadDefaultConfig()` which picks up the IRSA web identity token

#### Health Checks

- `GET /health` — Returns `{"status": "ok", "components": {...}}`
  - Pings config store and log store
  - Returns 503 if any component unavailable
  - Option: `disable_db_pings_in_health: true` for lighter checks

#### Networking

- **Decided: public HTTPS plus Tailscale.** An HTTPRoute on the shared Envoy Gateway gave client applications a public endpoint (`bifrost.dev.example.com`), and a Tailscale service (`bifrost-dev-tcluster`) gave private access and the dashboard UI.
- **What to do instead** (added for publication): the Bifrost UI manages provider keys and stores full request logs, so keep it on the tailnet, and put gateway auth (see [006](006-envoy-gateway-external-api-gateway.md)) in front of any public Bifrost route. The published manifests are tailnet-only.

#### Database

- New `bifrost` database in existing Aurora PostgreSQL (same shared instance as LiteLLM and Phoenix)
- db-init Job (sync-wave 0) creates the database using the Phoenix pattern
- Database URL via ExternalSecret from Pulumi ESC (`secrets.bifrost.database-url`)

#### Secrets

Via ExternalSecrets from Pulumi ESC:

| Secret       | ESC Key                        | Purpose               |
|--------------|--------------------------------|-----------------------|
| Database URL | `secrets.bifrost.database-url` | PostgreSQL connection |

AWS Bedrock access via IRSA (`bifrost-bedrock` role in `tcluster-cluster-platform`, same `BEDROCK_INVOKE_POLICY` as LiteLLM). ServiceAccount annotated with role ARN.

Provider API keys (OpenAI, Anthropic direct, etc.) can be configured via Bifrost's UI/config with `env.VAR_NAME` references, similar to LiteLLM.

#### Resource Allocation

| Resource | Request | Limit |
|----------|---------|-------|
| CPU      | 100m    | 500m  |
| Memory   | 128Mi   | 512Mi |

Bifrost is a Go binary — significantly lighter than LiteLLM's Python process.

#### Node Placement

`kubernetes.io/arch: amd64` — same as LiteLLM, on `cpu-general` nodes near the GPU management plane.

#### OTEL Integration

Bifrost has enterprise-grade native OTEL + Prometheus support (confirmed via source):

**OTEL Tracing** (`plugins/otel/`):

- OTLP HTTP and gRPC protocols
- Configure via `config.json` plugins section:
  - `collector_url`: `http://alloy-otlp-receiver.grafana.svc:4318`
  - `service_name`: `bifrost`
  - `protocol`: `http`
  - `metrics_enabled`: `true`
- Multiple trace semantics: GenAI Extension, Vercel, OpenInference
- Async emission (doesn't block request handling)

**Prometheus Metrics** (`plugins/telemetry/`):

- `GET /metrics` endpoint with rich metrics:
  - `bifrost_http_requests_total`, `bifrost_http_request_duration_seconds`
  - `bifrost_upstream_requests_total`, `bifrost_upstream_latency_seconds`
  - `bifrost_input_tokens_total`, `bifrost_output_tokens_total`
  - `bifrost_stream_first_token_latency_seconds` (TTFT)
  - `bifrost_cost_total` (with pricing data)
- Labels: provider, model, method, virtual_key, routing_rule, team, customer

**Structured JSON Logging**:

- Default: `-log-style json`, configurable to `pretty`
- `-log-level debug|info|warn|error`

Strategy: Enable both OTEL plugin (traces → Alloy → Grafana Cloud) and Prometheus plugin (`/metrics` scraping via ServiceMonitor). This gives us full observability from day one — better than LiteLLM's OTEL integration.

#### Manifest Structure

``` example
gitops/services/bifrost/
├── base/
│   ├── kustomization.yaml
│   ├── deployment.yaml
│   ├── service.yaml
│   ├── tailscale-service.yaml  # bifrost-dev-tcluster
│   ├── configmap.yaml          # config.json (seed or full config)
│   ├── external-secret.yaml    # DB URL, API keys
│   └── db-init-job.yaml        # Create bifrost database
└── overlays/
    └── dev/
        └── kustomization.yaml
```

### MLflow Deployment

#### Image and Versioning

- **Image**: `ghcr.io/mlflow/mlflow:v3.10.1-full`
- The `-full` variant installs `mlflow[extras,azure,db,gateway,genai]` which includes `psycopg2-binary` for PostgreSQL, `boto3` for S3 artifacts, and `prometheus-flask-exporter` (standard image lacks these — see [mlflow/mlflow#9513](https://github.com/mlflow/mlflow/issues/9513))
- Multi-arch confirmed: `linux/amd64` and `linux/arm64` (Docker Buildx in CI)

#### Architecture

``` example
┌──────────────────────────────────┐
│         MLflow Server            │
│  (ghcr.io/mlflow/mlflow:v3.10.1-full) │
│                                  │
│  --backend-store-uri=postgresql  │
│  --artifacts-destination=s3://   │
│  --serve-artifacts               │
│                                  │
│  Port 5000 (HTTP)                │
└────────┬──────────┬──────────────┘
         │          │
    ┌────▼───┐  ┌───▼────────────┐
    │ Aurora │  │ S3 Bucket      │
    │ PgSQL  │  │ mlflow-        │
    │(shared)│  │ artifacts      │
    └────────┘  └────────────────┘
```

#### Database

- New `mlflow` database in existing Aurora PostgreSQL
- db-init Job (same pattern as Phoenix/Bifrost)
- Database URL via ExternalSecret (`secrets.mlflow.database-url`)
- MLflow auto-runs schema migrations on startup (`--upgrade-mlflow-db`)

#### Artifact Storage (S3)

MLflow needs an S3 bucket for artifact storage (model files, datasets, plots).

**S3 bucket via Pulumi** in `tcluster-cloud-persistence`:

- Bucket name: `example-tcluster-mlflow-artifacts` (or similar)
- Lifecycle: Standard → IA after 30 days → Glacier after 90 days
- Encryption: SSE-S3 (default)
- IRSA: ServiceAccount with `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject`, `s3:ListBucket`, `s3:HeadBucket`, `s3:HeadObject` on the artifacts bucket
- MLflow uses boto3's standard credential chain — fully IRSA-compatible

There is no gitops pattern for provisioning AWS resources (no Crossplane/ACK installed). Pulumi is the right tool here — the bucket is infrastructure, not an application concern. It's analogous to how RDS is managed via Pulumi even though the databases it serves are gitops-deployed.

#### Networking

- **Tailscale only**: No public HTTPRoute. MLflow UI contains experiment data and model artifacts — internal access only.
- Tailscale service: `mlflow-dev-tcluster`

#### Secrets

| Secret          | ESC Key                       | Purpose                  |
|-----------------|-------------------------------|--------------------------|
| Database URL    | `secrets.mlflow.database-url` | PostgreSQL backend store |
| AWS credentials | IRSA (preferred) or ESC       | S3 artifact access       |

#### Resource Allocation

| Resource | Request | Limit |
|----------|---------|-------|
| CPU      | 200m    | 1     |
| Memory   | 512Mi   | 2Gi   |

MLflow is Python — moderate resource needs, similar to Phoenix.

#### Node Placement

`kubernetes.io/arch: arm64` — MLflow is multi-arch and doesn't need x86. Run on `arm-platform` nodes for cost savings, same as Phoenix.

#### OTEL Integration

MLflow has bidirectional OTEL support (confirmed via source):

**Server-side trace emission**:

- Respects `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` for configuring the OTEL backend
- Traces emitted for ML operations (logging runs, metrics, parameters)
- Set `OTEL_SERVICE_NAME=mlflow`

**Prometheus metrics**:

- `GET /metrics` endpoint available via `--expose-prometheus <dir>` flag or `MLFLOW_EXPOSE_PROMETHEUS=<dir>` env var
- Uses `prometheus_flask_exporter` (multiprocess-safe with gunicorn)
- Excludes `/health` and `/version` from metrics

**Client-side OTEL forwarding** (`mlflow.otel` module):

- `mlflow.otel.autolog()` captures any OTEL span from instrumented libraries and forwards to MLflow backend — useful for correlating traces across services

Configure in deployment:

- `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`: `http://alloy-otlp-receiver.grafana.svc:4318/v1/traces`
- `OTEL_SERVICE_NAME`: `mlflow`
- `MLFLOW_EXPOSE_PROMETHEUS`: `/tmp/prometheus` (for metrics scraping)

#### Manifest Structure

``` example
gitops/services/mlflow/
├── base/
│   ├── kustomization.yaml
│   ├── deployment.yaml
│   ├── service.yaml
│   ├── serviceaccount.yaml     # For IRSA (S3 access)
│   ├── tailscale-service.yaml  # mlflow-dev-tcluster (no HTTPRoute)
│   ├── external-secret.yaml    # DB URL
│   └── db-init-job.yaml        # Create mlflow database
└── overlays/
    └── dev/
        └── kustomization.yaml
```

### Pulumi ESC Changes

New secrets to add in Pulumi ESC:

| Key | Value | Environment |
|----|----|----|
| `secrets.bifrost.database-url` | `postgresql://bifrost:<pass>@<rds-host>:5432/bifrost` | the cluster's secrets environment |
| `secrets.mlflow.database-url` | `postgresql://mlflow:<pass>@<rds-host>:5432/mlflow` | the cluster's secrets environment |

Note: we decided to use the shared `postgres` admin user for both, as LiteLLM and Phoenix already did, because it was simpler for a two-engineer team. Dedicated users were left for later. What to do instead (added for publication): give each service its own database user, scoped to its own database, and keep the admin credentials in the db-init Job only.

### Pulumi Changes (S3 Bucket)

Add MLflow artifacts bucket to `tcluster-cloud-persistence`:

``` python
# In tcluster-cloud-persistence/__main__.py
import pulumi_aws as aws

mlflow_bucket = aws.s3.BucketV2(
    "mlflow-artifacts",
    bucket="example-tcluster-mlflow-artifacts",
    tags=base_tags,
)

# Lifecycle rules
aws.s3.BucketLifecycleConfigurationV2(
    "mlflow-artifacts-lifecycle",
    bucket=mlflow_bucket.id,
    rules=[{
        "id": "archive",
        "status": "Enabled",
        "transitions": [
            {"days": 30, "storage_class": "STANDARD_IA"},
            {"days": 90, "storage_class": "GLACIER"},
        ],
    }],
)

# IRSA policy for MLflow pods
pulumi.export("mlflow_artifacts_bucket", mlflow_bucket.bucket)
pulumi.export("mlflow_artifacts_arn", mlflow_bucket.arn)
```

Also need an IAM role + policy for IRSA so the MLflow ServiceAccount can access S3.

### Migration Strategy (Bifrost ↔ LiteLLM)

1.  Deploy Bifrost alongside LiteLLM (tailnet-only)
2.  Configure Bifrost with the same Bedrock models and KServe endpoints
3.  Test Bifrost with dev workloads (internal workflow evals, manual testing)
4.  Gradually point services from LiteLLM to Bifrost (not completed at archive)
5.  Once validated, deprecate LiteLLM (or keep as fallback) (not completed at archive)

Key compatibility: Both expose OpenAI-compatible `/v1/chat/completions` — client code doesn't need to change, only the base URL.

## Decision

- **Gitops manifests** (Kustomize + ArgoCD auto-discovery) for both services
- **Side-by-side** with LiteLLM initially, as a separate service
- **Shared Aurora PostgreSQL** for both new databases (`bifrost`, `mlflow`)
- **Bifrost config**: Hybrid — `config.json` in git for store backends/global settings, PostgreSQL-backed for providers/models (manageable via UI)
- **MLflow artifacts**: Dedicated S3 bucket (`example-tcluster-mlflow-artifacts`) via Pulumi in `tcluster-cloud-persistence`
- **IRSA roles**: Both in `tcluster-cluster-platform` via `TclusterClusterWorkloadIRSA` component (Bifrost: Bedrock access, MLflow: S3 access)
- **MLflow image**: `ghcr.io/mlflow/mlflow:v3.10.1-full` (includes psycopg2, boto3)
- **Networking**: Tailscale-only for MLflow; public HTTPS plus Tailscale for Bifrost
- **Database users**: the shared admin user, for simplicity (consistent with LiteLLM and Phoenix)

## Tasks

Task list frozen at archive.

### Infrastructure (Pulumi)

#### DONE [TC-009-01] Add MLflow S3 artifacts bucket to cloud-persistence

Add S3 bucket `example-tcluster-mlflow-artifacts` to `tcluster-cloud-persistence` Pulumi stack. Include lifecycle rules (Standard → IA → Glacier) and encryption. Export bucket name and ARN for IRSA configuration.

#### DONE [TC-009-02] Add MLflow and Bifrost IRSA roles to cluster-platform

Add two new workloads to the `TclusterClusterWorkloadIRSA` component in `tcluster-cluster-platform/__main__.py`:

- `mlflow-s3`: namespace `mlflow`, SA `mlflow`, policy `s3_readwrite_policy("example-tcluster-mlflow-artifacts")`
- `bifrost-bedrock`: namespace `bifrost`, SA `bifrost`, policy `BEDROCK_INVOKE_POLICY`

Export role ARNs so gitops ServiceAccounts can reference them via `eks.amazonaws.com/role-arn` annotation.

#### DONE [TC-009-03] Add Bifrost and MLflow secrets to Pulumi ESC

Add to the cluster's ESC secrets environment:

- `secrets.bifrost.database-url` (PostgreSQL connection string)
- `secrets.mlflow.database-url` (PostgreSQL connection string)

### Bifrost Gitops Manifests

#### DONE [TC-009-04] Create Bifrost gitops service manifests

Create `gitops/services/bifrost/` with:

- `base/deployment.yaml` — `maximhq/bifrost:1.3.45`, port 8080, amd64 node selector
- `base/service.yaml` — ClusterIP on port 8080
- `base/configmap.yaml` — Initial `config.json` with Bedrock providers + KServe endpoints
- `base/external-secret.yaml` — Database URL from ESC
- `base/db-init-job.yaml` — Create `bifrost` database (Phoenix pattern)
- `base/tailscale-service.yaml` — `bifrost-dev-tcluster`
- `overlays/dev/kustomization.yaml`

#### DONE [TC-009-05] Configure Bifrost provider list

Translate LiteLLM's model list (`gitops/services/litellm/base/configmap.yaml`) to Bifrost's config format. Key providers:

- AWS Bedrock (all Claude, Nova, Llama, Mistral, Qwen models)
- Self-hosted KServe endpoints (SGLang + vLLM models)
- Embeddings and image generation endpoints

Verify Bifrost supports Bedrock's credential model (IRSA / instance profile).

#### DONE [TC-009-06] Validate Bifrost with KServe endpoints

Test that Bifrost correctly routes to KServe InferenceService endpoints:

- Verify 503 handling when models are scaled to zero
- Test that the OpenAI-compatible API works end-to-end
- Compare latency with LiteLLM for the same requests

### MLflow Gitops Manifests

#### DONE [TC-009-07] Create MLflow gitops service manifests

Create `gitops/services/mlflow/` with:

- `base/deployment.yaml` — `ghcr.io/mlflow/mlflow:v3.10.1-full`, port 5000, arm64 node selector
- `base/service.yaml` — ClusterIP on port 5000
- `base/serviceaccount.yaml` — With IRSA annotation for S3 access
- `base/external-secret.yaml` — Database URL from ESC
- `base/db-init-job.yaml` — Create `mlflow` database (Phoenix pattern)
- `base/tailscale-service.yaml` — `mlflow-dev-tcluster` (Tailscale only, no HTTPRoute)
- `overlays/dev/kustomization.yaml`

#### DONE [TC-009-08] Configure MLflow OTEL integration

Set OTEL env vars in MLflow deployment:

- `OTEL_EXPORTER_OTLP_ENDPOINT` → `http://alloy-otlp-receiver.grafana.svc:4318`
- `OTEL_SERVICE_NAME` → `mlflow`

Verify traces appear in Grafana Cloud Tempo.

### Validation and Integration

#### DONE [TC-009-09] End-to-end validation of Bifrost

After deployment:

- Verify Bifrost UI accessible via Tailscale
- Test `/v1/chat/completions` with a Bedrock model
- Test with a self-hosted KServe model
- Verify database connectivity and config persistence
- Check Alloy picks up container logs

#### DONE [TC-009-10] End-to-end validation of MLflow

After deployment:

- Verify MLflow UI accessible via Tailscale
- Create a test experiment via REST API
- Log parameters, metrics, and an artifact
- Verify artifact stored in S3 bucket
- Verify database has experiment/run records
- Check OTEL traces in Grafana Cloud

#### DONE [TC-009-11] Document migration path from LiteLLM to Bifrost

Write a guide in `docs/guides/` covering:

- How to point clients from LiteLLM to Bifrost
- API compatibility differences (if any)
- Feature parity checklist
- Rollback procedure

## Questions

### DECIDED Bifrost config mode: file-based vs database-backed vs hybrid?

*Closed: 2026-03-19*

Hybrid: `config.json` in git defines global settings and store backends (PostgreSQL for config_store and logs_store). Provider/model config managed via UI/API and persisted in PostgreSQL. This gives us the flexibility to add/remove models without git commits while keeping infrastructure config version-controlled.

### DECIDED Does Bifrost support AWS Bedrock natively?

*Closed: 2026-03-19*

**YES — Full native support.** Confirmed via source code examination:

- Converse API (not legacy InvokeModel)
- AWS SDK v2 credential chain (IRSA-compatible)
- Cross-region inference with `us.`, `eu.`, `ap.`, `global.` prefix handling
- Native SigV4 signing with key caching
- Supports all model families we use (Claude, Nova, Llama, Mistral, Qwen, Cohere, Titan)

### DECIDED Does Bifrost emit OTEL telemetry?

*Closed: 2026-03-19*

**YES — Enterprise-grade.** Confirmed via source code:

- OTEL plugin (`plugins/otel/`): OTLP HTTP/gRPC, multiple trace semantics
- Prometheus plugin (`plugins/telemetry/`): `/metrics` with 12+ metric types
- Structured JSON logging by default
- See OTEL Integration section in design for full details.

### DECIDED MLflow IRSA — which Pulumi stack owns the IAM role?

*Closed: 2026-03-19*

`tcluster-cluster-platform` via the `TclusterClusterWorkloadIRSA` component. This is the established pattern — LiteLLM (Bedrock), the event store writer (S3 write) and Argo Workflows (S3 read-write) all use this component. The component already has `s3_readwrite_policy()` and `BEDROCK_INVOKE_POLICY` helpers.

Add two new workloads to the platform stack:

``` python
# MLflow S3 artifact access
{
    "name": "mlflow-s3",
    "namespace": "mlflow",
    "service_account": "mlflow",
    "policy_document": s3_readwrite_policy("example-tcluster-mlflow-artifacts"),
}
# Bifrost Bedrock access (same policy as LiteLLM)
{
    "name": "bifrost-bedrock",
    "namespace": "bifrost",
    "service_account": "bifrost",
    "policy_document": BEDROCK_INVOKE_POLICY,
}
```

### DECIDED MLflow artifact bucket naming convention

*Closed: 2026-03-19*

`example-tcluster-mlflow-artifacts` — follows the existing convention:

- `example-tcluster-events-{env}` (event store)
- `example-tcluster-artifacts-{env}` (Argo Workflows)

### DECIDED MLflow -full image includes psycopg2?

*Closed: 2026-03-19*

**YES.** `Dockerfile.full` installs `mlflow[extras,azure,db,gateway,genai]`. The `db` extra includes `psycopg2-binary`. The `extras` extra includes `boto3` and `prometheus-flask-exporter`. Multi-arch (amd64 + arm64) confirmed.
