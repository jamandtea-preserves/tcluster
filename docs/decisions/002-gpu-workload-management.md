# 002 - GPU Workload Management and Scale-to-Zero

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Complete (later superseded)
- **Created:** 2026-01-26
- **Last modified:** 2026-01-26
- **Completed:** 2026-01-26

> **Status (snapshot 2026-06):** Implemented on the running cluster: KEDA install, the SGLang template, the justfile commands and the gpu-watchdog CronJob. The watchdog and the `inference-*` recipes are described here but not included in this repository. Superseded by [004](004-inference-service-lifecycle.md) (KServe) and [005](005-argo-workflows-gpu-lifecycle.md); the `node.jamandtea.net/node-type` label was later removed by [014](014-workload-placement-labels-taints.md). The gpu-watchdog was suspended at archive.

## Summary

Design for managing GPU inference workloads (SGLang, vLLM) on spot instances with developer-friendly tooling and automatic scale-to-zero to control costs. The solution uses ArgoCD for declarative configuration, KEDA for idle-based scaling, and simple CLI commands for developer UX.

## Motivation

### Problem Statement

We need to run GPU inference workloads (starting with SGLang + Qwen3-8B) for development and testing. Key constraints:

- GPU spot instances are expensive (~$1-2/hr for L40S)
- Don't want 24/7 GPU running during dev/test phase
- Cold start is slow: ~3 min node provisioning + 10-20 min model loading
- Developers will swap models frequently (multiple times/day)
- Different models, different inference engines (SGLang, vLLM)
- Spot instances are preemptible (acceptable for dev/test)

### Requirements

1.  Deploy GPU workloads via gitops (ArgoCD)
2.  Automatic scale-to-zero when idle (save money)
3.  Long idle timeout (60-90 min) to avoid repeated cold starts
4.  Simple developer UX: "spin up model X with engine Y"
5.  Support multiple concurrent GPU workloads
6.  Optional max duration limit (future enhancement)

### Non-Goals (This Iteration)

- Multi-GPU instances (e.g., 4x GPU for large models)
- Automatic scale-from-zero on traffic (manual spin-up is acceptable)
- Complex model gateway topologies
- Production SLAs

## Design

### Current Infrastructure

The cluster already has:

- EKS Managed Node Groups with SPOT capacity for GPUs
- `gpu-spot` node group: g6e.2xlarge/g6e.4xlarge (L40S), scales 0-4
- NVIDIA GPU Operator for device plugin, metrics, etc.
- NVIDIA KAI Scheduler for intelligent GPU placement
- Cluster Autoscaler for node scaling

### Architecture Overview

    gitops/services/inference/
    ├── sglang-qwen25-7b/          # Each model/engine combo
    │   ├── deployment.yaml       # GPU workload (replicas: 0 default)
    │   ├── service.yaml
    │   ├── httproute.yaml
    │   ├── scaled-object.yaml    # KEDA config
    │   └── kustomization.yaml
    ├── vllm-llama3-8b/
    └── ...

    Developer runs: just inference-up sglang-qwen25-7b
        ↓
    ArgoCD patches replicas: 0 → 1
        ↓
    Pod pending (no GPU nodes)
        ↓
    Cluster Autoscaler scales up gpu-spot ASG
        ↓
    g6e.2xlarge SPOT instance launches (~3 min)
        ↓
    Model loads into GPU memory (~10-20 min)
        ↓
    Pod ready, KEDA starts monitoring traffic
        ↓
    [Developer uses the endpoint]
        ↓
    No traffic for 60-90 min
        ↓
    KEDA scales replicas: 1 → 0
        ↓
    Node empty, Cluster Autoscaler scales down ASG

### Option A: ArgoCD + KEDA + CLI (Recommended)

Git defines WHAT can run. CLI controls WHETHER it's running.

#### How It Works

1.  **Git:** All model/engine configurations live in `gitops/services/inference/`
2.  **ArgoCD:** Deploys all configurations with `replicas: 0` by default
3.  **KEDA:** ScaledObject per deployment with long idle timeout (60-90 min)
4.  **Justfile:** Simple commands for developer UX
5.  **Labels:** `tcluster.jamandtea.net/gpu-workload: "true"` for batch ops

#### Deployment Template

``` yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: sglang-qwen25-7b
  labels:
    tcluster.jamandtea.net/gpu-workload: "true"
    tcluster.jamandtea.net/inference-engine: sglang
    tcluster.jamandtea.net/model: qwen25-7b
spec:
  replicas: 0  # Default off, controlled via CLI/KEDA
  selector:
    matchLabels:
      app: sglang-qwen25-7b
  template:
    spec:
      schedulerName: kai-scheduler  # Use NVIDIA KAI
      containers:
      - name: sglang
        image: lmsysorg/sglang:latest
        args:
        - python3
        - -m
        - sglang.launch_server
        - --model-path
        - Qwen/Qwen2.5-7B-Instruct
        - --port
        - "30000"
        resources:
          limits:
            nvidia.com/gpu: 1
          requests:
            nvidia.com/gpu: 1
            memory: 32Gi
            cpu: "4"
      nodeSelector:
        node.jamandtea.net/node-type: gpu-spot
      tolerations:
      - key: nvidia.com/gpu
        operator: Exists
        effect: NoSchedule
```

#### KEDA ScaledObject

``` yaml
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata:
  name: sglang-qwen25-7b-scaler
spec:
  scaleTargetRef:
    name: sglang-qwen25-7b
  minReplicaCount: 0
  maxReplicaCount: 1
  cooldownPeriod: 5400  # 90 minutes before scale-down
  triggers:
  - type: prometheus
    metadata:
      serverAddress: http://prometheus.grafana.svc:9090
      metricName: sglang_active_requests
      # Use running + queued requests - any activity keeps it alive
      query: |
        sum(sglang:num_running_reqs{pod=~"sglang-qwen25-7b.*"}) +
        sum(sglang:num_queue_reqs{pod=~"sglang-qwen25-7b.*"})
      threshold: "1"
```

#### Developer CLI (justfile)

``` makefile
# Spin up an inference workload
inference-up *WORKLOADS:
    #!/usr/bin/env bash
    for workload in {{WORKLOADS}}; do
        echo "Starting $workload..."
        argocd app set $workload -p replicas=1 --grpc-web
        kubectl wait --for=condition=ready pod -l app=$workload -n inference --timeout=25m
        echo "$workload ready at: https://$workload.dev.example.com"
    done

# Spin down an inference workload
inference-down *WORKLOADS:
    #!/usr/bin/env bash
    for workload in {{WORKLOADS}}; do
        echo "Stopping $workload..."
        argocd app set $workload -p replicas=0 --grpc-web
    done

# Show status of all GPU workloads
inference-status:
    kubectl get pods -l tcluster.jamandtea.net/gpu-workload=true -A -o wide

# Emergency: stop all GPU workloads
inference-down-all:
    kubectl scale deployment -l tcluster.jamandtea.net/gpu-workload=true --replicas=0 -A
```

#### Pros

- Simple, uses existing tools (ArgoCD, KEDA)
- Git remains source of truth for configurations
- No custom controllers
- Easy to understand and debug
- Matches team size (1-2 engineers)

#### Cons

- Manual spin-up (no auto scale-from-zero on traffic)
- No built-in max duration limit
- Cold start remains slow (~15-25 min)

### Option B: Argo Workflows

Use Argo Workflows for job-like semantics with explicit duration.

``` bash
just inference-run sglang-qwen25-7b --duration=4h
```

#### How It Works

Submits an Argo Workflow with `activeDeadlineSeconds`. Pod auto-terminates after timeout.

#### Pros

- Explicit duration control
- Natural "job" semantics
- Auto-cleanup on timeout

#### Cons

- Separate system from ArgoCD
- Workflow pods not ideal for long-running services
- Loses declarative "this is my inference stack" view
- More operational complexity

### Option C: Custom InferenceLease CRD

``` yaml
apiVersion: tcluster.jamandtea.net/v1alpha1
kind: InferenceLease
metadata:
  name: alice-testing-qwen3
spec:
  model: qwen25-7b
  provider: sglang
  maxDurationHours: 4
  idleTimeoutMinutes: 60
  requestedBy: alice
```

#### Pros

- Clean API for "I want X for Y hours"
- Tracks who requested what
- Could integrate with notifications

#### Cons

- Custom controller to build and maintain
- More moving parts
- Over-engineering for current needs

### Option D: Knative Serving

Use Knative's built-in scale-to-zero with GPU support.

#### Pros

- Battle-tested scale-to-zero
- Configurable idle timeout
- Auto scale-from-zero on traffic

#### Cons

- Heavy dependency (Knative stack)
- GPU support is experimental
- Overkill for dev/test environment

