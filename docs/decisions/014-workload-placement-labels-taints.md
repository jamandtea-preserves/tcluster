# 014 - Workload Placement, Labels, and Taints

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Accepted (partially implemented)
- **Created:** 2026-04-12
- **Last modified:** 2026-04-12

> **Status (snapshot 2026-06):** Implemented: the schema (the `nvidia.com/gpu` and `node.jamandtea.net/preemptible` taints, removal of the custom node labels and the dead label code, the `critical` / `standard` / `backfill` PriorityClasses and KAI queues). Designed, not built: the hardware-pinned variant restructure (TC-014-06), the operational guide (TC-014-08) and admission-controller validation (TC-014-09). The capacity-block node groups this doc was written around were later removed when the blocks expired; see `docs/timeline.md`. The gpu-watchdog redesign it refers to never happened, and the watchdog was suspended at archive.

## Summary

Define the schema and conventions for scheduling workloads across tcluster's heterogeneous node pool: taints, node labels, workload labels, priority classes, and affinity patterns. Every tcluster-managed workload complies with this schema, including services scheduled for sunset.

This doc supersedes the taint/label portions of [013 - GPU Capacity Strategy](013-gpu-capacity-strategy.md) and amends [012 - Inference Service Directory Restructuring](012-inference-service-directory-restructuring.md) with a (model × architecture) variant pattern for inference services.

**Guiding principle:** KAI scheduler abstracts *placement* (priority, stability, preemption, fair sharing). Workloads own their *configuration* (architecture- specific tuning, kernel choice, quantization format). These are independent axes and should be treated as such.

**Key decisions:**

1.  Single `preemptible` taint on spot nodes; no taints on capacity block nodes.
2.  Drop all custom `node.jamandtea.net/*` labels; rely on EKS/NFD/GPU-operator auto-labels for node-side discrimination.
3.  Three KAI-aware PriorityClasses (`critical`, `standard`, `backfill`) and three matching KAI queues replace the scheme from 010; all GPU workloads and any pod on a GPU node use `schedulerName: kai-scheduler`. Enables both opportunistic GPU backfill and CPU squatting on GPU nodes without hardware partitioning.
4.  Inference services deploy as hardware-pinned variants composed across four orthogonal dimensions (engine × model × architecture × lifecycle), with each deployed variant hard-pinned via `nvidia.com/gpu.product` affinity.
5.  Workload label schema required on all tcluster-managed resources in both `app.kubernetes.io/*` and `tcluster.jamandtea.net/*` domains.
6.  Cross-architecture failover is *not* automated — capacity block failure is a pageable incident, not a scheduler concern.

## Motivation

### Current state

As of 2026-04-12, tcluster's label and taint usage has drifted into an incoherent mix:

- **Taints conflate two orthogonal properties.** The existing `gpu-spot:NoSchedule` taint means both "this is GPU hardware" (partitioning) and "this can be preempted" (risk). Design 013 doubled down by adding a `gpu-reserved` taint on capacity block nodes — same conflation, new axis.
- **Custom node labels are mostly unused.** Every GPU node carries `node.jamandtea.net/node-type`, `node.jamandtea.net/gpu-type`, `node.kubernetes.io/gpu`, `node.jamandtea.net/platform-services`, and `environment`. Of these, only `node-type` is actually consumed by any workload (and only by two — `vllm` and `sglang` inference services).
- **The GPU component has dead label code.** `infra/components/tcluster-cluster-gpu/tcluster_cluster_gpu.py:333-357` has an `_apply_gpu_node_labels()` method that computes `performance-tier`, `hardware-type`, `mig-capable` labels and exports them as a Pulumi stack output. Nothing reads the output. The docstring admits "Actual node labeling is handled by the cluster layer." Pure zombie code. Worse, `_is_mig_capable()` returns true for `p5.48xlarge` but not `p5.4xlarge` (the size the cluster used), so even if it were used it would be wrong.
- **`node.kubernetes.io/gpu` violates the reserved namespace.** The `node.kubernetes.io/*` prefix is reserved for Kubernetes core. Using it for a custom label risks future upstream collisions.
- **No schema captures architecture targeting.** The new GPU capacity strategy (013) introduces three stable classes (H100, A100, L40S) plus two on-demand classes (L4 via G6, A10G via G5). Inference workloads need to be tuned for specific architectures — a kernel compiled for SM89 Ada Lovelace won't run on SM80 Ampere, and FP8 models that run natively on H100/L40S fall back to the slower W8A16 Marlin path on A100. None of this is captured in current workload manifests.

### Why now

The GPU capacity block deploy (013) forces the issue. The existing `gpu-spot:NoSchedule` taint needs to be reworked before the CB node groups come online, because the current design adds `gpu-reserved` as a second hardware-specific taint and it's the wrong shape. Rather than ship a shape we know is wrong, we're pausing to define the right one.

### Why "everything compliant for now" (including sunset candidates)

LiteLLM will be replaced by Bifrost. Phoenix may be replaced. The `gpu-watchdog` needs a redesign. Some of the current inference manifests will be restructured per 012 and further restructured per this doc.

**Every tcluster-managed resource still gets the new schema,** regardless of deprecation status. Half-migrated schemas are worse than either endpoint — they create drift surface that outlives the sunset timeline. The work to comply is small (label additions, maybe a nodeSelector rewrite); the cost of skipping compliance is a year of "wait, why does this one service not follow the convention?"

## Design

### Placement Philosophy: What KAI Owns vs What Workloads Own

| Concern | Owner | Mechanism |
|----|----|----|
| Priority-based ordering | KAI | Queue priorities |
| Preemption on contention | KAI + K8s | Queue quotas + PriorityClass |
| Gang scheduling (multi-GPU training) | KAI | KAI PodGroup |
| Fair sharing within a queue | KAI | KAI over-quota weights |
| CB vs spot preference within an architecture class | KAI / affinity | `eks.amazonaws.com/capacityType` affinity |
| Architecture-specific kernel/dtype/quant config | Workload | Static config, baked at deploy time |
| Specific GPU SKU targeting | Workload | `nvidia.com/gpu.product` hard affinity |
| Cross-architecture failover | *(none — pageable)* | N/A |

The key separation: KAI decides *where*, workloads decide *how*. A workload tuned for H100 does not degrade to A100 via a scheduler decision — that would require different config. If you want cross-architecture coverage, deploy multiple variants.

### Taints

#### Decisions

