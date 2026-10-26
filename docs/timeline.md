# GPU Capacity, January to June 2026

How the cluster's GPU node groups changed over six months, and why. The decision records ([013](decisions/013-gpu-capacity-strategy.md), [014](decisions/014-workload-placement-labels-taints.md), [017](decisions/017-gpu-capacity-queue-budget.md)) each describe the design of their moment. This page is the sequence, reconciled against the node-group history in `infra/tcluster-cluster-core/Pulumi.example.yaml` (from the live `Pulumi.dev.yaml`).

## The Table

"Relative cost" is the standing GPU run-rate at list price. **1x is the all-spot pool at its typical busy load**: about five L40S spot nodes, roughly $5/hr at us-east-1 spot prices in April 2026. Spot and on-demand groups at a floor of 0 cost nothing while idle. A capacity block costs its full rate for its whole window, used or not.

| Period | GPU node groups | Why | Relative cost |
|---|---|---|---|
| Late Jan | `gpu-spot`: g6e.2xlarge/4xlarge (L40S 48 GB), spot, 0-4 | Cluster built. Dev inference scales from zero; spot is cheap | 0 idle; up to ~0.8x busy |
| Feb to Mar | `gpu-spot` raised to 0-8 | More models served. Autoscaler throttled after it launched 3-4 nodes for one pending pod. KAI queues introduced ([010](decisions/010-kai-scheduler-queue-configuration.md)) | 0 idle; up to ~1.6x at max |
| Early Apr | `gpu-spot` 0-8 (briefly 10 for weekend training); spot nodes tainted | Spot exhausted for g6e. Training starved; about 1.5 days of engineering time lost to autoscaling | ~1x when capacity existed, often none |
| Mid Apr (about 6 days) | H100 capacity block (1x p5.4xlarge); A100 capacity block (1x p4d.24xlarge, 8 GPUs); `gpu-spot` | Reliability over price ([013](decisions/013-gpu-capacity-strategy.md)). 9 reserved GPUs. The A100 sat idle for much of this window while work ran on spot, until autoscaler tags and VRAM annotations were fixed | ~3.2x standing, plus spot |
| Late Apr (12 days) | A100 block; `gpu-spot` 0-8; `gpu-spot-a100` (p4d spot, 0-1); `gpu-spot-h100` (p5 spot, 0-2) | H100 block ended, not renewed. Spot diversity added for training bursts ([017](decisions/017-gpu-capacity-queue-budget.md)) | ~2.4x standing; a 14-job training burst added ~3x for its duration |
| Apr 29 to early May | A100 block; `gpu-demand-g7e` (RTX PRO 6000 96 GB, on-demand, 2 nodes); `gpu-spot-g7e` (0-3); `gpu-spot-g6e` (0-5); `gpu-demand-g6e` (0) | H100 spot unavailable for days, then on-demand p5.4xlarge sold out region-wide (2026-04-29). g7e replaced H100 for the 96 GB tier. Spot groups got pre-set `nvidia.com/gpu.memory` labels so the autoscaler would scale them | ~3.7x standing |
| May (about 3 weeks) | H100 capacity block (3x p5.4xlarge; one slot later used as a standalone instance outside the cluster); g6e and g7e groups at floor 0 | A100 block ended. Rotated to a block of H100s. Capacity-block ASGs tagged `enabled=false` so the autoscaler leaves them alone | ~2.6x standing |
| Late May to mid Jun | `gpu-demand-g6e`, `gpu-spot-g6e`, `gpu-demand-g7e`, `gpu-spot-g7e`, all floor 0 in config | H100 block ended; on-demand H100 sold out region-wide again. `gpu-spot-g7e` pinned to the two AZs that offer g7e | Config floor 0, but always-on image-generation pools kept the autoscaler at about 7-8 GPU nodes: ~2-3x, estimated from the June bill |
| Jun 18 onward | Same four groups, floor 0, nothing running | Image-generation pools set to zero; the autoscaler drained every GPU node in about 10 minutes. Inference scales from zero only after a commit | 0 idle |

## How the Spend Moved

Account-level, April's bill was about 1.5 times May's. May was about **$15k/mo**, and GPU was about **63%** of it. June came in at roughly 0.8 times May, because the drain happened on the 18th. July, the first full month after the drain, ran at about **$1.5k/mo**: about a 90% reduction. About 70% of the reduction was standing GPU. Most of the rest, about a quarter, came from retiring older resources elsewhere in the account that had nothing to do with this cluster. Right-sizing the CPU nodes saved nothing ([LESSONS](LESSONS.md#cost-and-right-sizing)).

## What the Older Docs Get Wrong

Earlier versions of this repo's README and agent guide, and design 013, describe a three-tier H100 / A100 / L40S pool as the current architecture. That layout existed for about six days in mid-April. The A100 block lasted three weeks, and an all-H100 block ran for most of May. Design 014's "9-GPU reserved footprint" is the mid-April state; its quotas were sized for it. Design 017's node-group topology (`gpu-spot-a100`, `gpu-spot-h100`) lasted ten days. The guides in `docs/guides/` predate all of this and describe the January all-spot pool.

At the archive snapshot, `Pulumi.example.yaml` holds two always-on CPU groups (`arm-platform`, `cpu-general`) and four GPU groups (`gpu-demand-g6e`, `gpu-spot-g6e`, `gpu-demand-g7e`, `gpu-spot-g7e`), all GPU groups at desired 0. Spot groups carry the `node.jamandtea.net/preemptible` taint from [014](decisions/014-workload-placement-labels-taints.md); every GPU group carries `nvidia.com/gpu`.

Config and reality also disagreed during the period, and the table follows reality where we know it:

- **The on-demand groups' floor of 0 was not their size.** The autoscaler owns `desired_size` for those groups. While the image-generation pools held minimum replicas, it ran them at 1 each.
- **Merged was not deployed.** The removal of the May H100 group (merged in late May) and the g7e AZ pin (merged two days later) reached the live stack only on 2026-06-19, in the same deploy as a CPU right-size. Until then, the failure the AZ pin fixed could recur: about a third of g7e spot launches had failed with `InvalidFleetConfiguration` in the AZ that does not offer g7e.

## What Drove Each Change

Every change in the table was forced by one of three things: a GPU type was unavailable (spot exhaustion in April; H100 sold out in late April and again in late May); a capacity block ended (blocks cannot be extended); or cost. None came from a workload changing its requirements. Workloads asked for a VRAM range and a queue ([014](decisions/014-workload-placement-labels-taints.md)), not an instance type. So each capacity swap was a change to node-group config, not to workloads. That property is the main thing this period taught us to keep. The full list of lessons is in [LESSONS.md](LESSONS.md).
