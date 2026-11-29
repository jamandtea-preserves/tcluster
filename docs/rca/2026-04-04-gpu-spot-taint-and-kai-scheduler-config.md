# RCA: GPU Spot Taint Rollout Cascade and KAI Scheduler Config CR Loss

> **About this write-up.** People and AI coding agents wrote this together, at the time of the incident. Not every claim in it was checked, including claims about how other projects behave, and not every follow-up it proposes was carried out. We publish it to show how we worked with AI to diagnose and run the cluster in early 2026, not as a verified account of root cause.

**Date**: 2026-04-04 through 2026-04-05
**Severity**: Operational — GPU nodes unable to become Ready; KAI Scheduler inoperable
**Status**: Resolved

## Summary

Adding a `NoSchedule` taint to GPU spot nodes triggered a cascade of failures: NVIDIA GPU Operator DaemonSets couldn't schedule on tainted nodes, GPU nodes never became Ready, and a `pulumi refresh` + `up` cycle inadvertently killed a CPU node hosting buildkitd. Separately, the KAI Scheduler was discovered to be non-functional — only its operator pod was running because the required `kai-config` Config CR had been garbage-collected during a prior CRD deletion. Resolving the Config CR issue required reversing an earlier architectural decision to split CRD and Release management.

## Affected Components

| Component | Impact | Duration |
|-----------|--------|----------|
| GPU Operator DaemonSets | Couldn't schedule on tainted GPU nodes | Until the corrected fix merged + next GPU scale-up |
| Kepler DaemonSet | Missing toleration for GPU nodes | Until the Kepler toleration fix merged |
| buildkitd | Stuck Pending after AZ node terminated | ~30 minutes |
| KAI Scheduler | Only operator running, no scheduler/binder/admission/etc. | ~9 days, most likely since the upgrade to v0.13.4 applied on 2026-03-25. The write-up first gave 2026-03-06, but all pods were running on 2026-03-07; a Pulumi refresh on 2026-04-03 found the resources gone |

## Root Causes

### 1. GPU Operator: Wrong Helm values key for DaemonSet tolerations

The GPU Operator chart uses the operator pattern — it deploys a controller that manages DaemonSets via a `ClusterPolicy` CRD. DaemonSet tolerations must go under `daemonsets.tolerations` in Helm values, which maps to the ClusterPolicy spec. A top-level `tolerations` key is silently ignored.

**The first fix** placed tolerations at the top level. This had no effect. **The corrected fix** moved them to `daemonsets.tolerations` and also added NFD worker tolerations under `node-feature-discovery.worker.tolerations`.

**Compounding bug:** The corrected fix also fixed a pre-existing Python dict duplicate key bug — the `operator` key appeared twice in the values dict, and Python silently takes the last one. The first occurrence (containing `defaultRuntime` and `affinity`) was dropped, meaning the operator pod's x86 node affinity was never applied.

### 2. buildkitd: EBS AZ lock + Pulumi state reset

The `pulumi refresh` updated Pulumi's state to reflect the cluster autoscaler's `desiredSize=2` for the cpu-general node group. The subsequent `pulumi up` then reset it to the coded `desiredSize=1`, terminating the us-east-1a node. buildkitd's EBS PVC is AZ-locked to us-east-1a, so the pod couldn't schedule.

The cluster autoscaler couldn't self-heal because it uses the deprecated `failure-domain.beta.kubernetes.io/zone` label for VolumeBinding evaluation, while PVs use `topology.kubernetes.io/zone`.

### 3. KAI Scheduler: Config CR garbage-collected with CRDs

During a prior session (2026-03-06, documented in the Helm chart upgrades RCA), the KAI Scheduler was upgraded from v0.7.13 to v0.12.1. The new version introduced CRDs that Pulumi's Helm provider couldn't handle client-side, so CRDs were extracted into a `ConfigGroup` resource and the Release was deployed with `skip_crds=True`.

This created two problems:
1. The CRD lifecycle was decoupled from the Helm release lifecycle
2. When CRDs were later deleted from the cluster (state drift discovered on 2026-04-04), Kubernetes garbage-collected all CR instances, including the `kai-config` Config CR

The Config CR is created by a Helm **pre-install/pre-upgrade hook**, not a regular template. Recreating the CRDs via `pulumi up` triggered the ConfigGroup but not a Helm upgrade, so the hook never re-ran. The operator sat in a reconciliation loop watching for a Config CR that no longer existed.

## Fixes Applied

### Changes merged 2026-04-04

