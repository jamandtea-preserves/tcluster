# 017 - GPU Capacity and Queue Budget Strategy

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Draft
- **Created:** 2026-04-19
- **Last modified:** 2026-06 (rewritten for publication)

> **Snapshot 2026-06. Draft, never decided.** Implemented, in a different form than proposed: `critical` quota 10 and `standard` limit 12 shipped the day this draft was written (see `gitops/platform/kai-queues/queues.yaml`). Designed, not built: per-pool queue overrides for the image-generation platform, tighter spot `max_size` values. Superseded by the on-demand g7e layout of late April, then by zero standing GPUs in June. See [the capacity timeline](../timeline.md).

## Summary

Size the KAI queue quotas and the spot node-group ceilings for the capacity-block plus spot model in [013](013-gpu-capacity-strategy.md), so that legitimate bursts run and runaway spot spend does not. Three workload classes drove the numbers:

- **always-on image-generation pools** (`critical`), created at runtime by an image-generation platform;
- **evaluation runs** (`standard`), which push traffic through the existing pools;
- **LoRA training bursts** (`standard`), one GPU per job.

This draft replaces the quota parts of [014](014-workload-placement-labels-taints.md) and the capacity projections in 013. Both assumed a 9-GPU reserved footprint (8x A100 plus 1x H100). That footprint was gone: the H100 block had ended and was not renewed.

## Context

### Cost pressure

We worked to a fixed monthly GPU budget. The remaining A100 block consumed about 40% of it as sunk cost. Spot was the controllable variable, and an uncapped training burst or evaluation run could push spot spend past the rest of the budget.

### Observed traffic (2026-04-19)

**1. Always-on image-generation pools (`critical`).** The platform keeps pool pods running per model. They are latency-sensitive and must survive spot preemption. Two replicas per pool at steady state, three under load.

| Pool model | Measured peak, A100 | Measured peak, H100 | Measured peak, L40S | Fits A100 40GB? |
|---|---|---|---|---|
| Flux dev (bf16) | **39,998 MiB** | | | Barely (1 GiB) |
| Qwen Image (fp8) | 32,796 MiB | | | Yes (8 GiB) |
| Qwen Image (bf16) | | **49,406 MiB** | 40,606 MiB | No |

Steady state was 4-6 GPUs (two or three pools, two replicas each). Peak was 9 (three pools, three replicas, during an evaluation burst). Queue `critical`, PriorityClass value 125 (non-preemptible).

**2. Evaluation runs (`standard`).** Serial image-generation suites of 300+ images, a few times a day, 1-2 hours each. They raise pool utilization and can trigger a pool scale-up when queue depth grows, but they do not create GPU pods of their own.

**3. LoRA training bursts (`standard`).** Batches of 8-14+ concurrent jobs, one GPU each, 15-90 minutes per job. This was the main driver of spot spend.

On 2026-04-19, 14 concurrent training jobs landed on the A100 block (4), p4d spot (4), L40S spot (5) and H100 spot (1). Cluster Autoscaler's least-waste expander picked p4d spot for the bulk and L40S for overflow. The spot nodes scaled to zero within 10 minutes of the jobs finishing. The burst added about 16 L40S-spot-hours per hour on top of the block.

### The queue quota problem

Quotas had been sized for the 9-GPU world and were bumped reactively three times in a week:

| Date | Change | Trigger |
|---|---|---|
| 2026-04-13 | critical quota 3 → 5 | bf16 pool rollout deadlocked |
| 2026-04-19 | critical quota 5 → 8 | a third pool plus two replicas blocked |
| 2026-04-19 | standard limit 6 → unlimited | 10 training jobs blocked |

The rollout deadlock is the important one. KAI never schedules a non-preemptible pod (PriorityClass value 100 or more) over its queue's quota, whatever the limit says. A Deployment rollout briefly needs old and new pods at once, so a `critical` quota sized exactly to steady state blocks every rollout.

### Node-group topology vs queue ceilings

| Node group | Instance | GPUs/node | Max nodes | Max GPUs | Capacity type |
|---|---|---|---|---|---|
| `gpu-a100-<date>` | p4d.24xlarge | 8 | 1 | 8 | Capacity block |
| `gpu-spot` | g6e.{2,4}xlarge | 1 | 8 | 8 | Spot |
| `gpu-spot-a100` | p4d.24xlarge | 8 | 1 | 8 | Spot |
| `gpu-spot-h100` | p5.4xlarge | 1 | 2 | 2 | Spot |
| **Total** | | | | **26** | |

### VRAM-range placement

The image-generation platform derives a VRAM range from each pool's measured peak, with a 2x tight-fit multiplier, and binds pool pods with a hard `Gt`/`Lt` affinity on `nvidia.com/gpu.memory` (a GPU Operator auto-label). Placement is deterministic and there are no placement races. The ranges decide which hardware each pool can use:

| Pool model | VRAM range (MiB) | A100 (40960) | L40S (46068) | H100 (80550) |
|---|---|---|---|---|
| Flux dev | Gt 28999, Lt 58000 | ✓ | ✓ | ✗ |
| Qwen Image fp8 | Gt 32255, Lt 64512 | ✓ | ✓ | ✗ |
| Qwen Image bf16 | Gt 45999, Lt 92000 | ✗ | ✓ | ✓ |

