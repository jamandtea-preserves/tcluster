# buildkitd EBS AZ Constraint

## The Constraint

The `buildkitd` pod mounts an EBS-backed PVC (`buildkit-cache`, 100Gi gp3) for its build
cache. EBS volumes are locked to a single Availability Zone — this volume is in **us-east-1a**.
The pod therefore must schedule on a node in us-east-1a.

The deployment manifest has an explicit `nodeAffinity` for `topology.kubernetes.io/zone:
us-east-1a` to make this dependency visible. Without it, scheduling failures surface as
cryptic `VolumeBinding` predicate errors rather than a clear zone mismatch.

## Current Mitigation

The `cpu-general` node group is configured with `min_size: 2`, `desired_size: 2` in
`infra/tcluster-cluster-core/Pulumi.example.yaml`. Because the node group spans multiple AZs,
AWS spreads the two nodes across AZs (typically one per AZ), giving high confidence that one
node is always in us-east-1a.

This is **probabilistic, not guaranteed.** AWS could place both nodes in the same AZ under
unusual conditions (capacity pressure, AZ outage recovery, etc.).

## How It Can Break

1. Both cpu-general nodes end up in the same AZ (not us-east-1a).
2. A `pulumi up` resets `desired_size` below 2, the us-east-1a node is terminated, and the
   cluster autoscaler fails to provision a replacement in us-east-1a due to a known bug where
   it evaluates `VolumeBinding` affinity using the deprecated `failure-domain.beta.kubernetes.io/zone`
   label rather than `topology.kubernetes.io/zone`, causing it to incorrectly conclude that
   a scale-up won't help.

**Incident (2026-04-04):** A `pulumi refresh` updated state to reflect the autoscaler-managed
desired=2, then `pulumi up` reset it to the coded desired=1, terminating the us-east-1a node.
buildkitd was pending for ~30 minutes until the fix was applied.

## Recovery

If buildkitd is stuck Pending with a zone or VolumeBinding error:

```bash
# 1. Confirm the PV's AZ
kubectl get pv $(kubectl get pvc buildkit-cache -n buildkitd -o jsonpath='{.spec.volumeName}') \
  -o jsonpath='{.metadata.labels.topology\.kubernetes\.io/zone}'

# 2. Check which AZ the cpu-general nodes are in
kubectl get nodes -l eks.amazonaws.com/nodegroup=tcluster-core-cluster-cpu-general \
  -o custom-columns="NAME:.metadata.name,ZONE:.metadata.labels.topology\.kubernetes\.io/zone"

# 3. If no node in us-east-1a: ensure Pulumi desired_size >= 2 and run pulumi up
pulumi -C infra/tcluster-cluster-core up
```

## Permanent Fix

Migrate the `buildkit-cache` PVC to EFS. EFS is multi-AZ — no AZ pinning required, the pod
can schedule anywhere. The `efs-dynamic` StorageClass already exists in the cluster.

Trade-off: EFS has higher latency for random I/O than EBS. Build cache is mostly large
sequential reads/writes, so the impact is likely acceptable, but should be benchmarked.

Do this migration when the probabilistic mitigation proves unreliable in practice.

## Related Files

- `gitops/services/buildkitd/base/deployment.yaml` — pod spec with `nodeAffinity`
- `gitops/services/buildkitd/base/pvc.yaml` — PVC with `storageClassName: gp3` (on the running cluster it also carried a `volumeName` pin to the cache volume; the published manifest omits it)
- `infra/tcluster-cluster-core/Pulumi.example.yaml` — cpu-general `min_size: 2` with explanation
