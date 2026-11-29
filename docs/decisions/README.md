# Design Decisions

This directory holds tcluster's design documents, written in an RFC/RFD style while the cluster was
in use. Each one records a decision, the options considered, the rationale and the implementation
tasks.

The index is frozen at the June 2026 snapshot. Each doc opens with a status banner saying what was
built, what was designed but not built, and what superseded it. Task lists are kept as they were:
open items were not carried out. Some docs from the original set were left out of the release
because they were specific to applications that ran on the cluster, so the numbering has gaps.

## How to Read These Records

People and AI coding agents wrote these documents together, between January and June 2026, while
the cluster was in use. Read them with three things in mind:

- **Not every claim was checked.** A record may state a price, a benchmark, a version or the
  behaviour of another project as fact when it was an agent's reading at the time. Where we later
  compared a claim with Pulumi or billing records, the result is in [the timeline](../timeline.md).
- **Not every proposal was acted on.** Agents proposed more than we built. The status banner on
  each record says what was implemented; open tasks were not carried out.
- **The decisions are not the point.** We publish these records as an example of how a small team
  worked with AI to design and run a cluster in early 2026: how a question became a written
  proposal, how options were weighed, and how the record was left when plans changed.

Some records were shortened or rewritten for publication; their "Last modified" line says so.

## Document Status

| Status | Meaning |
|---|---|
| Draft | Written up, never decided or executed |
| Accepted | Approved; see the banner for how much was built |
| Implemented | Built; the task markers inside may not have been updated |
| Superseded | Replaced by a later doc; kept as a record of what changed |
| Living | Reference, updated as the system evolved (until the snapshot) |

## Documents

| Doc | Title | Status at snapshot |
|---|---|---|
| 000 | [Template](000-template.md) | N/A |
| 002 | [GPU Workload Management and Scale-to-Zero](002-gpu-workload-management.md) | Superseded by 004 and 005 |
| 003 | [Graviton Migration and CPU Node Right-Sizing](003-graviton-migration.md) | Implemented (data layer not built) |
| 004 | [Inference Service Lifecycle Management](004-inference-service-lifecycle.md) | Implemented (KServe Standard mode) |
| 005 | [Argo Workflows for GPU Lifecycle Management](005-argo-workflows-gpu-lifecycle.md) | Partially implemented; watchdog suspended |
| 006 | [Envoy Gateway as External API Gateway](006-envoy-gateway-external-api-gateway.md) | Implemented (developer docs task not done) |
| 008 | [EFS Model Cache for GPU Inference Workloads](008-efs-model-cache.md) | Implemented (validation and cleanup not done) |
| 009 | [Bifrost and MLflow Deployment](009-bifrost-and-mlflow-deployment.md) | Implemented (LiteLLM migration not completed) |
| 010 | [KAI Scheduler Queue Configuration](010-kai-scheduler-queue-configuration.md) | Superseded by 014 |
| 011 | [GenAI Telemetry Standardization: OTel Semantic Conventions](011-genai-telemetry-standardization.md) | Living (spec status as of 2026-03) |
| 012 | [Inference Service Directory Restructuring](012-inference-service-directory-restructuring.md) | Implemented |
| 013 | [GPU Capacity Strategy: Capacity Blocks Plus Spot Overflow](013-gpu-capacity-strategy.md) | Superseded (capacity blocks expired; see 017) |
| 014 | [Workload Placement, Labels, and Taints](014-workload-placement-labels-taints.md) | Accepted; schema applied, variant restructure not built |
| 017 | [GPU Capacity and Queue Budget Strategy](017-gpu-capacity-queue-budget.md) | Draft, never decided |
| 018 | [Right-Sized SRE for a Team of Two, Learned from a Cost Drawdown](018-right-sized-sre.md) | Draft, not executed |

For how GPU capacity changed over time (all-spot, then capacity blocks, then on-demand and spot at
zero), see [the capacity timeline](../timeline.md).
