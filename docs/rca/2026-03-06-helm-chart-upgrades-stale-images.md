# RCA: Helm Chart Version Upgrades Don't Update Running Pod Images

> **About this write-up.** People and AI coding agents wrote this together, at the time of the incident. Not every claim in it was checked, including claims about how other projects behave, and not every follow-up it proposes was carried out. We publish it to show how we worked with AI to diagnose and run the cluster in early 2026, not as a verified account of root cause.

**Date**: 2026-03-06
**Severity**: Operational — upgrades appear successful but pods run old versions
**Status**: Resolved

## Summary

Upgrading Helm chart versions via Pulumi successfully updated the Helm release metadata but did not change the running container images for 3 of 9 upgraded charts. Pods continued running old images indefinitely with no indication of a problem.

## Affected Components

| Component | Chart Upgrade | Expected Image | Actual Image (post-upgrade) | Fixed? |
|-----------|--------------|----------------|----------------------------|--------|
| Cluster Autoscaler | 9.37.0 → 9.56.0 | v1.35.0 | v1.30.0 | **Resolved** — explicit image.tag |
| KEDA | 2.16.1 → 2.19.0 | 2.19.0 | 2.16.1 | **Resolved** — explicit image.tag |
| Tailscale Operator | 1.86.5 → 1.94.2 | v1.94.2 | `stable` (floating) | **Resolved** — pinned to v1.94.2 |

Components that did upgrade correctly: Cert-Manager, External DNS, Envoy Gateway, Prometheus, KAI Scheduler (fresh install with new CRDs).

## Root Cause

**Helm's three-way merge preserves previously-rendered values across chart upgrades.**

When a Helm chart uses `{{ .Chart.AppVersion }}` as the default image tag (common pattern), the first install resolves this to a concrete value (e.g., `v1.30.0`) and stores it in the release's computed values. On subsequent `helm upgrade` with a new chart version (new `appVersion`), Helm's three-way merge sees that the rendered deployment spec hasn't changed from the user's perspective — the user never explicitly set `image.tag` — but the stored release values already have the old concrete tag. Helm preserves it.

The result: `pulumi up` succeeds, the Helm release shows the new chart version, but the deployment spec (and therefore the pods) remain unchanged.

**Tailscale had a compounding issue:** the image tag was explicitly set to `"stable"` (a floating tag) in our Pulumi component, which meant chart upgrades would never change it regardless.

## Why This Is Insidious

1. **No errors** — Pulumi reports success, Helm release version is correct
2. **No drift detection** — `helm list` shows the right chart version; you'd have to check `kubectl get deployment -o jsonpath` to see the actual image
3. **Rollout restart doesn't help** — `kubectl rollout restart` recreates pods from the same deployment spec with the same old image
4. **Affects any chart using `appVersion` for image tags** — this is the majority of Helm charts

## Fix Applied

Explicitly set `image.tag` in Pulumi Helm values for all affected components:

```python
# Before (relies on chart default / appVersion)
values={
    "autoDiscovery": { ... },
}

# After (explicit image tag)
values={
    "image": {
        "tag": "v1.35.0",
    },
    "autoDiscovery": { ... },
}
```

This forces a deployment spec change on upgrade, triggering a pod rollout.

## Additional Issue: KAI Scheduler CRD Installation

KAI Scheduler v0.12.1 introduced new CRDs (`SchedulingShard`, `Topology`, `Config`) not present in v0.7.13. Pulumi's Helm provider renders templates client-side and fails if CRDs don't exist in the API server yet.

**Error:** `resource mapping not found for name: "default" namespace: "" from "": no matches for kind "SchedulingShard" in version "kai.scheduler/v1"`

**Fix:** Extract CRDs via `helm show crds`, install them as a separate Pulumi `ConfigGroup` resource, then deploy the Helm release with `skip_crds=True` and `depends_on=[kai_crds]`. (Superseded: see the [2026-04-04 write-up](2026-04-04-gpu-spot-taint-and-kai-scheduler-config.md).)

## Additional Issue: Argo Workflows S3 Template Bug

Argo Workflows chart template unconditionally accesses `.Values.artifactRepository.s3.accessKeySecret.key` even when `useSDKCreds: True` (IRSA). This is a chart template bug — the nil pointer causes a template rendering failure.