- **Two taints on GPU nodes.** Every GPU node group (CB or spot) carries `nvidia.com/gpu:NoSchedule`. Spot-only groups *additionally* carry `node.jamandtea.net/preemptible=true:NoSchedule`.
- **No taints on arm-platform or cpu-general.**
- The existing `gpu-spot` and `gpu-reserved` custom taints are removed.
- The `nvidia.com/gpu` taint is *explicitly applied by Pulumi* on each GPU node group, not auto-applied by the NVIDIA device plugin. The device plugin's auto-taint feature is not active in this cluster, and empirical audit (2026-04-12) confirmed our current GPU nodes do not have it. Making the taint Pulumi-managed keeps the behavior deterministic and independent of GPU operator chart version.

#### Why `preemptible` (not `spot`)

- *Spelling:* `preemptible` is the standard form in the cloud ecosystem (Kubernetes `PreemptionPolicy`, GCP preemptible VMs, most scheduler docs). `preemptable` is valid English but uncommon.
- *Semantics:* describes the *property* (can be preempted), not the *source* (spot market). Travels cleanly to future CPU spot tiers (TC-012) and to any non-AWS capacity with similar behavior.
- *Decoupling:* A workload tolerating `preemptible` is declaring "I can handle being killed," which is the actual invariant. It's not declaring "I want a GPU" or "I'm running on AWS" — those are separate concerns.

#### Why no taints on CB nodes

Taints partition. Partitioning is only useful if the alternative — letting any pod land on the node — is worse. For capacity block GPU nodes:

