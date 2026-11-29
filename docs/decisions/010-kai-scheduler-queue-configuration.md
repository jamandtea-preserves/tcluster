# 010 - KAI Scheduler Queue Configuration

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Superseded
- **Created:** 2026-03-19
- **Last modified:** 2026-04-12 (rewritten for publication 2026-06)

> **Snapshot 2026-06. Superseded** by [014 - Workload Placement, Labels, and Taints](014-workload-placement-labels-taints.md), "Priority Classes and KAI Queues". Implemented: KAI Scheduler with a parent `gpu` queue and three leaf queues, three PriorityClasses, all GPU workloads on `kai-scheduler`. Changed by 014: the names and priority values (see [Changelog](#changelog)). Designed, not built: per-application queues, the elastic-production queue, watchdog coverage for image-generation workloads. The queue and class scheme in this record was replaced within three weeks. It is kept because the changelog shows what we learned. Task list frozen at archive; open items were not carried out.

The custom `node.jamandtea.net/*` node labels in the examples below were deleted by 014. Current workloads target hardware through GPU Operator auto-labels (`nvidia.com/gpu.product`, `nvidia.com/gpu.memory`).

## Summary

Configure NVIDIA KAI Scheduler's queue hierarchy, priority classes and preemption policy for GPU workloads across production, development and training.

KAI Scheduler v0.12.1 was deployed, but no workload used it; everything ran on `default-scheduler`. This design set out the queue structure, the priority model and the path to move every GPU workload onto KAI.

## Motivation

The cluster had grown past "spin up, spin down". Several classes of GPU work were about to compete for one pool:

- **Production LLM serving:** always available, stable.
- **Production image-generation endpoints:** always available.
- **Development LLM endpoints:** bursty; manual scale-up, automatic scale-down.
- **Development image generation:** interactive developer sessions and test endpoints.
- **LoRA training jobs:** batch, hours long, lowest priority.

Without a policy they compete as equals. A developer testing a model could starve a production endpoint, and a forgotten training job could block inference scale-up. KAI's queues, quotas, priorities and preemption let production have guaranteed resources while development and training borrow what is left.

## Context

### State in March 2026

- KAI Scheduler v0.12.1 in the `kai-scheduler` namespace (7 pods).
- Bin-packing placement and cluster-autoscaling integration enabled; GPU sharing disabled.
- Default parent and child queues existed; no workload referenced them.
- One GPU type: L40S (g6e.2xlarge/4xlarge spot, 0-8 nodes).

### GPU workload inventory

Current:

| Workload | Type | GPUs | Scheduling |
|---|---|---|---|
| sglang-\* endpoints (6 models) | LLM inference | 1 each | Manual, via Argo Workflow |
| vllm-\* endpoints (5 models) | LLM inference | 1 each | Manual, via Argo Workflow |
| Image-generation dev pool | Interactive dev | 1 each | On demand, from the platform's dashboard |
| Image-generation front end | Endpoint | 1 | GitOps |

Anticipated (illustrative quotas, not commitments):

| Workload | Type | GPUs | Scheduling |
|---|---|---|---|
| SGLang model gateway | Multi-model LLM gateway | 1+ | GitOps |
| TensorRT / Dynamo | LLM inference | 1+ | GitOps |
| LoRA training jobs | Fine-tuning | 1 | Job submission |
| Production LLM serving | LLM inference | ~6 | Always on |
| Production image-generation endpoints | Image generation | ~5 | Always on |
| Elastic production overflow | LLM or image | Variable | Autoscaled spot |

### KAI capabilities used

- **Hierarchical queues:** parent and leaf queues with `quota`, `limit` and `overQuotaWeight`.
- **Priority classes:** value below 100 is preemptible; 100 or more is non-preemptible.
- **Fair-share reclaim:** over-quota workloads are evicted when an under-quota queue needs resources.
- **Gang scheduling:** PodGroups start multi-GPU workloads atomically.
- **Bin-packing:** consolidate onto the fewest nodes (already configured).
- **`preemptMinRuntime`:** protect a workload from eviction for a minimum time.
- **SchedulingShards:** partition the scheduler by node pool (a later option for mixed GPU types).

Queues are not tied to GPU types. The queue manages priority, fairness and preemption; the pod spec manages hardware targeting.

## Design

### Workload groups

| Group | Class | Type | GPUs | Lifecycle | Spot? |
|---|---|---|---|---|---|
| A | Production | LLM serving | ~6, one GPU each | Always on | No |
| B | Production | Image-generation endpoints | ~5, possibly sharing models | Always on | No |
| C | Development | LLM test endpoints (SGLang, vLLM) | 1-8, bursty | Manual up, watchdog down | Yes |
| D | Development | Image-generation test endpoints and sessions | 1-4 | Manual up, watchdog down | Yes |
| E | Development | LoRA training | 1 per job | Job submission, runs hours | Yes |
| (future) | Elastic production | Spot overflow for A and B | Variable | Autoscaled up and down | Yes |

### Queue hierarchy

Queues map to service-level tiers, not workload types or modalities. All production workloads share one queue because they have the same priority and preemption behavior. Splitting by modality (text vs image) or by application adds complexity without changing policy. The axis that matters is the service-level contract, not what the GPU computes.

```
gpu (parent)
├── production    <- groups A, B
├── development   <- groups C, D
└── training      <- group E
```

If one application later needs its own guarantee, `production` becomes a parent with per-application leaves (see [Per-application guarantees](#future-per-application-guarantees)).

### Queue resources

| Queue | quota | limit | overQuotaWeight | Priority | Preemptible? |
|---|---|---|---|---|---|
| gpu (parent) | -1 | -1 | | | |
| production | 11 GPU | -1 | | High | No |
| development | 0 GPU | 8 | 2 | Low | Yes |
| training | 0 GPU | 2 | 1 | Lowest | Yes |

- **Production gets a guaranteed quota.** All production workloads are peers inside it.
- **Development has no quota but can borrow.** It uses production's unused share through `overQuotaWeight`.
- **Limits cap bursts.** Development cannot exceed 8 GPUs even if the cluster has more.
- **`overQuotaWeight` splits the surplus.** Development (2) gets twice training's (1) share.
- **The parent's `limit: -1`** leaves room to add elastic-production or per-application queues without restructuring.

### Node targeting is independent of queues

KAI works on queues, priorities and resource requests. It knows nothing about node labels, instance types or capacity types. Node targeting is ordinary Kubernetes scheduling in the pod spec.

| Dimension | Controls | Mechanism (March 2026) |
|---|---|---|
| Service tier (queue) | Priority, preemption, quota | KAI queue + PriorityClass |
| GPU type | Which hardware | `nodeSelector` on `node.jamandtea.net/gpu-type` |
| Capacity type | Spot vs on-demand | `nodeAffinity` on `node.jamandtea.net/node-type` |

GPU nodes then carried `node.jamandtea.net/node-type: gpu-spot`, `node.jamandtea.net/gpu-type: l40s`, `node.jamandtea.net/performance-tier: tier-3` and `node.jamandtea.net/hardware-type: l40s`. On-demand GPU nodes, when added, would use `node-type: gpu-ondemand`.

### Soft preference model

Every workload uses `preferredDuringSchedulingIgnoredDuringExecution` for capacity type, not a hard requirement, so workloads can overflow across node groups:

- **Production** prefers on-demand (high weight). It lands there when it can and overflows to spot when it must.
- **Development** prefers spot (high weight). It can fill idle on-demand GPUs, and KAI preempts it when production needs them back.
- **Training** prefers spot. Lowest priority; it uses whatever is free.

KAI answers "who gets evicted"; node affinity answers "where do I prefer to land". Together: production lands on reliable nodes, development and training on cheap ones, idle on-demand GPUs get borrowed, and production reclaims them by preemption. No GPU sits idle because of a hard constraint.

| Node group | Instance types | Capacity | GPU | Preferred by |
|---|---|---|---|---|
| `gpu-spot` (current) | g6e.2xlarge, g6e.4xlarge | Spot | L40S | development, training |
| `gpu-ondemand` (future) | g6e.2xlarge, g6e.4xlarge | On-demand | L40S | production |
| `gpu-a100-spot` (future, example) | p4d.24xlarge | Spot | A100 | development, training |

All node groups feed the same queue hierarchy. One `production` queue can have pods on on-demand and spot L40S at the same time.

### Reclaim behavior

When production arrives and development holds the GPUs, KAI's reclaim action evicts over-quota development pods (preemptible), schedules production into the freed GPUs, and returns the development pods to pending. When development needs GPUs and training is running, development's higher `overQuotaWeight` wins the surplus and training is preempted.

### Priority classes

| Name | Value | Preemptible? | Queue | Used by |
|---|---|---|---|---|
| `prod-serving` | 125 | No | production | A, B |
| `dev-serving` | 75 | Yes | development | C, D |
| `batch-training` | 50 | Yes | training | E |

Preemption cascade: `prod-serving` > `dev-serving` > `batch-training`. KAI's built-in boundary is 100.

### Training protection

`preemptMinRuntime: 2h` on the `training` queue. A LoRA job under two hours old can be preempted, because restarting early is cheap. A job past two hours is protected, so we do not lose hours of work near the end. Typical LoRA job duration: 1-6 hours on under 500 images.

### What each GPU workload needs

1. `schedulerName: kai-scheduler`
2. Label `kai.scheduler/queue: <queue>`
3. `priorityClassName: <class>`
4. A soft `nodeAffinity` for capacity type

A production SGLang endpoint:

```yaml
metadata:
  labels:
    kai.scheduler/queue: production
spec:
  schedulerName: kai-scheduler
  priorityClassName: prod-serving
  affinity:
    nodeAffinity:
      preferredDuringSchedulingIgnoredDuringExecution:
        - weight: 90
          preference:
            matchExpressions:
              - key: node.jamandtea.net/node-type
                operator: In
                values: ["gpu-ondemand"]
  containers:
    - name: sglang
      resources:
        limits:
          nvidia.com/gpu: "1"
```

A development endpoint is the same with `kai.scheduler/queue: development`, `priorityClassName: dev-serving` and a preference for `gpu-spot`. A training job uses `training`, `batch-training` and `gpu-spot`.

Until on-demand GPU nodes existed, everything landed on `gpu-spot` regardless of preference. The affinity was forward-compatible: adding an on-demand group would activate it without manifest changes.

### Watchdog integration

The gpu-watchdog keeps idle scale-down for development workloads ([005](005-argo-workflows-gpu-lifecycle.md)). KAI decides which workload gets a GPU; the watchdog decides whether a workload is idle and shuts it down through git. Its scope: group C (already monitored), group D (needs idle metrics), group E (not applicable; jobs finish).

### Future: per-application guarantees

The flat model treats production workloads as peers. If one application needs a guaranteed minimum regardless of other production load, `production` becomes a parent:

```
gpu (parent)
├── production (parent, quota=11, limit=-1)
│   ├── app-a        (leaf, quota=3, limit=-1, overQuotaWeight=2)
│   ├── app-b        (leaf, quota=2, limit=-1, overQuotaWeight=1)
│   └── shared-prod  (leaf, quota=6, limit=-1, overQuotaWeight=1)
├── development (leaf, quota=0, limit=8, overQuotaWeight=2)
└── training    (leaf, quota=0, limit=2, overQuotaWeight=1)
```

- Each application's leaf quota is its minimum. It can burst into unused sibling capacity; `overQuotaWeight` divides the surplus.
- `shared-prod` holds production workloads that do not yet need their own queue.
- Children's quotas must sum to at most the parent's.
- Children share the `prod-serving` class, so they do not preempt each other; they compete only for surplus.
- Development and training are unchanged.

Do this when a second team or application needs guaranteed capacity, when production contention becomes visible to users, or when an SLA requires a minimum for one application. Migration: create the leaves, promote `production` to a parent, relabel production workloads, then tune quotas from observed usage.

### Future: elastic production

Add `elastic-prod` as a sibling leaf: `quota: 0`, `limit: <max-spot>`, a preemptible priority between production and development (~90), triggered by application signals (latency, concurrent users) through KEDA or a webhook. It is preemptible by production and preempts development. No structural change needed.

### Future: mixed GPU types

Queues stay GPU-agnostic. A workload that needs a specific GPU adds a hard `nodeSelector` next to its soft capacity preference. If different GPU types need different scheduling policies (bin-pack on one, spread on another), use KAI SchedulingShards. Not needed initially.

## Decision

A flat three-queue model (`production`, `development`, `training`) with three priority classes. Queues map to service tiers, not workload types. Production gets guaranteed quota; development and training borrow surplus and can be preempted. Per-application guarantees are an additive change for later. The GPU watchdog stays for idle management. Queues are hardware-agnostic; node selection is per workload.

## Tasks

Task list frozen at archive; open items were not carried out.

| Task | Status at archive |
|---|---|
| TC-010-01 Queue CRDs and PriorityClasses | Done, then renamed by 014 |
| TC-010-02 Production workloads on KAI | Done under the 014 names |
| TC-010-03 Development workloads on KAI | Done under the 014 names |
| TC-010-04 Training workloads on KAI | Done under the 014 names |
| TC-010-05 Watchdog idle detection for image-generation workloads | Not done; watchdog later suspended |
| TC-010-06 Test preemption and reclaim | Not done as a planned test; behavior was observed in use (see [017](017-gpu-capacity-queue-budget.md)) |
| TC-010-07 Developer guide for queues | Not done |

## Questions

- **Queue naming and granularity** (decided 2026-03-25). Split by workload type, or by service tier? Rejected: latency-profile names (all production was synchronous request-response, so that axis did not hold); tier numbers (indirection without clarity); modality sub-queues (policy depends on the service contract, not on what the GPU computes). Deferred: per-application queues. Decision: three flat leaves named by tier.
- **Production quota model** (decided 2026-03-19). Hard limit or unlimited? `limit: -1`, so elastic production can be added later and development can borrow unused production quota.
- **Preempting early-stage training** (decided 2026-03-19). Acceptable under two hours; protected after, through `preemptMinRuntime: 2h`. No checkpointing needed at first.
- **Binding queues to GPU types** (decided 2026-03-19). No. Pod specs target hardware.
- **Model-weight sharing for image-generation endpoints** (deferred). Out of scope for queues; the image-generation platform decides how many GPUs its endpoints use, and the production quota is tuned to match.
- **Elastic-production trigger** (deferred). Designed when production traffic patterns exist.

## Changelog

### 2026-04-12: superseded by 014

This was the first cut. Its names mixed workload type (serving vs training, prod vs dev) with priority level. Those are orthogonal: a production training job and a production inference job deserve the same protection, and a development LoRA job and a development serving job deserve the same yielding.

The scheme evolved in 014 during the capacity-block work ([013](013-gpu-capacity-strategy.md)):

- **Renamed.** `prod-serving` → `critical`, `dev-serving` → `standard`. `batch-training` merged into `standard` at the PriorityClass level; a separate training queue comes back only if `preemptMinRuntime` protection is needed.
- **New class.** `backfill` (value -100) for opportunistic GPU work and for CPU pods squatting on idle GPU nodes. 010 covered neither.
- **KAI-aware values.** 125 / 75 / -100 sit on the right sides of KAI's preemptibility boundary at 100. The old values were valid Kubernetes priorities but did not use KAI's semantics.
- **One scheduler rule.** Any pod that can land on a GPU node uses `kai-scheduler`, including CPU backfill. Before, only GPU-requesting pods went through KAI, so KAI and `default-scheduler` raced on the same node.
- **No queue-to-node binding.** Preference between reserved and spot capacity is handled by a `preemptible` taint on spot nodes and pod tolerations, not by queue-level affinity.

One consequence 010 did not anticipate: a non-preemptible queue never runs pods over its quota, so the `critical` quota must cover rollout surge as well as steady state. [017](017-gpu-capacity-queue-budget.md) records the deadlock that taught us this. Current values are in `gitops/platform/kai-queues/`.