**Fix:** Provide placeholder `accessKeySecret` and `secretKeySecret` values that satisfy the template but are never used at runtime because `useSDKCreds` takes precedence.

## Lessons Learned

### 1. Chart version ≠ running version
Bumping a Helm chart version does not guarantee pods are running the new application version. Always verify actual images after upgrades.

### 2. Always pin image tags explicitly in Helm values
Don't rely on `appVersion` defaults — Helm's three-way merge makes them unreliable across upgrades. Set `image.tag` explicitly so chart upgrades produce deployment spec changes.

### 3. Verification must check images, not just pod status
`kubectl get pods` showing `Running` after an upgrade means nothing about version currency. Check `kubectl get deployment -o jsonpath='{.spec.template.spec.containers[0].image}'`.

### 4. CRDs need special handling in Pulumi
When upgrading Helm charts that introduce new CRDs, use the `ConfigGroup` + `skip_crds` + `depends_on` pattern to ensure CRDs are registered before templates reference them. (Superseded: see the [2026-04-04 write-up](2026-04-04-gpu-spot-taint-and-kai-scheduler-config.md).)

### 5. Floating tags are invisible version drift
Tailscale's `"stable"` tag masked the actual version. A floating tag in Helm values means you can never tell what's running without inspecting the cluster.

## Verification Checklist (Post-Upgrade)

Run after every Helm chart upgrade batch:

```bash
# For each upgraded component, verify the actual running image:
esc run your-org/tcluster/dev -- kubectl get deployment <name> -n <ns> \
  -o jsonpath='{.spec.template.spec.containers[0].image}'

# Compare against expected version from chart appVersion:
helm show chart <repo>/<chart> --version <version> | grep appVersion
```

## Timeline

- **~14:00** — Committed version bumps for 9 Helm charts across 8 files
- **~14:10** — `pulumi up` on tcluster-cluster-core failed: KAI Scheduler CRD missing
- **~14:15** — Fixed with ConfigGroup CRD pre-installation pattern
- **~14:20** — `pulumi up` on tcluster-cluster-platform failed: Argo Workflows S3 nil pointer
- **~14:25** — Fixed with placeholder secret refs
- **~14:30** — Both `pulumi up` succeeded
- **~14:35** — Health check: discovered GPU Operator, Cluster Autoscaler, KEDA, Tailscale pods unchanged (38d old)
- **~14:40** — Investigated: confirmed deployment specs still reference old image tags
- **~14:45** — Attempted `kubectl rollout restart` — pods restart but same old image (deployment spec unchanged)
- **~14:50** — Root cause identified: Helm three-way merge preserving stale appVersion tags
- **~14:55** — Fix: explicitly set image.tag in Pulumi values for Cluster Autoscaler, KEDA, Tailscale
- **~15:00** — Second round of `pulumi up` on both stacks
- **~15:10** — Verified all 9 components running correct images. Cluster healthy.

## Final Verification

All components confirmed running target versions:

| Component | Running Image | Pod Age | Status |
|-----------|--------------|---------|--------|
| GPU Operator | `nvcr.io/nvidia/gpu-operator:v25.10.1` | 38d (was already correct) | OK |
| KAI Scheduler | v0.12.1 (8 pods) | ~30m | OK |
| Cluster Autoscaler | `registry.k8s.io/autoscaling/cluster-autoscaler:v1.35.0` | ~4m | OK |
| Cert-Manager | v1.19.4 (3 pods) | ~20m | OK |
| Tailscale Operator | `tailscale/k8s-operator:v1.94.2` | ~3m | OK |
| Envoy Gateway | v1.7.0 (2 pods) | ~20m | OK |
| KEDA | `ghcr.io/kedacore/keda:2.19.0` (3 pods) | ~3m | OK |
| External DNS | 1.20.0 | ~20m | OK |
| Prometheus | 28.13.0 | ~20m | OK |

TLS certificates: `True`. Gateway: `True`. Nodes: 3x `Ready`.

---

## Batch 3 Follow-Up (2026-03-07): Major Version Upgrades

### Additional Issues Discovered

#### External Secrets v1beta1 → v1 API Migration Breaks ArgoCD Sync

**Problem:** External Secrets 2.0.1 drops the `v1beta1` served API version entirely. After upgrading the chart via Pulumi, ArgoCD could no longer sync any app containing ExternalSecret resources — the gitops manifests in `main` still referenced `v1beta1`, and ArgoCD's sync attempts failed with:

> The Kubernetes API could not find version "v1beta1" of external-secrets.io/ExternalSecret. Version "v1" of external-secrets.io/ExternalSecret is installed on the destination cluster.

**Root cause:** The Pulumi chart upgrade and the gitops manifest migration were on a feature branch, not yet merged to `main`. Pulumi upgraded the CRDs (removing `v1beta1` as a served version) before the `v1` manifests landed on the branch ArgoCD targets.

**Compounding factor:** ArgoCD's auto-sync retry limit (3 attempts with backoff) was exhausted during the window between Pulumi upgrade and PR merge. Once exhausted, auto-sync stops retrying even after the fix lands. Required manual intervention:
1. Clear `/status/operationState` on each affected Application
2. Hard refresh (`argocd.argoproj.io/refresh: hard` annotation) to re-fetch git
3. Restart `repo-server` to clear git cache (one app remained stuck after refresh)

**Fix:** Delete the existing ExternalSecret resources (the underlying Secrets persist independently), merge the `v1` manifests to `main`, then let ArgoCD recreate them.

**Lesson:** When upgrading a CRD that drops an API version, the gitops manifest changes must land on the target branch **before or simultaneously with** the Pulumi chart upgrade. Sequencing matters — upgrade the chart before the manifests are available and you get a window of broken syncs.

#### ALB Controller Removal — Cancelled

**Problem:** Initial analysis concluded AWS Load Balancer Controller was unused (zero Ingress resources, everything uses HTTPRoutes). This missed that Envoy Gateway's LoadBalancer service uses `service.beta.kubernetes.io/aws-load-balancer-type: external` — an annotation that specifically delegates LB management to the AWS LB Controller, not the in-tree cloud controller.

**Impact:** Removing the controller didn't immediately break anything (existing LBs persist), but left the internet-facing ELB unmanaged. Any future reconciliation (service spec changes, node group changes) would fail silently.

**Fix:** Re-enabled immediately after discovering the dependency. The LB was never disrupted.

**Lesson:** Before removing infrastructure components, grep not just for direct consumers (Ingress, TargetGroupBinding) but also for **annotation-based integrations**. The AWS LB Controller's influence is expressed through service annotations, not CRDs.

#### ArgoCD CRD Adoption — argocdextensions.argoproj.io Not Found

**Problem:** The upgrade runbook included `argocdextensions.argoproj.io` in the CRD adoption loop, but this CRD was never installed in the cluster.

**Impact:** None — the `kubectl label/annotate` commands returned NotFound errors but the loop continued for the other 3 CRDs. The chart 9.x creates this CRD as a new template-managed resource.

**Lesson:** Minor — validate CRD existence before adoption, or ignore NotFound errors in the loop.

### Updated Lessons Learned

#### 6. CRD API version drops require coordinated deployment
When a Helm chart upgrade removes a served CRD API version (e.g., `v1beta1` dropped in External Secrets 2.0.1), all gitops manifests referencing the old version must be updated **on the target branch** before or simultaneously with the chart upgrade. Otherwise ArgoCD enters a broken sync state that requires manual intervention to recover from.

#### 7. ArgoCD sync failure recovery requires multiple steps
A failed sync that exhausts the retry limit won't auto-recover even after the underlying issue is fixed. Recovery requires: (1) clear `/status/operationState`, (2) hard refresh annotation, and potentially (3) restart `repo-server` to clear git cache.

#### 8. Annotation-based integrations are invisible dependencies
Components like AWS Load Balancer Controller operate through service annotations, not CRDs or direct resource references. A search for "who uses this controller?" must include annotation patterns, not just API resources.

### Batch 3 Final Verification

| Component | Chart Version | App Version | Status |
|-----------|--------------|-------------|--------|
| Prometheus Operator CRDs | 27.0.0 | v0.89.0 | OK |
| External Secrets | 2.0.1 | v2.0.1 | OK — all 10 ExternalSecrets SecretSynced |
| Argo CD | 9.4.7 | v3.3.2 | OK — `quay.io/argoproj/argocd:v3.3.2` |
| AWS LB Controller | (unchanged) | (unchanged) | Kept — required for Envoy Gateway LB |

All 25 ArgoCD apps Synced. Gateway Programmed. TLS certs Ready. ClusterSecretStores Valid.