## Decision

**Chose Option A: ArgoCD + KEDA + CLI**

Rationale:

1.  Simplest solution that meets requirements
2.  Uses tools already in the stack (ArgoCD, will add KEDA)
3.  No custom controllers to maintain
4.  Git remains source of truth
5.  CLI provides good developer UX without complexity
6.  Can evolve to Options B/C later if needed

## Tasks

### DONE [TC-002-01] Install KEDA in cluster

*Closed: 2026-01-26*

Add KEDA to tcluster-cluster-platform via Helm. Include Prometheus scaler.

[2026-01-26] Implemented `tcluster-cluster-keda` Pulumi component with Helm chart deployment. Integrated into `tcluster-cluster-platform/__main__.py`.

### DONE [TC-002-02] Create SGLang deployment template

*Closed: 2026-01-26*

Create `gitops/services/inference/sglang-qwen25-7b/` with:

- Deployment (replicas: 0 default)
- Service
- HTTPRoute
- ScaledObject (KEDA)
- Kustomization

This is the reference implementation for TC-005.

[2026-01-26] Created full gitops template with namespace, deployment, service, httproute, external-secret, scaled-object, and kustomization. Includes dev overlay.

### DONE [TC-002-03] Add inference commands to justfile

*Closed: 2026-01-26*

Implement `inference-up`, `inference-down`, `inference-status`, `inference-down-all`.

[2026-01-26] Added all four commands to justfile with ESC environment integration.

### DONE [TC-002-04] Configure node selectors and tolerations

*Closed: 2026-01-26*

Ensure GPU workloads:

- Target `gpu-spot` nodes via nodeSelector
- Tolerate GPU taints
- Use KAI Scheduler (`schedulerName: kai-scheduler`)

[2026-01-26] Included in TC-002-02 deployment template with correct nodeSelector, tolerations for nvidia.com/gpu and node.jamandtea.net/gpu-spot, and kai-scheduler.

### DONE [TC-002-05] Add max duration enforcement (10h limit)

*Closed: 2026-01-26*

CronJob that checks GPU workloads and scales to 0 if running > 10 hours. Query deployments with `tcluster.jamandtea.net/gpu-workload=true` label, check creation timestamp or a `started-at` annotation.

[2026-01-26] Created `gitops/services/inference/gpu-watchdog/` with CronJob, ServiceAccount, ClusterRole, and ClusterRoleBinding. Runs hourly, checks pod creation time as fallback when started-at annotation is missing.

### DONE [TC-002-06] Document developer workflow

*Closed: 2026-01-26*

Add guide to `docs/guides/` explaining:

- How to spin up/down inference workloads
- How to add new model configurations
- Monitoring and troubleshooting

[2026-01-26] Updated `docs/guides/04-gpu-workloads.md` with Developer Workflow section covering justfile commands, available models, scale-to-zero behavior, and cost considerations.

## Questions

### DECIDED Use KEDA vs HPA for scaling

KEDA provides better scale-to-zero support and Prometheus integration. HPA requires alpha feature gate for minReplicas: 0.

### DECIDED Single GPU per workload for now

Start simple with 1 GPU per inference server. Multi-GPU support (for large models like Qwen3-235B) is a future enhancement requiring:

- Different node groups or instance types
- Node labels for GPU count
- Workload affinity rules

### DECIDED SGLang Prometheus metrics

SGLang exposes metrics via `--enable-metrics` flag. Key metrics for KEDA:

- `sglang:num_running_reqs` (gauge) - active requests (primary trigger)
- `sglang:num_queue_reqs` (gauge) - queued requests
- `sglang:generation_tokens_total` (counter) - throughput tracking

Reference: <https://docs.sglang.io/references/production_metrics.html>

### DECIDED No image pre-pulling

Pre-pulling doesn't make sense - we don't know what models we'll run until we run them. Pre-pulling all possible models/images is impractical.

If faster model loading becomes important, the solution is cluster storage (EFS or S3) for model weight caching, not image pre-pulling.

### DECIDED Max duration limit: 10 hours

Enforce 10-hour max duration to prevent forgotten workloads. Implementation options:

1.  CronJob checking deployment age (simplest)
2.  Annotation-based with controller (more flexible)
3.  KEDA doesn't support this natively

Start with CronJob approach - check deployments with `tcluster.jamandtea.net/gpu-workload=true` label, scale to 0 if running > 10h.