| Change | Fix | Stack |
|----|-----|-------|
| buildkitd fix | Pin cpu-general to `min_size: 2`, add explicit AZ affinity to buildkitd | cluster-core + gitops |
| First fix | Add gpu-spot toleration to GPU Operator (top-level — incorrect) | cluster-core |
| Kepler fix | Add gpu-spot toleration to Kepler DaemonSet | cluster-platform |
| Corrected fix | Move tolerations to `daemonsets.tolerations`, fix duplicate dict key | cluster-core (supersedes the first fix) |

### 2026-04-05: KAI Scheduler Config CR restoration

- Removed the `ConfigGroup` / `skip_crds=True` split from `tcluster_cluster_gpu.py`
- Let the `Release` resource handle CRDs atomically via the Helm SDK
- Removed 13 ConfigGroup resources from Pulumi state (to avoid cluster CRD deletion)
- `pulumi up` triggered a Helm upgrade, which fired the pre-install hook, recreating `kai-config`
- All 8 KAI Scheduler pods came up within 30 seconds

## Key Architectural Lesson: Release vs Chart for CRDs

The CRD split pattern (ConfigGroup + `skip_crds=True`) was introduced because "Pulumi's Helm provider renders templates client-side before CRDs exist." This is true for the `Chart` (v4) resource, which uses client-side rendering. It is **not true** for `Release`, which delegates to the Helm SDK and handles CRDs atomically — including hooks.

The split was unnecessary for `Release` and actively harmful: it decoupled CRD lifecycle from release lifecycle, preventing hooks from firing on CRD recreation. The repo's Pulumi notes were updated to clarify this distinction (see `docs/pulumi.md`).

## Lessons Learned

### 1. Helm chart value keys can be silently ignored
The GPU Operator chart ignoring top-level `tolerations` produced no error. When a Helm value has no effect, check the chart's values schema — operator-pattern charts often have non-obvious value hierarchies.

### 2. Python dict duplicate keys are silent data loss
`{"operator": {...}, "operator": {...}}` silently drops the first value. Linters don't catch this by default. When Helm values are complex, verify the rendered output or use explicit variable assignment.

### 3. `pulumi refresh` before `pulumi up` resets autoscaler-managed state
If a node group's `desiredSize` is managed by the cluster autoscaler, `pulumi refresh` captures the current value, then `pulumi up` resets it to the coded value. For autoscaler-managed groups, treat `min_size` as the effective floor and don't code a `desired_size` that contradicts the autoscaler's decisions.

### 4. CRD deletion cascades to all CR instances — permanently
When CRDs are deleted, Kubernetes garbage-collects every CR of that kind. Recreating the CRDs does not restore the CRs. Any CRs created by Helm hooks, manual operations, or controllers (not managed by IaC) will be silently lost.

### 5. Prefer `Release` over `Chart` + ConfigGroup for Helm charts with CRDs
The `Release` resource handles CRDs, hooks, and templates as a single atomic operation. The ConfigGroup split is only needed for the `Chart` (v4) resource's client-side rendering limitation.

### 6. EBS volumes are AZ-locked — make the constraint visible
An EBS PVC silently constrains scheduling to one AZ. Without explicit `nodeAffinity`, failures surface as cryptic `VolumeBinding` errors. Always add zone affinity to pods with EBS PVCs so the constraint is visible in the manifest. See `docs/runbooks/buildkitd-ebs-az-constraint.md`.

## Verification

After all fixes:

```bash
# GPU Operator DaemonSets have correct tolerations
kubectl get clusterpolicy -o jsonpath='{.items[0].spec.daemonsets.tolerations}'
# → includes both nvidia.com/gpu and node.jamandtea.net/gpu-spot

# KAI Scheduler fully operational
kubectl get pods -n kai-scheduler
# → 8 pods: operator, scheduler, admission, binder, pod-grouper,
#   podgroup-controller, queue-controller, node-scale-adjuster

# Config CR exists
kubectl get configs.kai.scheduler
# → kai-config

# buildkitd running in us-east-1a
kubectl get pod -n buildkitd -o wide
# → Running on cpu-general node in us-east-1a
```

## Related Files

- `infra/components/tcluster-cluster-gpu/tcluster_cluster_gpu.py` — GPU Operator + KAI Scheduler Pulumi component
- `infra/tcluster-cluster-core/Pulumi.example.yaml` — cpu-general `min_size: 2`
- `gitops/services/buildkitd/base/deployment.yaml` — buildkitd AZ affinity
- `docs/runbooks/buildkitd-ebs-az-constraint.md` — buildkitd EBS constraint runbook
- `docs/rca/2026-03-06-helm-chart-upgrades-stale-images.md` — prior RCA where CRD split was introduced