The Flux pool peaked at 39,998 MiB on a 40,960 MiB A100, with a ControlNet canny workflow. Base text-to-image was ~33 GiB. Its declared peak (29,000) was wrong, so the range let it onto A100 with 1 GiB of headroom.

### Spot pricing

Approximate us-east-1 spot prices, observed 2026-04-19; check current pricing:

| Instance | Spot $/hr | GPUs | $/GPU/hr |
|---|---|---|---|
| g6e.2xlarge | ~$1.00 | 1 | ~$1.00 |
| g6e.4xlarge | ~$1.50 | 1 | ~$1.50 |
| p4d.24xlarge | ~$7.00 | 8 | ~$0.875 |
| p5.4xlarge | ~$4.33 | 1 | ~$4.33 |

p4d spot was the cheapest per GPU. p5 spot was the expensive one, but besides the L40S it was the only GPU the bf16 pool's VRAM range allowed.

## Proposed Design

### KAI queue quotas

| Queue | Quota | Limit | Queue priority | Rationale |
|---|---|---|---|---|
| `critical` | 4 | -1 | 200 | Guarantee 2 pools x 2 replicas; allow manual burst |
| `standard` | 0 | to decide | 100 | No guarantee. The limit caps spot spend |
| `backfill` | 0 | -1 | 10 | Opportunistic, never preempts |

Queue priority orders over-quota allocation. It is separate from PriorityClass value, which decides pod-level preemption.

### The standard limit is the cost lever

Options, in L40S-spot-hours per hour at the worst-case burst (list-price estimate; one L40S spot node is about 1 unit):

| Limit | Max spot burn | Scenario |
|---|---|---|
| 8 | ~7x | One p4d spot, or 8 L40S |
| 12 | ~12x | p4d + 4 L40S, or p4d + p5 + L40S |
| 16 | ~16x | Full p4d + p5 + 6 L40S |
| -1 | ~20x or more | Every spot group at max |

The budget arithmetic: after the block's share, the rest of the month's budget averaged out to about one L40S spot node running continuously. A sustained burst at limit 12 would burn a day's share in about two hours. But bursts ran 1-2 hours a few times a week, not around the clock, so a moderate limit fit. Our projection for the month came to about half the budget.

### Coherent node-group ceilings

`max_size` on each spot group is the hard ceiling for autoscaler-driven scaling and should agree with the queue limits. Proposed: `gpu-spot` 8 → 6 (24 hours of data showed at most 6 concurrent L40S), `gpu-spot-a100` stays 1, `gpu-spot-h100` stays 2 for bf16 high availability. That gives a spot ceiling of 16 GPUs and a cluster ceiling of 24.

### Per-pool queue override

The platform assigned every pool to `critical`. That blocks running a test pool on `standard` during an evaluation, or giving pools different scaling policies. Proposed: optional per-pool `priorityClass` and `kaiQueue` fields, defaulting to `critical`.

## Decision

Never formally recorded. The draft stayed open on the `standard` limit value.

What shipped the same day (`gitops/platform/kai-queues/queues.yaml`): `critical` quota **10** with limit -1, and `standard` limit **12**. The quota of 4 proposed above would not have worked. Its burst headroom relied on `limit: -1`, and non-preemptible pods never use over-quota capacity. So the quota had to cover 3 pools x 3 replicas plus rollout headroom.

## Questions Left Open

- **Standard limit:** 8, 12, 16 or unlimited. Settled in practice at 12.
- **Flux pool on A100:** keep it there and accept OOM risk on edge-case inputs, raise its declared peak to ~42,000 MiB (which excludes A100 by range), or split canny workflows onto larger GPUs.
- **Number of production pools:** consolidating from three models to one or two would change steady state from 6 GPUs to 2-4.
- **Per-pool priority:** should experimental pools run on `standard` so production can preempt them?

Decided along the way:

- **The A100 block was viable for production pools.** DCGM showed the fp8 pool peaking at 32,796 MiB on A100. Its original declared peak (46,000) was wrong because an agent pulled the bf16 pool's metrics by mistake. With corrected numbers the fp8 pool scheduled onto the reserved A100, which until then had sat idle.
- **The mixed spot model worked**, as the 14-job burst above shows.

## Consequences

- Queue values now come from a model: steady-state replicas times pools, plus rollout surge, for `critical`; a spend ceiling for `standard`. Reactive bumps were the alternative.
- The cost ceiling on bursts sits in two places, the queue limit and the node-group `max_size`. They must be kept consistent by hand.
- Measured VRAM, not declared VRAM, decides whether reserved capacity gets used. A wrong number in one annotation was enough to idle a paid block.

## What Happened Next

Ten days later the capacity this draft was sized for changed under it. H100 spot was unavailable for days and on-demand p5.4xlarge sold out region-wide, so the GPU groups were rebuilt around g6e (L40S) and g7e (RTX PRO 6000, 96 GB): spot groups for overflow, plus two on-demand g7e nodes as the stable tier. The A100 block ended in early May. A second H100 block ran most of May. In June the image-generation pools were set to zero and the cluster went to zero standing GPUs. The queues in `gitops/platform/kai-queues/` still carry the values above. See [the capacity timeline](../timeline.md).
