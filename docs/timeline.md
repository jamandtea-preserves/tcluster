# GPU Capacity, January to June 2026

Here's an example of how we managed GPU capacity in one tcluster over six months.

This tcluster instance was dedicated to working on an AI-native game project with a client that required both text and art generation. We would spike usage for LoRA training, development, and keep some GPUs and models available for a staging environment for playtests with our client. This meant a mixed use GPU cluster.

In the past, most of the time we used a single p4d server with eight A100s, and our goal was to use those A100s well. However, in this case, we often didn't need that many GPUs consistently and we wanted to keep work within a certain budget. We were also testing to find the right match between GPU cost and performance for our particular use case. A further complicating factor was GPU availability. We had traditionally heavily relied on AWS's capacity block reservation system to ensure GPU availability at a reasonable price. During this period, we often found we could not get reservations when we wanted them, requiring us to juggle many other GPU types.

More detail is in the decision records ([013](decisions/013-gpu-capacity-strategy.md), [014](decisions/014-workload-placement-labels-taints.md), [017](decisions/017-gpu-capacity-queue-budget.md)), which each describe the design of their moment. This page is the sequence.

## What We Were Trying to Do

We had three aims, and we did not always meet them:

- **Let the cluster manage GPUs itself, to a degree.** Node groups sat at a floor of zero and the autoscaler added a node when a pod needed one.
- **Match the GPU to what the model needed.** Workloads asked for a VRAM range, so a 48 GB model did not have to hold an 80 GB card.
- **Use GPUs better over time.** Each change below was an attempt at that with what we could get at the time.

The table shows where it fell short. A reserved A100 node sat idle, for at least two days in April, before the autoscaler and placement rules were fixed. In May we paid for a block of H100s and ran about seven other GPU nodes beside it. From late May, groups with a floor of zero ran eight nodes around the clock for almost four weeks, because pools that never scaled down kept asking for them. A ninth GPU instance ran beside them outside the cluster.

## The Picture

![Two stacked column charts sharing a time axis, January to June 2026. The first shows nodes per day by type: CPU nodes, L40S, RTX PRO 6000, A100 and H100. The second shows EC2 instance cost per day for the same types. GPU nodes stop on June 18.](images/gpu-timeline.svg)

The table below gives the same sequence in words, with the reasons.

## The Table

The table draws on three sources:

- **Configured** comes from the Pulumi update history of the cluster stack: what was applied, and when.
- **What ran** comes from AWS billing: instance hours per day by type, in UTC, for the whole account. A "node" here is 24 instance hours in a day. Billing cannot show shortfalls within a day.
- **What changed and why** comes from commit messages and decision records written at the time. We have not checked those against other records.

GPU types: g6e is one L40S (48 GB); g7e is one RTX PRO 6000 (96 GB); p4d.24xlarge is eight A100s (40 GB each); p5.4xlarge is one H100 (80 GB).