- The CB instances are large (p4d = 96 vCPU, 1152 GiB RAM; p5.4xlarge = 16 vCPU, 256 GiB RAM). GPU workloads use a fraction of the CPU/RAM; the rest sits idle at $11.80/hr for p4d alone.
- Letting CPU workloads *backfill* that idle capacity converts waste into useful work without any scheduling drama, as long as the CPU workloads *yield* when GPU workloads need the node.
- PriorityClass + preemption is exactly the primitive for "yield under pressure." See [Priority Classes and KAI Queues](#priority-classes-and-kai-queues) below.

The counter-argument — "taints protect expensive hardware from random workloads" — is weaker than the cost of idle capacity. At our scale, the risk of a stray CPU pod landing on a CB node is minimal (we don't have many random workloads), and even if one does, preemption handles it.

#### Taint table

| Node Group | Taints |
|----|----|
| `arm-platform` | *(none)* |
| `cpu-general` | *(none)* |
| `gpu-spot` | `nvidia.com/gpu:NoSchedule` + `node.jamandtea.net/preemptible:NoSchedule` |
| `gpu-h100-cb` (capacity block) | `nvidia.com/gpu:NoSchedule` |
| `gpu-a100-cb` (capacity block) | `nvidia.com/gpu:NoSchedule` |
| *(future)* cpu-dev-spot | `node.jamandtea.net/preemptible:NoSchedule` |

#### Who must tolerate which taint

**`nvidia.com/gpu` (all GPU node groups):**

- GPU Operator DaemonSets (driver, toolkit, device-plugin, DCGM, gfd, NFD worker) — *chart already tolerates by default*
- Kepler (when running on GPU nodes) — *needs explicit toleration added*
- `kube-proxy`, `aws-node` (CNI), `ebs-csi-node`, `efs-csi-node`, `alloy-logs`, `node-exporter` — *these use wildcard tolerations (`operator: Exists` with no `key`), so they already tolerate any taint*
- Any pod that *requests* `nvidia.com/gpu` — *the device plugin admission controller auto-adds the toleration*
- Any CPU-only pod that wants to backfill GPU nodes — *must declare the toleration explicitly* (Pattern 4)

**`preemptible` (gpu-spot only):**

- Workloads willing to run on spot
- GPU Operator DaemonSets (so spot nodes get their agents)
- Kepler (so spot nodes get energy monitoring)
- Any cluster-wide DaemonSet that should cover spot nodes (verify the EFS CSI driver addon)

### Node Labels

#### Decision: Drop all custom `node.jamandtea.net/*` node labels

We lean *exclusively* on auto-provided labels for node-side discrimination. Custom labels will be reintroduced only when a clear, documented use case requires a discriminator that auto-labels don't cover.

#### Available auto-labels (free, always present)

##### From AWS/EKS

| Label | Values |
|----|----|
| `kubernetes.io/arch` | `amd64` \| `arm64` |
| `kubernetes.io/os` | `linux` |
| `topology.kubernetes.io/region` | `us-east-1` |
| `topology.kubernetes.io/zone` | `us-east-1a` \| `1b` \| `1c` \| `1f` … |
| `node.kubernetes.io/instance-type` | `m6i.2xlarge` \| `g6e.2xlarge` \| `p5.4xlarge` \| … |
| `eks.amazonaws.com/nodegroup` | `gpu-spot` \| `gpu-h100-cb` \| … |
| `eks.amazonaws.com/capacityType` | `SPOT` \| `ON_DEMAND` \| `CAPACITY_BLOCK` |
| `eks.amazonaws.com/nodegroup-image` | `ami-...` |

##### From the NVIDIA GPU Operator (on GPU nodes)

| Label | Values |
|----|----|
| `nvidia.com/gpu.product` | `NVIDIA-L40S` \| `NVIDIA-H100-80GB-HBM3` \| `NVIDIA-A100-SXM4-40GB` |
| `nvidia.com/gpu.count` | `1` \| `8` |
| `nvidia.com/gpu.memory` | `46068` \| `80550` \| `40960` (MiB) |
| `nvidia.com/gpu.family` | `ada` \| `hopper` \| `ampere` |
| `nvidia.com/gpu.compute.major` | `8` \| `9` |
| `nvidia.com/mig.capable` | `true` \| `false` |
| `nvidia.com/mig.strategy` | `none` \| `single` \| `mixed` |

##### From NFD (node feature discovery)

Full `feature.node.kubernetes.io/*` family — CPU capabilities, kernel version, PCI vendor IDs, memory topology. Rarely used for scheduling but available.

#### Custom node label policy

- The `node.jamandtea.net/*` domain is *reserved* for future node-level labels. It currently carries nothing.
- Before adding a custom node label, document the use case in this file and justify why an auto-label doesn't suffice.
- The `node.jamandtea.net/preemptible` *taint* uses the `node.*` domain even though no corresponding label exists. Taints and labels are separate mechanisms.

#### Removed (was in the old scheme)

- `environment: dev` — redundant with the entire stack being `dev`
- `node-type` (unqualified) — duplicated `node.jamandtea.net/node-type`
- `platform-services` (unqualified) — duplicated `node.jamandtea.net/platform-services`
- `node.jamandtea.net/platform-services` — never used as a selector
- `node.jamandtea.net/node-type` — used only by vllm/sglang; replaced by auto-label affinity (see [Affinity Patterns](#affinity-patterns))
- `node.jamandtea.net/gpu-type` — never used as a selector; superseded by `nvidia.com/gpu.product`
- `node.kubernetes.io/gpu` — reserved-namespace violation; never used as a selector
- All static and computed labels from `_apply_gpu_node_labels()` — dead code to be deleted

### Workload Labels

**Every tcluster-managed Kubernetes resource** (Deployments, StatefulSets, DaemonSets, Jobs, Pods, InferenceServices, ArgoCD Applications, Argo Workflows, KAI Queues) carries the required labels below. Optional labels apply when relevant.

#### Required: Standard Kubernetes recommended labels

| Label | Purpose |
|----|----|
| `app.kubernetes.io/name` | Base application name (e.g., `sglang`, `litellm`) |
| `app.kubernetes.io/instance` | Unique instance identifier (e.g., `sglang-qwen35-27b-h100`) |
| `app.kubernetes.io/part-of` | Logical group (e.g., `inference-services`, `platform`) |
| `app.kubernetes.io/managed-by` | Deployment tool: `argocd` \| `pulumi` \| `dynamic` |

`dynamic` is the provenance marker for pods created at runtime by application platforms (via client-go).

#### Required: tcluster-specific labels

| Label | Purpose |
|----|----|
| `tcluster.jamandtea.net/cluster` | Cluster identifier: `dev` (today; `prod` in future) |
| `tcluster.jamandtea.net/component` | Broad category: `platform`, `inference`, `dev-env`, `observability`, `ci-cd`, `workflow` |

#### Conditional: GPU workload labels

Required on any workload that requests `nvidia.com/gpu` or a MIG resource:

| Label | Values |
|----|----|
| `tcluster.jamandtea.net/gpu-workload` | `"true"` |
| `tcluster.jamandtea.net/gpu-arch` | `h100` \| `a100` \| `l40s` \| `l4` \| `a10g` (matches the variant the workload is tuned for) |

Note: `gpu-arch` is authoritative for *which architecture this deployment is tuned for*, not *which node it landed on*. If the deployment can target multiple architectures via soft affinity, omit this label — but we prefer hard pinning, so this is rare.

#### Conditional: Inference service labels

Required on any KServe `InferenceService` or equivalent:

| Label | Values |
|----|----|
| `tcluster.jamandtea.net/inference-engine` | `sglang` \| `vllm` \| `triton` \| `tensorrt-llm` \| `sglang-gateway` |
| `tcluster.jamandtea.net/model` | Model slug (e.g., `qwen35-27b`, `gemma2-9b`) |
| `tcluster.jamandtea.net/lifecycle` | `on-demand` \| `persistent` |

The `lifecycle` label drives operational behavior and is the contract the gpu-watchdog consumes:

- `on-demand` — spun up by a developer or automation, scaled to zero when idle. Subject to gpu-watchdog idle scale-down.
- `persistent` — always running, platform-managed. Exempt from the gpu-watchdog. Scale changes only via explicit operational control.

The label is *always explicitly set* — a missing label is a schema violation, not an implicit "on-demand" default. The gpu-watchdog refuses to act on unlabeled resources rather than guessing. This is deliberate: we'd rather a forgotten label produce a visible "why isn't the watchdog scaling this down?" investigation than a silent "why did the watchdog kill my production service?" incident.

Rationale for `lifecycle: on-demand|persistent` over `tier: development|production`: the values describe *behavior*, not a quality ranking. An on-demand variant isn't worse than a persistent one; it's different purposed. And the naming doesn't collide with the cluster-level `-dev` / `-prod` ArgoCD suffix.

#### Label schema summary

``` yaml
metadata:
  labels:
    # Required — standard K8s
    app.kubernetes.io/name: sglang
    app.kubernetes.io/instance: sglang-qwen35-27b-h100
    app.kubernetes.io/part-of: inference-services
    app.kubernetes.io/managed-by: argocd

    # Required — tcluster
    tcluster.jamandtea.net/cluster: dev
    tcluster.jamandtea.net/component: inference

    # Conditional — GPU
    tcluster.jamandtea.net/gpu-workload: "true"
    tcluster.jamandtea.net/gpu-arch: h100

    # Conditional — inference
    tcluster.jamandtea.net/inference-engine: sglang
    tcluster.jamandtea.net/model: qwen35-27b
    tcluster.jamandtea.net/lifecycle: on-demand
```

#### Label domain discipline

- `node.jamandtea.net/*` — *only* on Node objects (labels + taints). Currently no labels, one taint.
- `tcluster.jamandtea.net/*` — *only* on workload objects (Deployments, Pods, Services, Applications, etc.). Never on Nodes.
- `app.kubernetes.io/*` — upstream convention, applies to workload objects.
- Auto-labels (`kubernetes.io/*`, `eks.amazonaws.com/*`, `nvidia.com/*`, `feature.node.kubernetes.io/*`) — read-only, never set manually.

Confusing the domains (e.g., putting `tcluster.*/gpu-arch` on a Node) is a schema violation to be caught in code review.

### Priority Classes and KAI Queues

This section supersedes [010 - KAI Scheduler Queue Configuration](010-kai-scheduler-queue-configuration.md). All GPU workloads and any pod placed on a GPU node declare one priority class explicitly, use `schedulerName: kai-scheduler`, and are routed to a KAI queue via the `kai.scheduler/queue` label.

#### KAI-aware priority values

KAI Scheduler interprets PriorityClass values with its own boundary: `value < 100` means preemptible, `value >= 100` means non-preemptible. Our three classes are chosen to sit cleanly on either side of that boundary.

| Name | Value | KAI semantic | Intended Use |
|----|----|----|----|
| `critical` | 125 | non-preemptible | Must-run workloads: production pool pods, prod inference, prod training |
| `standard` | 75 | preemptible | Default for GPU workloads: dev UIs, regular inference, LoRA training |
| `backfill` | -100 | preemptible | Opportunistic GPU + CPU squatting on GPU nodes. Lowest priority. `preemptionPolicy: Never` — never preempts anyone. |

Notes:

- The previous 010 names (`prod-serving`, `dev-serving`, `batch-training`) conflated workload *type* with priority *level*. A prod training job and a prod inference job both deserve `critical`; a dev LoRA job and a dev serving job both deserve `standard`. The new names describe priority, not purpose.
- Values are KAI-specific. K8s native preemption respects relative ordering, so small values still work — we don't need the million-scale values from some other schedulers.
- `backfill` at -100 stays below *anything* that might use the system default priority (0), which keeps CPU-only pods with no priority class from accidentally outranking backfill work.

#### KAI queues

Three queues, parented under a single `gpu` root. Queue "priority" controls over-quota allocation ordering (higher = served first). Quota is guaranteed, limit is maximum (`-1` = unlimited).

| Queue name | Parent | Priority | GPU quota | GPU limit | CPU / memory | Purpose |
|----|----|----|----|----|----|----|
| `gpu` | — | — | -1 | -1 | -1 / -1 | Root queue. Unlimited, aggregates child queues. |
| `critical` | `gpu` | 200 | 3 | -1 | -1 / -1 | `critical` class pods. Reserved 3 GPU slots, unlimited burst when idle. |
| `standard` | `gpu` | 100 | 0 | 6 | -1 / -1 | `standard` class pods. No guarantee, up to 6 GPU slots. |
| `backfill` | `gpu` | 10 | 0 | -1 | -1 / -1 | `backfill` class pods. No guarantee, unlimited burst on idle capacity. GPU-requesting and CPU-only backfill both land here. |

The initial quota numbers reflect a 9-GPU reserved footprint (8× A100-40GB, 1× H100-80GB): 3 guaranteed to critical, up to 6 for standard, the remainder floats in backfill. Revisit quotas once real usage data is available.

#### The unified scheduler rule

> *If your pod has `nvidia.com/gpu:NoSchedule` in its tolerations OR requests `nvidia.com/gpu`, set `schedulerName: kai-scheduler` and declare a `kai.scheduler/queue` label.*

This rule covers two categories that both belong in the `backfill` tier:

- **Category 1 — Opportunistic GPU.** Pods that *need* a GPU but are happy with whatever is available. Request `nvidia.com/gpu: 1`, use `priorityClass:  backfill`, tolerate `node.jamandtea.net/preemptible` (so they can use spot). Evicted by any `standard` or `critical` pod that needs the slot.
- **Category 2 — CPU backfill on GPU nodes.** Pods that do *not* need a GPU but squat on idle CPU/memory on expensive GPU nodes. No GPU request, so KAI's GPU accounting ignores them. Tolerate `nvidia.com/gpu:NoSchedule` so they can land on GPU nodes in the first place.

Both categories use the same priority class, the same queue, and the same scheduler. The only difference is whether they happen to request GPU.

Pods that never land on GPU nodes (platform services on `cpu-general` or `arm-platform`, ArgoCD, monitoring daemons, etc.) continue to use the default scheduler — nothing changes for them.

#### Why KAI handles backfill too

An earlier version of this section had backfill on `default-scheduler` and KAI on GPU pods, separated. That creates a known race: KAI pre-reserves CPU/RAM for a gang-scheduled training pod while default-scheduler places a backfill pod that consumes the reservation. The clean fix is the unified rule above — any pod that can land on a GPU node routes through KAI, so KAI has the full picture of what's scheduled where. This is a supported KAI usage pattern; KAI places non-GPU pods fine.

#### Semantics and QoS

- **Guaranteed QoS** (`requests` == `limits`) gives GPU pods the strongest protection against eviction and OOM.
- **BestEffort QoS** (no requests, no limits) gets OOM-killed first under memory pressure — appropriate for `backfill` pods that can restart.
- **`preemptionPolicy: Never`** on the `backfill` class ensures a backfill pod never preempts another pod — it can only *be* preempted. Combined with the lowest priority value and BestEffort QoS, backfill pods always yield first under any pressure.

#### What triggers spot GPU node spin-up

There is no KAI-specific autoscaling mechanism. Cluster Autoscaler reacts to `Pending` pods. A `backfill`-tier pod submitted with the `preemptible` taint toleration will, if no slot is available on reserved capacity, cause CA to scale the `gpu-spot` node group up by one. The new node (L40S, A10G, etc.) joins; the pod lands on it. This is pure reactive k8s autoscaling — no prediction, no queue-level configuration.

One subtle consequence: `backfill` and `standard` tier pods should NOT hard-pin `nvidia.com/gpu.product` affinity. If they do, CA can't help them when only a different GPU SKU is available. Hardware architecture hard-pins are a `critical`-tier concept (e.g., qwen bf16 requires H100). See the affinity patterns below.

#### Queue-to-node binding

We do *not* use any queue-level node affinity. Placement preference between reserved and spot capacity is handled by taint tolerations:

- Spot nodes get `node.jamandtea.net/preemptible:NoSchedule`.
- `critical` pods do *not* add this toleration → they can never land on spot, so they always land on reserved CB capacity.
- `standard` and `backfill` pods add this toleration → they can use either reserved or spot.

No explicit `eks.amazonaws.com/capacityType` affinity needed. The taint does the work.

### Affinity Patterns

Recipes for the common placement cases. This doc defines the shapes; the operational guide planned in TC-014-08 was never written.

#### Pattern 1: Platform service (architecture-pinned)

Land on a specific CPU architecture. No GPU, no preemption tolerance.

``` yaml
spec:
  template:
    spec:
      priorityClassName: # omitted — system default (0)
      nodeSelector:
        kubernetes.io/arch: arm64  # or amd64
```

#### Pattern 2: GPU inference — hardware-pinned variant

Target a specific GPU SKU. Hard affinity — fails to schedule if unavailable rather than silently running on the wrong hardware.

``` yaml
spec:
  template:
    spec:
      priorityClassName: standard  # or critical for production
      schedulerName: kai-scheduler
      affinity:
        nodeAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
            nodeSelectorTerms:
            - matchExpressions:
              - key: nvidia.com/gpu.product
                operator: In
                values: [NVIDIA-H100-80GB-HBM3]
      containers:
      - name: inference
        resources:
          requests:
            nvidia.com/gpu: "1"
            memory: 32Gi
            cpu: "4"
          limits:
            nvidia.com/gpu: "1"
            memory: 32Gi    # == requests → Guaranteed QoS
            cpu: "4"
```

The `nvidia.com/gpu:NoSchedule` taint is *explicitly applied by Pulumi* on every GPU node group (`gpu-spot` and the capacity-block groups), not auto-applied by the device plugin. The device plugin does, however, auto-add a toleration to any pod that *requests* `nvidia.com/gpu`, so pods with a GPU resource request don't need to declare the toleration manually. Pods without a GPU request (backfill Category 2) must declare the toleration explicitly — see Pattern 4 below.

#### Pattern 3: GPU workload on MIG slice

Target an A100 MIG partition. The resource name encodes the partition size; `nvidia.com/mig.strategy=mixed` (set on the node group) tells the device plugin to expose MIG devices as first-class resources.

*(MIG was deferred and never used by any workload. This pattern is retained for reference.)*

``` yaml
spec:
  template:
    spec:
      priorityClassName: standard
      schedulerName: kai-scheduler
      affinity:
        nodeAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
            nodeSelectorTerms:
            - matchExpressions:
              - key: nvidia.com/gpu.product
                operator: In
                values: [NVIDIA-A100-SXM4-40GB]
              - key: nvidia.com/mig.strategy
                operator: In
                values: [mixed]
      containers:
      - name: small-inference
        resources:
          requests:
            nvidia.com/mig-3g.20gb: "1"  # 3/7 compute, 20 GB VRAM
          limits:
            nvidia.com/mig-3g.20gb: "1"
```

#### Pattern 4: CPU backfill on any node (including GPU)

Willing to run anywhere, cheapest preempted first.

``` yaml
spec:
  template:
    spec:
      priorityClassName: backfill
      tolerations:
        # Tolerate preemptible nodes (spot)
        - key: node.jamandtea.net/preemptible
          operator: Exists
          effect: NoSchedule
        # Tolerate the explicit nvidia.com/gpu taint (Pulumi-applied on all
        # GPU node groups) so GPU nodes are eligible even though this
        # workload doesn't request GPUs
        - key: nvidia.com/gpu
          operator: Exists
          effect: NoSchedule
      # No nodeSelector — let the scheduler pick anywhere
      containers:
      - name: work
        resources:
          requests:       # BestEffort if omitted; Burstable if partial
            cpu: 500m
            memory: 512Mi
          # No limits → Burstable QoS
```

#### Pattern 5: AZ-pinned (EBS colocation)

For workloads tied to an EBS volume in a specific AZ. Current example: buildkitd.

``` yaml
spec:
  template:
    spec:
      nodeSelector:
        kubernetes.io/arch: amd64
      affinity:
        nodeAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
            nodeSelectorTerms:
            - matchExpressions:
              - key: topology.kubernetes.io/zone
                operator: In
                values: [us-east-1a]
```

#### Pattern 6: Prefer stable capacity, fall back within architecture class

For workloads that prefer a capacity block but are willing to run on on-demand of the same architecture. Soft preference, not hard.

``` yaml
spec:
  template:
    spec:
      priorityClassName: standard
      schedulerName: kai-scheduler
      affinity:
        nodeAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
            nodeSelectorTerms:
            - matchExpressions:
              - key: nvidia.com/gpu.product
                operator: In
                values: [NVIDIA-L40S]
          preferredDuringSchedulingIgnoredDuringExecution:
            - weight: 100
              preference:
                matchExpressions:
                - key: eks.amazonaws.com/capacityType
                  operator: NotIn
                  values: [SPOT]
```

This places on L40S, preferring CB/on-demand L40S over spot L40S. Critically, it does NOT accept A100 or H100 as fallback — the workload's kernels are tuned for L40S.

### Inference Variants: Four Orthogonal Dimensions

A deployed inference instance is a composite of four independent dimensions:

| Dimension | Values | Determines |
|----|----|----|
| Engine | `sglang`, `vllm`, *(future)* `triton`, `tensorrt-llm`, `sglang-gateway` | Runtime binary, base args, engine labels |
| Model | `qwen35-27b`, `gemma2-9b`, `deepseek-r1-14b`, … | `MODEL_PATH`, base memory, chat template |
| Architecture | `h100`, `a100`, `l40s`, `l4`, `a10g` | `nvidia.com/gpu.product` affinity, arch-specific engine args, quant format |
| Lifecycle | `on-demand`, `persistent` | `minReplicas`, priority class, watchdog behavior, name suffix |

**Dimensions 1–3 determine *configuration*** (which flags to pass, which node to land on). **Dimension 4 determines *operational behavior*** (scaling, who manages it, whether the watchdog touches it). For the same (engine × model × architecture) tuple, the on-demand and persistent variants run *identical pod configurations* — only their replica counts, priority, lifecycle label, and management contract differ.

The variant matrix is *sparse*: we build only the combinations that a real workload needs. Not every model needs every architecture (a 35B-MoE doesn't fit on a 24 GB L4); not every (model × arch) pair needs a persistent variant (most models stay on-demand indefinitely).

#### Rationale for hard-pinning on architecture

Inference frameworks (SGLang, vLLM, Triton, TensorRT-LLM) require architecture-specific configuration that cannot be abstracted at schedule time:

- `--dtype`, `--quantization`, `--kv-cache-dtype` differ by chip family
- `--tensor-parallel-size` depends on GPU count per node
- `--max-model-len` depends on available VRAM
- TensorRT-LLM engines are literally compiled per-SM and won't run on a different architecture at all
- Native FP8 (Hopper, Ada) vs W8A16 fallback (Ampere) is ~25-40% perf delta

A runtime architecture detection layer (init container that picks args based on `nvidia.com/gpu.product` from the downward API) is technically possible but:

- Slows startup (already 5-10 min for large models)
- Hides the choice — two deployments on two architectures appear "the same" but actually run very differently
- Cannot handle TensorRT-LLM at all (compiled engines are per-arch binaries)

Hard-pinning via `nvidia.com/gpu.product` affinity also gives clear failure modes: a pending pod with "no nodes match" is actionable; a silently-slower pod running on the wrong SM major is not.

#### Naming convention

`<engine>-<model>-<arch>[-<lifecycle>]`

where `<lifecycle>` is *omitted* for the on-demand default and `-prod` for persistent variants.

Examples:

- `sglang-qwen35-27b-h100` — on-demand SGLang Qwen27B on H100
- `sglang-qwen35-27b-a100-prod` — persistent SGLang Qwen27B on A100
- `vllm-deepseek-r1-14b-a100` — on-demand vLLM DeepSeek on A100
- `sglang-gemma2-9b-a100-mig` — on-demand Gemma on a 3g.20gb MIG slice
- `tensorrt-llm-qwen35-9b-h100` — on-demand TensorRT-LLM Qwen9B on H100

The `<arch>` token matches `tcluster.jamandtea.net/gpu-arch` label values. The `<lifecycle>` suffix is `-prod` because "prod" is the natural shorthand for "the persistent one you don't poke at" — the directory name, Application name, and `lifecycle` label stay consistent, with the directory authoritative.

Note: ArgoCD appends a cluster-level suffix (today `-dev`) to every Application name. So the full ArgoCD Application name is `sglang-qwen35-27b-a100-prod-dev` — `-prod` is the *lifecycle*, `-dev` is the *cluster*. The collision is ugly but unambiguous. If we eventually add a production cluster, we'll rename the cluster suffix then (e.g., `-tcluster-dev`, `-tcluster-prod`). Not a problem worth solving preemptively.

#### Directory structure (amends 012)

[Design 012](012-inference-service-directory-restructuring.md) established a `gitops/inference/<engine>/<model>/` structure with a single kustomization per model. This doc amends that structure to add both architecture and lifecycle dimensions:

``` example
gitops/inference/
├── sglang/
│   ├── base/                          # engine base (SGLang defaults)
│   │   ├── inferenceservice.yaml
│   │   ├── tailscale-service.yaml
│   │   └── kustomization.yaml
│   ├── qwen35-27b/
│   │   ├── base/                      # model base — NOT deployed
│   │   │   └── kustomization.yaml     # MODEL_PATH, base memory, model-level labels
│   │   ├── a100/                      # deployed: on-demand A100
│   │   │   └── kustomization.yaml     # arch affinity + A100 args + on-demand defaults
│   │   ├── a100-prod/                 # deployed: persistent A100 (when needed)
│   │   │   └── kustomization.yaml     # same arch stuff + persistent overrides
│   │   ├── h100/                      # deployed: on-demand H100
│   │   └── l40s/                      # deployed: on-demand L40S
│   └── gemma2-9b/
│       ├── base/
│       ├── l40s/                      # deployed
│       ├── a100-mig/                  # deployed: 3g.20gb MIG slice
│       └── l4/                        # deployed (future, when g6 on-demand lands)
└── vllm/
    └── ...
```

**What gets defined where:**

| Layer | Example contents |
|----|----|
| *engine base* (not deployed) | Runtime name, tailscale service template, GenAI-common args, tolerations (device plugin), metrics, volume mounts, engine-level labels |
| *model base* (not deployed) | `MODEL_PATH`, base memory, chat template configmap if needed, model-level labels |
| *arch-lifecycle variant* (deployed) | `nvidia.com/gpu.product` affinity, arch-specific args, memory adjustments, `minReplicas`/`maxReplicas`, `priorityClassName`, `tcluster.jamandtea.net/gpu-arch` + `lifecycle` labels, Tailscale service name |

#### What differs between on-demand and persistent variants of the same (model × arch)

| Field | on-demand (default) | persistent (`-prod` suffix) |
|----|----|----|
| Directory suffix | *(none)* | `-prod` |
| `metadata.name` | `sglang-qwen35-27b-a100` | `sglang-qwen35-27b-a100-prod` |
| `lifecycle` label | `on-demand` | `persistent` |
| `priorityClassName` | `standard` | `critical` |
| `spec.predictor.minReplicas` | `0` | `1` (or more) |
| `spec.predictor.maxReplicas` | `1` | Scaling target |
| KAI queue | `standard` | `critical` |
| gpu-watchdog | Managed (scale to 0 when idle) | Ignored |
| Scaling trigger | Developer action, idle detection | HPA/KEDA (eventually) |
| Tailscale service name | `sglang-qwen35-27b-a100-tailscale` | `sglang-qwen35-27b-a100-prod-tailscale` |

*The core inference configuration* — engine binary, model path, args, quantization, GPU affinity, memory — *is identical between on-demand and persistent variants of the same (engine × model × architecture) tuple.* The difference is entirely in operational fields.

#### Duplication strategy: start flat, refactor if it hurts

For each (model × arch) pair that has both an on-demand and persistent variant, the two kustomization files share arch-specific patches (affinity, engine args, memory adjustments). That's roughly 15–25 lines of duplication per pair.

*For now, we accept the duplication.* A flat structure — two independent kustomization files per pair — is simpler, requires no new kustomize concepts, and scales fine for the 1–3 persistent variants we expect in the near term.

*If* we hit 4+ persistent variants, or arch tuning changes start requiring synchronized updates across multiple files and we forget to update one, we migrate to kustomize *components* (`kind: Component`) — the canonical tool for composable overlays. Components would let a variant file name its composition (e.g., `components: [../_arch/a100, ../_lifecycle/prod]`) with zero duplication.

The components path is *additive* — we can adopt it later without disrupting existing on-demand variants. Deferring is a safe choice. See [Questions](#questions) for the open question on when to revisit.

#### ApplicationSet generator update

The existing generator pattern `gitops/inference/*/[!base]*` matches model directories. It needs updating to `gitops/inference/*/*/[!base]*` to match arch-lifecycle variant directories instead. Both engine-level `base/` and model-level `base/` must be excluded.

#### Application naming

`<engine>-<model>-<arch>[-<lifecycle>]-<cluster>`

Examples (today, with cluster `dev`):

- `sglang-qwen35-27b-h100-dev` — on-demand H100 variant on dev cluster
- `sglang-qwen35-27b-a100-prod-dev` — persistent A100 variant on dev cluster
- `vllm-deepseek-r1-14b-a100-dev` — on-demand A100 variant on dev cluster

### Graceful Degradation

#### Within an architecture class: yes

A variant tuned for L40S can prefer CB/on-demand L40S and fall back to spot L40S. Same chip family, same kernels, same config — only stability differs. Implemented via the Pattern 6 soft affinity on `eks.amazonaws.com/capacityType`.

Same logic applies within Ampere (A100 CB → A100 spot when we ever have spot A100) or Hopper (H100 CB → H100 spot).

#### Across architecture classes: no

An L40S workload does not fall back to A100, and an A100 workload does not fall back to L40S. These are different deployments with different tuning. "Graceful" failover across architectures would require one of:

1.  Runtime architecture detection (rejected above)
2.  Router-level failover (Bifrost, sglang-gateway) that directs traffic to a different variant if the primary is unhealthy — this is a future consideration once we have multiple production variants

Capacity block unavailability on a production workload is a *pageable incident*, not something the scheduler handles. CBs are stable for weeks; manual recovery is cheap compared to building cross-architecture failover.

### GPU Watchdog Interaction

The gpu-watchdog (pending redesign) is responsible for scaling idle development inference variants to zero. Its interface to this schema:

- Watches Deployments (or InferenceServices) with `tcluster.jamandtea.net/lifecycle: on-demand` label
- Ignores anything with `tcluster.jamandtea.net/lifecycle: persistent`
- Refuses to act on resources missing the `lifecycle` label (explicit is better than inferred for scale-down decisions)
- Uses inference request metrics (engine-emitted) to determine idleness
- Scales `replicas` to 0 when idle exceeds threshold
- Architecture-agnostic: it doesn't care whether a variant is H100 or L40S

The watchdog redesign tracks in a separate design doc (TBD); this doc defines the *contract* the watchdog consumes.

## Decision

Accepted 2026-04-12. All sections above are decisions, not proposals. The implementation follows via the tasks in [Tasks](#tasks).

Existing tasks affected: TC-013-13a (taint rename) becomes the first migration step under this doc; TC-013-13b (priority class rollout) maps to TC-014-02 below; TC-013-13c (label taxonomy) is superseded by this doc and its task list.

## Tasks

Task list frozen at archive. TC-014-01 to 04 were carried out in code; their markers were set to done during release preparation, without close dates. TC-014-05 to 09 were not carried out.

### DONE [TC-014-01] Rename `gpu-spot` taint to `preemptible`

Deploy-blocking for TC-013-05 (p5 CB node group).

- `Pulumi.dev.yaml`: rename taint key on `gpu-spot` node group; remove taints entirely from the capacity-block node groups
- `tcluster_cluster_gpu.py`: update GPU operator DaemonSet and NFD worker tolerations — rename `gpu-spot` to `preemptible`, drop `gpu-reserved`
- `tcluster_cluster_monitoring.py:205`: rename Kepler toleration key
- `gitops/inference/{vllm,sglang}/base/inferenceservice.yaml`: remove the `gpu-spot` toleration entry and the `node-type: gpu-spot` nodeSelector (production inference shouldn't be on spot by default; variants that want spot opt in via TC-014-06 architecture variants)
- Verify EFS CSI driver addon still tolerates the renamed taint (TC-013-17)

### DONE [TC-014-02] Replace 010 KAI classes + queues with `critical`/`standard`/`backfill` scheme

Edit existing files (not a new directory):

- `gitops/platform/kai-queues/priority-classes.yaml` — replace the three 010 classes (`prod-serving`, `dev-serving`, `batch-training`) with the new `critical` (125), `standard` (75), `backfill` (-100) per the [Priority Classes and KAI Queues](#priority-classes-and-kai-queues) table.
- `gitops/platform/kai-queues/queues.yaml` — replace the three 010 queues (`production`, `development`, `training`) with the new `critical`, `standard`, `backfill` queues (three queues under the `gpu` root) with initial quotas.

This is a wholesale replacement, not an additive change. The existing 010 classes and queues are deleted; any workload referencing them must be updated in the same change or it will fail to schedule. The sglang/vllm base specs get updated in TC-014-01; any platform outside this repo that creates pods at runtime must be updated in the same window.

Mark [010](010-kai-scheduler-queue-configuration.md) as `Superseded` in the README and add a changelog at the bottom pointing here.

Deploy-sequencing: this change must land in the same coordinated window as the runtime platform updates and the sglang/vllm base spec updates — otherwise running workloads reference deleted classes and go Pending.

### DONE [TC-014-03] Remove dead node labels from `Pulumi.dev.yaml`

For every node group in `infra/tcluster-cluster-core/Pulumi.dev.yaml`, delete:

- `environment: dev`
- `node-type` (unqualified)
- `platform-services` (unqualified, both groups)
- `node.jamandtea.net/platform-services`
- `node.jamandtea.net/node-type`
- `node.jamandtea.net/gpu-type`
- `node.kubernetes.io/gpu`

Node groups should end up with empty `labels: {}` (or the key omitted entirely). All node-side discrimination flows through auto-labels.

Verify no workload in the repo references the removed labels as selectors before merging.

### DONE [TC-014-04] Delete zombie GPU label code

`infra/components/tcluster-cluster-gpu/tcluster_cluster_gpu.py`:

- Delete `_apply_gpu_node_labels()` (lines 333-357)
- Delete the `self._apply_gpu_node_labels()` call in `__init__`
- Delete `PERFORMANCE_TIER_MAP` constant
- Delete `_get_gpu_hardware_type()` and `_is_mig_capable()` helpers (only used by the dead label function)
- Delete `self.gpu_labels` attribute and `node_group_labels` property
- Delete the `gpu_node_labels` stack export in `tcluster-cluster-core/__main__.py:253`

### TODO [TC-014-05] Label schema migration for existing workloads

Audit every workload in `gitops/services/` and `gitops/platform/` for label compliance. For each:

- Add missing `app.kubernetes.io/*` labels if incomplete
- Add `tcluster.jamandtea.net/cluster: dev`
- Add `tcluster.jamandtea.net/component` with the right category
- Update any `nodeSelector` that referenced dropped custom labels to use auto-labels instead

Includes sunset candidates (LiteLLM, Phoenix). Half-migrated schemas create more drift than either endpoint.

Services to update: bifrost, buildkitd, external-apis, gpu-watchdog, homepage, litellm, mlflow, phoenix, whoami, argo-workflows, kai-queues, inference-metrics, kserve, kserve-runtimes, tailscale-connector, plus the application services deployed alongside them.

### TODO [TC-014-06] Restructure inference variants by four dimensions

Amends and extends 012. For each existing model overlay in `gitops/inference/{sglang,vllm}/<model>/`:

1.  Convert the existing flat overlay into a `base/` subdirectory that holds model-level patches (`MODEL_PATH`, base memory, model labels). Not deployed.
2.  Create arch-lifecycle variant directories — `a100/`, `h100/`, `l40s/` for on-demand variants, `a100-prod/` / `h100-prod/` / etc. when a persistent variant is needed.
3.  Each variant kustomization:
    - Hard `nvidia.com/gpu.product` affinity
    - Arch-specific engine args (dtype, quantization, max-model-len)
    - Memory adjustments for that arch (e.g., W8A16 inflation on A100)
    - `priorityClassName` (`standard` on-demand, `critical` persistent)
    - `minReplicas` (`0` on-demand, `1+` persistent)
    - `tcluster.jamandtea.net/gpu-arch` label
    - `tcluster.jamandtea.net/lifecycle` label (explicit: `on-demand` or `persistent`)
    - Tailscale service name patch
4.  Update the `inference-services` ApplicationSet generator pattern from `gitops/inference/*/[!base]*` to `gitops/inference/*/*/[!base]*` and verify that the expected Applications are generated (both engine-level and model-level `base/` dirs excluded).

Variant matrix is sparse — build only what workloads need. Suggested starting set:

- Qwen35-27b: `a100` (primary), `h100` (benchmark), `a100-prod` when we designate a production always-on instance
- Image models (Qwen Edit bf16): `h100` only (doesn't fit elsewhere)
- Small models (Gemma 9B): `l40s`, `a100-mig` (3g.20gb slice)
- Research/experimental models: selective, as needed

*Duplication strategy:* on-demand and persistent variants of the same (model × arch) will share arch-specific patches. For now, accept the duplication — two self-contained kustomization files. Revisit with kustomize components if duplication hits 4+ persistent variants or starts causing sync errors. See [OPEN Kustomize components adoption](#open-kustomize-components-adoption).

Include migration of the existing running `sglang-qwen35-27b` with minimal downtime (option A from 012: accept brief interruption during migration).

### TODO [TC-014-08] Rewrite `docs/guides/node-architecture.md`

The existing guide references dropped labels (`platform-services`, `node-type`, `node.kubernetes.io/gpu`) as if they were the primary discriminators. Rewrite to:

- Document the auto-label sources (EKS, NFD, GPU operator)
- Cover the six affinity patterns from [Affinity Patterns](#affinity-patterns)
- Document the three priority classes and when to use each
- Document the preemptible taint and who must tolerate it
- Document the (model × architecture) inference variant convention
- Document the label schema for workload authors
- Remove all examples using dropped labels

Target audience: someone writing a new workload manifest for the cluster. The guide is the operational reference; this design doc is the why.

### TODO [TC-014-09] Schema validation (future)

Future work, not blocking. Add an admission controller (OPA/Gatekeeper or Kyverno) that validates the workload label schema on Pod/Deployment/ InferenceService creation. Surfaces drift automatically rather than relying on code review.

Scope to consider: warn vs. block, how to handle legacy resources during cutover, exemptions for system namespaces.

## Questions

### DECIDED Drop all custom node labels for now

Should we keep a minimal custom label like `node.jamandtea.net/role: platform|general|gpu` for logical tiering?

*Decision: No.* Auto-labels cover every current discrimination use case. Custom labels will be reintroduced only with a documented use case that auto-labels cannot serve. This is recoverable if we're wrong — adding labels later is cheap, and it avoids maintaining a label contract we don't actually need.

### DECIDED Use `preemptible` over `spot` or `interruptible`

`preemptible` is the standard form in K8s (`PreemptionPolicy`) and GCP. It describes the property (can be preempted) rather than the source (spot market). Travels cleanly to future non-AWS capacity and to CPU spot tiers.

### DECIDED No taints on capacity block nodes

A taint would partition the node to GPU workloads only, wasting ~80 vCPU and ~1 TiB RAM on a p4d. PriorityClass + preemption allows CPU backfill on those resources while still protecting GPU workloads from starvation.

At our scale, the risk of a stray workload landing on a CB node is low, and backfill preemption handles it anyway.

### DECIDED Hard affinity (not soft) for GPU architecture pinning

Soft affinity would let a workload tuned for H100 silently land on A100 and run at 60-75% performance via the W8A16 fallback path. That's worse than failing to schedule. Hard affinity gives clear failure modes: a pending pod with "no nodes match" is actionable; a silently-slower pod is not.

TensorRT-LLM compiled engines are per-SM-major binaries and literally cannot run on the wrong architecture — soft affinity would be a bug waiting to happen when we adopt it.

### DECIDED No cross-architecture failover automation

Cross-architecture failover would require either runtime detection (rejected) or a router layer (future, out of scope for this doc). Capacity blocks are stable for weeks; manual recovery from CB loss is cheap compared to building automation.

If a future production variant genuinely needs cross-architecture HA, it goes in a new design doc that covers the router/gateway approach.

### OPEN Neuron architecture as a 5th class?

AWS Trainium (trn1) and Inferentia (inf2) offer cost savings for specific workloads but require the AWS Neuron SDK and neuron-specific inference engines (neuronx-vllm, neuron-compiled TensorRT-LLM equivalents). They are *not* NVIDIA GPUs and do not expose `nvidia.com/gpu` resources.

Not a blocker for 014 adoption. When we pursue Neuron, it will be a parallel track with its own variant scheme (likely `<engine>-<model>-neuron-<chip>`) and a separate resource request (`aws.amazon.com/neuron`). The `tcluster.jamandtea.net/gpu-arch` label would extend with values `trainium1`, `inferentia2`, or similar.

Revisit: when we have a concrete cost model for a workload on Neuron that beats the NVIDIA path.

### OPEN Admission controller enforcement

TC-014-09 describes future schema validation via OPA/Gatekeeper or Kyverno. Open questions:

- Warn vs. block? Blocking is stricter but risks blocking legitimate edge cases (system namespaces, bootstrap resources).
- Where does the policy live in the gitops repo?
- What's the exemption list at launch?

Revisit after TC-014-05 lands — we need real compliance data before we know how strict to be.

### DECIDED Lifecycle variants share a parent directory, distinguished by `-prod` suffix

On-demand and persistent variants of the same (engine × model × arch) live side-by-side in the model directory, distinguished by directory name:

``` example
qwen35-27b/
├── base/         # model base, not deployed
├── a100/         # on-demand (default, no suffix)
└── a100-prod/    # persistent (explicit -prod suffix)
```

Rather than nesting (`a100/dev/`, `a100/prod/`) or sibling top-level folders (`dev-variants/`, `prod-variants/`). The flat layout keeps the ApplicationSet generator simple and makes the variant matrix visible at a glance.

The `lifecycle` label is always set explicitly on both variants — no "missing label means on-demand" inference, since the gpu-watchdog consumes the label as an authoritative signal.

### OPEN Kustomize components adoption

For (model × arch) pairs with both on-demand and persistent variants, the two kustomization files share arch-specific patches (affinity, engine args, memory adjustments) — roughly 15-25 lines of duplication per pair.

We *currently* accept the duplication and use flat, self-contained kustomization files. This avoids a new kustomize concept and keeps each variant readable in isolation.

Migration trigger: when any of the following is true, revisit and adopt kustomize `kind: Component` overlays for reusable arch-tuning and lifecycle-tuning overlays.

- 4+ persistent variants exist across all models
- A sync error occurs where someone updated the on-demand variant's arch tuning but forgot to update the persistent variant (or vice versa)
- A third lifecycle tier is introduced (e.g., `benchmark` for reproducible cost-per-token testing)

Components path is additive — migration can happen without disrupting on-demand variants. Layout would be:

``` example
qwen35-27b/
├── base/
├── _arch/a100/        # kind: Component, reusable
├── _arch/h100/        # kind: Component, reusable
├── _lifecycle/prod/   # kind: Component, reusable
├── a100/              # deployed; components: [../_arch/a100]
├── a100-prod/         # deployed; components: [../_arch/a100, ../_lifecycle/prod]
└── h100/              # deployed; components: [../_arch/h100]
```

Revisit: during TC-014-06 retrospective, or the first time a sync error actually happens.
