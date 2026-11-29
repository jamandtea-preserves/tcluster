# 013 - GPU Capacity Strategy: Capacity Blocks Plus Spot Overflow

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Superseded
- **Created:** 2026-04-11
- **Last modified:** 2026-06 (rewritten for publication)

> **Snapshot 2026-06.** Implemented: two capacity-block node groups (one H100, one 8x A100) with AZ-pinned launch templates, alongside the spot L40S pool; Cluster Autoscaler kept off the reserved groups. Designed, not built: MIG partitioning of the A100 node, the capacity-block expiry monitor. Superseded by [017](017-gpu-capacity-queue-budget.md) for queue sizing, then by an on-demand g7e layout, then by zero standing GPUs. The full sequence is in [the capacity timeline](../timeline.md).

## Summary

In April 2026 we replaced an all-spot GPU pool with three tiers:

1. **p4d.24xlarge capacity block** (8x A100-40GB): bulk compute, planned as MIG partitions.
2. **p5.4xlarge capacity block** (1x H100-80GB): native FP8 and 80 GB of VRAM for the heaviest workloads.
3. **Spot overflow** (g6e, with g5 and g6 proposed): burst capacity that scales to zero when idle.

The goal was to stop losing work to spot exhaustion and to buy a few weeks of stable capacity while we measured real usage. This record keeps the reasoning, the list prices we compared, and the EKS mechanics of running capacity blocks as managed node groups. The section [What Happened Next](#what-happened-next) covers how it played out.

## Context

### The problem in April 2026

GPU capacity was failing in several ways at once:

- **Spot capacity was exhausted.** AWS could not fill g6e.2xlarge or g6e.4xlarge spot requests. Cluster Autoscaler sat in backoff with `placeholder-cannot-be-fulfilled`.
- **Training was starved.** Four GPU pods were pending: three inference pods at priority 125 and one training pod at priority 50. Even when capacity appeared, inference claimed it first.
- **A GPU node was broken.** One node had `gpu-feature-discovery` in CrashLoopBackOff for 36 hours (430 restarts). It held one of five node slots with zero allocatable GPUs. An always-on SGLang pod on it had restarted 409 times.
- **The autoscaler churned GPU nodes.** `balance-similar-node-groups` was terminating GPU nodes to chase AZ symmetry. We turned it off.
- **VRAM was wasted.** DCGM showed two of four active GPUs using 434 MiB of 45 GiB. Whole L40S GPUs were allocated to pods that needed less than 1 GiB.

More than 12 hours of engineering time had gone into fighting autoscaling instead of training models.

### Root cause

GPU workloads needed reliability, and spot is unreliable by design. The problems compound:

1. Spot capacity is finite and shared with every AWS customer in the region.
2. When spot is unavailable, everything stops. There was no fallback tier.
3. KAI priority queues worked, but a scheduler cannot create GPUs that do not exist.
4. Training, the lowest priority, never schedules while inference is also starved.

### Why not just add more spot instance types?

Adding g5 and g6 to the spot pool helps availability, not reliability. Training jobs ran 2 to 6 hours with no checkpointing, so a spot reclaim mid-run lost all progress. More spot types mean more chances to get a GPU and the same risk of losing it mid-job.

### VRAM requirements

Measured with DCGM on the live cluster (2026-04-11):

| Workload | VRAM used | Notes |
|---|---|---|
| SDXL-class image model, pool pod (idle) | 434 MiB | Model loaded lazily |
| Interactive dev workspace (idle) | 434 MiB | Idle |
| Qwen Image Edit 2511, **bf16** | 39.8 GiB | Nearly fills an L40S (45 GiB) |
| Qwen Image 2512, **fp8** | 27.0 GiB | About 60% of an L40S |

Estimated for inference models (scaled to zero at the time):

| Model | Params | Quant | Est. VRAM | Fits 24GB? | Fits 40GB? | Fits 48GB? |
|---|---|---|---|---|---|---|
| Gemma 2 9B | 9B | FP8 | ~11 GiB | Yes | Yes | Yes |
| Qwen3.5 9B | 9B | FP16 | ~21 GiB | Tight | Yes | Yes |
| DeepSeek R1 14B | 14B | FP16 | ~31 GiB | No | Yes | Yes |
| Mistral Small 24B | 24B | FP8 | ~27 GiB | No | Yes | Yes |
| Qwen3.5 27B | 27B | FP8 | ~30 GiB | No | Yes | Yes |
| Qwen3.5 35B-A3B (MoE) | 35B | FP8 | ~38 GiB | No | Tight/No | Yes |

LoRA training estimates:

| Training target | Base model | LoRA overhead | Est. total | Fits 40GB? |
|---|---|---|---|---|
| SDXL LoRA | ~6 GiB | ~2-4 GiB | ~8-10 GiB | Yes |
| Qwen Image 2512 (FP8) LoRA | ~27 GiB | ~3-6 GiB | ~30-33 GiB | Yes |
| Qwen Image Edit 2511 (BF16) LoRA | ~40 GiB | ~4-8 GiB | ~44-48 GiB | No |

### Three VRAM tiers

| Tier | VRAM range | Workloads | Cheapest option |
|---|---|---|---|
| Light | <16 GiB | SDXL, dev workspaces, Gemma 9B, SDXL LoRA | A10G 24GB |
| Medium | 16-35 GiB | Most LLM inference, Qwen Image FP8, Qwen FP8 LoRA | A100 40/80GB |
| Heavy | 35-48 GiB | Qwen 35B MoE, Qwen Edit bf16, Qwen Edit bf16 LoRA | L40S 48GB |

Most workloads, including every LoRA target except bf16 Qwen Edit, fit in 40 GB. The bf16 image-edit model was the only workload that forced a 48 GB L40S, and it also fits an 80 GB A100 or H100.

### Pricing compared

Spot prices per GPU (us-east-1 spot market, observed 2026-04-11; check current pricing):

| Instance type | GPU | VRAM | Spot $/hr per GPU | Interruption |
|---|---|---|---|---|
| g5.2xlarge | A10G | 24 GB | $0.46-0.51 | Yes |
| g6.2xlarge | L4 | 24 GB | $0.43-0.74 | Yes |
| g6e.2xlarge | L40S | 48 GB | $0.84-1.16 | Yes (5-10%) |
| p4d.24xlarge | 8x A100 | 40 GB | $0.92-1.91 | Yes (kills all 8) |

Capacity block prices, no interruption (us-east-1 list price, 2026-04-11; check current pricing):

| Instance type | GPUs | VRAM/GPU | CB $/hr total | CB $/hr per GPU |
|---|---|---|---|---|
| p5.4xlarge | 1x H100 | 80 GB | $4.33 | $4.33 |
| p4d.24xlarge | 8x A100 | 40 GB | $11.80 | $1.475 |
| p4de.24xlarge | 8x A100 | 80 GB | $14.77 | $1.846 |

Scenarios, relative to the all-spot pool at its typical load (about five L40S spot nodes):

| Scenario | Relative $/hr | GPUs | Reliable? |
|---|---|---|---|
| All spot (about 5x g6e) | 1x | 4-5 | No |
| p4d + p5 capacity blocks | ~3.2x | 9 | Yes |
| p4d + p5 + 2x g6e spot overflow | ~3.6x | 11 | Mostly |

A capacity block is paid for its whole window whether or not anything runs on it.

### Why p4d + p5.4xlarge, not p4de alone

| Factor | p4d + p5.4xlarge | p4de |
|---|---|---|
| Total GPUs | 9 (8+1) | 8 |
| GPUs with 80 GB | 1 (H100) | 8 (A100-80GB) |
| Native FP8 | Yes (H100) | No (A100 runs W8A16) |
| Block availability in us-east-1 | Good for both | Short blocks only (about 5 days at most) |
| MIG resources | ~22 on the p4d | ~23 |

p4de was the better fit on paper and was not available for the length we needed. The single H100 covered the 80 GB and native-FP8 gap, and the p4d covered bulk throughput. p4de had longer blocks in us-west-2, but taking them meant moving the cluster. p5.4xlarge blocks were not offered in us-west-2.

## Decision

1. **One p5.4xlarge capacity block** (1x H100-80GB) for under a week: bf16 image-edit inference, heavy LoRA training, the 35B MoE model, and latency-sensitive FP8. A single whole-GPU node group, no MIG.
2. **One p4d.24xlarge capacity block** (8x A100-40GB) for 21 days: production inference, medium training and dev workspaces, planned as MIG partitions.
3. **Spot overflow** kept, with instance diversity (g5, g6, g6e) proposed. Scale to zero, burst when the blocks are full.
4. **Accept degraded FP8 on A100** (about 25-40% slower than H100 or L40S). Route latency-sensitive FP8 to the H100 and bulk throughput work to the A100s.

Together the two blocks cost about 3x the hourly cost of the all-spot pool. We treated the first three weeks as a trial: measure utilization, then renew, shrink, or go back to spot.

### Capacity blocks as EKS managed node groups

We had run capacity blocks before on an earlier internal cluster, and ported its pattern. An EKS managed node group can target a capacity block through its launch template. The parts that matter, as implemented in `infra/components/tcluster-cluster-eks/tcluster_cluster_eks.py`:

```python
# Launch template targets the reservation and the capacity-block market.
launch_template_args.update({
    "capacity_reservation_specification": {
        "capacity_reservation_target": {
            "capacity_reservation_id": ng_config["capacity_reservation_id"]
        }
    },
    "instance_market_options": {"market_type": "capacity-block"},
})
capacity_type = "CAPACITY_BLOCK"   # node group capacity type, not SPOT or ON_DEMAND

# A block lives in exactly one AZ. Pin placement to it.
launch_template_args["placement"] = {"availability_zone": ng_config["availability_zone"]}
```

- **Subnets must match the block's AZ.** You learn the AZ only after you buy the block. `_get_subnets_for_node_group()` looks up private subnets in the target AZ at deploy time instead of hard-coding subnet IDs. Our H100 block landed in an AZ where the VPC had no subnet, so we added one with a route to an existing NAT gateway.
- **Fixed scaling.** `min_size`, `max_size` and `desired_size` match the reservation size.
- **Keep Cluster Autoscaler off the group.** Skipping the CA discovery tags is not enough, because EKS applies them to managed node groups by default. Set `k8s.io/cluster-autoscaler/enabled=false` explicitly on capacity-block ASGs (see `_tag_asg_for_autoscaler()`). We learned this the hard way; see below.
- **Name node groups with the date** (`gpu-a100-<yyyymmdd>`) so expiry is visible and rotation is a new group, not an edit.
- **Plan rotation in advance.** A block cannot be extended. Keep the old group until the new one is validated.

Finding and buying a block, for reference:

```bash
aws ec2 describe-capacity-block-offerings \
  --instance-type p4d.24xlarge --capacity-duration-hours 336 --region us-east-1
aws ec2 purchase-capacity-block \
  --capacity-block-offering-id <offering-id> --instance-platform Linux/UNIX
```

### MIG vs KAI gpuSharing

Reading the KAI Scheduler source confirmed these are independent mechanisms:

| Mechanism | Type | Isolation | Resource name | KAI config |
|---|---|---|---|---|
| MIG | Hardware | Full | `nvidia.com/mig-Xg.Ygb` | Node labels (`kai.scheduler.io/mig-strategy`) |
| gpuSharing | Software | None | Annotations (`gpu-fraction`) | Helm `gpuSharing: True` |

A GPU is either in MIG mode or not; the two cannot be mixed on one GPU. KAI detects MIG through node allocatable resources and the `node-role.kubernetes.io/mig-enabled` label, supports `none`, `single` and `mixed` strategies, and its bin-packing works on MIG resources.

The plan for the A100-40GB node was mixed profiles: two GPUs as 7x `1g.5gb` (14 light slices), two as 2x `3g.20gb` (4 medium), and four whole `7g.40gb` (4 full), for 22 schedulable resources from 8 GPUs. Four full GPUs rather than three, because FP8 models on A100 need 10-20% more VRAM (below), which pushes Qwen3.5 27B FP8 to ~33-36 GiB and Qwen Image 2512 FP8 to ~30-32 GiB. Pods would request slices as ordinary extended resources, for example `nvidia.com/mig-1g.5gb: "1"`.

### FP8 on A100, and what the model cache does

Moving from L40S (Ada, SM89) to A100 (Ampere, SM80):

- **A100 has no native FP8 tensor cores.** FP8 checkpoints run through the Marlin W8A16 kernel, which dequantizes to FP16 at runtime: about 25-40% slower than native FP8.
- **VRAM rises about 10-20%** for FP8 models because activations are FP16. A model using 27 GiB on L40S uses ~30-32 GiB on A100.
- **Compiled kernel caches are architecture-specific.** FlashInfer JIT, `torch.compile` and vLLM compilation caches must be cleared when the GPU architecture changes. Expect 10+ minutes of recompilation on the first load.
- **Weights are portable.** safetensors and GGUF files on the shared EFS model cache ([008](008-efs-model-cache.md)) needed no re-download.

### Rollback plan

1. Keep the spot node group. It is the working model.
2. Do not delete it until the blocks are validated.
3. A block expires on its own at the end of its window.
4. Queue and priority changes are independent of the hardware tier.

## Consequences

- We paid for reserved capacity whether or not it was used. That made utilization the metric to watch, not the bill.
- Reserved and spot capacity now needed a placement rule. The first version added a `gpu-reserved` taint; design [014](014-workload-placement-labels-taints.md) replaced it within two days with a `preemptible` taint on spot and no reserved-specific taint (every GPU node group, reserved or spot, keeps `nvidia.com/gpu`).
- Capacity planning became a calendar problem. Each block has an AZ, a size, and an end date, and none of them can change.

## What Happened Next

- **MIG was never configured.** The A100 node ran as eight whole GPUs. Measured VRAM showed the light tier was mostly idle pods, and the workloads that mattered needed whole 40 GB GPUs once FP8 inflation was counted.
- **The H100 block ended after under a week and was not renewed.** Queue sizing moved to [017](017-gpu-capacity-queue-budget.md).
- **The reserved A100 sat idle while work ran on spot.** Two causes. EKS had applied CA discovery tags to the capacity-block ASG, so the autoscaler scaled it down. And the image-generation pools carried VRAM annotations taken from bf16 measurements by mistake, so their affinity excluded the 40 GB A100. We fixed both: an explicit `enabled=false` tag, and corrected annotations.
- **H100 disappeared.** In late April, H100 spot was unavailable for days and on-demand p5.4xlarge sold out region-wide (2026-04-29). We moved the 96 GB tier to on-demand g7e (RTX PRO 6000). In early May a second block of three single-H100 instances ran for about three weeks. When it ended in late May, H100 was again sold out region-wide. The node group stayed in the stack until the next Pulumi update, on 2026-06-19, removed it.
- **By late June the cluster ran zero standing GPUs.** GPU was about 63% of spend, and draining it was the lever that mattered. See [the capacity timeline](../timeline.md) and [LESSONS](../LESSONS.md).

What held up: the VRAM tiering, the "spot types add availability, not reliability" argument, and the capacity-block node group mechanics. What did not: the assumption that reserved capacity would be cheap to keep fed, and the assumption that a given GPU type would be there when the block ran out.