| Period | Configured | What ran | What changed and why |
|---|---|---|---|
| Jan 25 to Feb 7 | `gpu-spot`: g6e.2xlarge/4xlarge, spot, 0-4 | One L40S node for a few hours a day on Jan 27 to 30; otherwise none | Cluster built in us-west-2 on Jan 25, rebuilt on Jan 26, and rebuilt in us-east-1 on Jan 28 for Bedrock model availability. Dev inference scaled from zero |
| Feb 8 to Mar 22 | `gpu-spot`, raised to 0-8 on Mar 5 | One L40S node almost continuously from Feb 8 to Mar 10; none from Mar 11 to 22 | More models served. The Feb 8 to Mar 10 node was one model left running |
| Mar 23 to Apr 10 | `gpu-spot` 0-8; spot nodes tainted on Apr 4 | Two L40S nodes, growing to five by Apr 8 | KAI queues introduced on Mar 25 ([010](decisions/010-kai-scheduler-queue-configuration.md)). The autoscaler was throttled on Mar 26 after it launched 3-4 nodes for one pending pod. Training jobs waited on spot capacity; more than 12 hours of one engineer's time went to autoscaling problems. A bump to 0-10 for weekend training was committed on Apr 11 |
| Apr 11 to 17 | H100 capacity block (1x p5.4xlarge); A100 capacity block (1x p4d.24xlarge) from Apr 12; `gpu-spot` 0-10. The blocks joined the cluster through Pulumi on Apr 13 | One H100 and eight A100s reserved. Five L40S nodes until Apr 13, then none on Apr 14 to 16 | Reserved capacity chosen for reliability ([013](decisions/013-gpu-capacity-strategy.md)) |
| Apr 17 to 29 | A100 block; `gpu-spot` 0-8; from Apr 19, `gpu-spot-a100` (p4d, 0-1) and `gpu-spot-h100` (p5, 0-2) | Eight A100s reserved. Two to four L40S nodes. One spot H100 node on Apr 19 to 23. Spot A100 ran for about two hours | The H100 block ended and was not renewed. The A100 node sat idle until autoscaler tags and VRAM annotations were fixed on Apr 19. Spot groups for A100 and H100 added for training bursts ([017](decisions/017-gpu-capacity-queue-budget.md)) |
| Apr 29 to May 3 | A100 block; `gpu-demand-g7e` (on-demand, 2 nodes); `gpu-spot-g7e` (0-3); `gpu-spot-g6e` (0-5); `gpu-demand-g6e` (0-1). An on-demand H100 group existed for about three hours on Apr 29 | Eight A100s reserved until May 3. About four RTX PRO 6000 nodes. No L40S | Our notes say spot H100 had been unavailable for days and on-demand p5.4xlarge was sold out in the region. g7e took over the 96 GB tier. Spot groups got pre-set `nvidia.com/gpu.memory` labels so the autoscaler would scale them |
| May 2 to 23 | H100 capacity block (3x p5.4xlarge, joined May 3; one slot used outside the cluster from May 5); g6e and g7e groups at floor 0 | Three H100s reserved. Beside them, four to five L40S nodes from May 8 and two to three RTX PRO 6000 nodes throughout | The A100 block ended. Capacity-block node groups tagged so the autoscaler leaves them alone |
| May 23 to Jun 18 | `gpu-demand-g6e`, `gpu-spot-g6e`, `gpu-demand-g7e`, `gpu-spot-g7e`, all floor 0. No Pulumi update between May 5 and Jun 19 | About nine nodes around the clock: four L40S and five RTX PRO 6000. One of the RTX PRO 6000s was a standalone test instance outside the cluster, launched for about three days, that ran 26. One more H100 was reserved on May 24 to 26, outside Pulumi | The H100 block ended; our notes say on-demand H100 was sold out again. Always-on image-generation pools kept the autoscaler from scaling down |
| Jun 18 to Oct 14 | Same four groups, floor 0; `gpu-spot-g7e` pinned to the zones that offer g7e | None | Image-generation pools set to zero, and the autoscaler drained the GPU nodes. The cluster stayed up without GPUs until it was destroyed on Oct 14 |

## What It Cost

These are monthly AWS bills for the whole account, which also held resources that had nothing to do with this cluster.

| Month | Bill | GPU share |
|---|---|---|
| January | about $4.3k | |
| February | about $4.9k | |
| March | about $5.7k | |
| April | about $23.1k | about 70% |
| May | about $15.3k | about 63% |
| June | about $12.1k | about 66% |
| July | about $1.6k | none |

"GPU share" is GPU instances plus capacity block fees. Capacity blocks are billed when bought, so April's bill includes about $13k of block fees, among them the fee for the three H100s used in May. April therefore overstates, and May understates, what each month used.

July was the first full month with no GPU nodes. The drop from June was mostly the GPU nodes. Some of it came from retiring older resources elsewhere in the account. Right-sizing the CPU nodes saved nothing ([LESSONS](LESSONS.md#cost-and-right-sizing)).

## What Drove Each Change

Most changes in the table followed from one of three things: a GPU type we wanted was not available, as a block, on spot or on demand; a capacity block ended (blocks cannot be extended); or cost. As far as we recorded, none came from a workload changing its requirements. The design was that workloads ask for a VRAM range and a queue ([014](decisions/014-workload-placement-labels-taints.md)), not an instance type, so that a capacity swap is a change to node-group config and not to workloads. That held only partly. Only the image-generation platform placed work by VRAM, and some swaps still needed changes to it or to model manifests ([LESSONS](LESSONS.md#gpu-capacity)). The full list of lessons is in [LESSONS.md](LESSONS.md).
