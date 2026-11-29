# RCA: KServe Controller Missing from Cluster

> **About this write-up.** People and AI coding agents wrote this together, at the time of the incident. Not every claim in it was checked, including claims about how other projects behave, and not every follow-up it proposes was carried out. We publish it to show how we worked with AI to diagnose and run the cluster in early 2026, not as a verified account of root cause.

**Date**: 2026-02-07
**Severity**: Service outage (inference services unable to deploy)
**Status**: Resolved

## Timeline

- **~21:00 UTC-8** — Committed new `sglang-gemma2-9b` service and renamed `sglang-qwen3-8b` → `sglang-qwen25-7b`. Ran `just inference-up sglang-gemma2-9b` which committed, pushed, and triggered ArgoCD sync.
- **~21:05** — `just inference-status` returned empty output for all sections (later identified as a separate bug: `2>/dev/null` swallowing stderr).
- **~21:10** — Tailscale admin showed both `sglang-gemma2-9b-dev-tcluster` and `sglang-qwen25-7b-dev-tcluster` as Connected. Tailscale Service resources were created successfully.
- **~21:15** — Investigation via kubectl revealed: KServe controller pod missing, webhook service `kserve-webhook-server-service` not found. ArgoCD apps `sglang-gemma2-9b-dev` and `sglang-qwen25-7b-dev` stuck at `OutOfSync` with error: `failed calling webhook "inferenceservice.kserve-webhook-server.defaulter"`.
- **~21:20** — `kubectl get pods -A | grep kserve` returned nothing. KServe CRDs still existed but controller deployment was gone.
- **~21:25** — `pulumi preview` for `tcluster-cluster-platform` showed "92 resources unchanged" — Pulumi state was out of sync with cluster reality.
- **~21:30** — Ran `pulumi refresh --yes` which detected 11 deleted resources (KServe controller, webhook, RBAC, ConfigMaps). Then `pulumi up --yes` recreated all 11 resources. KServe controller pod came up `2/2 Running`.
- **~21:45** — ArgoCD apps still `OutOfSync`. Auto-sync retry limit (3) was exhausted during the webhook outage. Clearing `operationState`, hard-refresh annotations, and new git commits did not unstick the apps.
- **~22:00** — Attempted to delete both ArgoCD Application objects so ApplicationSet would recreate them. Session interrupted during delete finalization (finalizer was blocking on resource cleanup).
- **~22:30 (session 3)** — Found apps still existed with `OutOfSync` / `Running` zombie operation state (stuck for 30+ min). Verified KServe webhook was functional via `kubectl apply --dry-run=server`. The sync operations were hanging indefinitely on InferenceService apply despite the webhook being healthy.
- **~22:35** — Removed finalizers from both apps and deleted them. ApplicationSet recreated both within 30 seconds.
- **~22:36** — Both apps synced successfully. `sglang-qwen25-7b` InferenceService created (Ready, minReplicas: 0). `sglang-gemma2-9b` InferenceService created (Pending GPU node, minReplicas: 1).

## Root Cause

### Primary: KServe controller resources deleted from cluster

The KServe controller deployment, webhook service, RBAC, and ConfigMaps were removed from the cluster at some point after initial deployment (Jan 28). The cause of the deletion is unknown — possibilities include:
- Manual cleanup that accidentally removed KServe resources
- A `pulumi up` that temporarily removed and failed to recreate them
- Namespace or resource garbage collection

> **Afterword (added for publication).** The commit history shows one more candidate the write-up did not consider. An ArgoCD Application listed the `kserve` namespace among its manifests, and a directory rename that evening would have made the ApplicationSet delete that Application, and with it the namespace. This fits the symptoms, but nobody confirmed it at the time, and the cause remains unknown.

KServe CRDs survived (they're cluster-scoped), so the InferenceService API was still registered but non-functional.

### Secondary: Pulumi state drift

Pulumi's state file still showed all 11 KServe resources as present. `pulumi preview` reported "unchanged" — it had no way to detect the drift without an explicit `pulumi refresh`.

### Tertiary: ArgoCD retry exhaustion

ArgoCD's automated sync has a retry limit of 3 with exponential backoff (5s, 10s, 20s). All retries were consumed within ~35 seconds of the first failure. Once exhausted, the app enters a terminal `Failed` state that auto-sync and self-heal will not recover from — even after the underlying issue is fixed.

## Impact

- No InferenceService resources could be created or updated in the cluster
- Both sglang inference services (`gemma2-9b`, `qwen25-7b`) failed to deploy
- Tailscale Services were created (plain k8s Services don't need KServe webhook), giving a false impression of health

## Resolution

1. **Pulumi refresh + up** — Detected and recreated the 11 missing KServe resources (the IaC-correct fix)
2. **ArgoCD app recreation** — Removed finalizers and deleted stuck Applications. ApplicationSet recreated them fresh, and both synced successfully on first attempt

### Why clearing operationState wasn't enough

ArgoCD's auto-sync controller has a reconciliation loop that re-evaluates OutOfSync apps. However, when a sync operation enters a zombie `Running` state (started but never completed/failed), the controller treats it as still in-progress and won't initiate a new sync. Clearing the `operationState` field via patch sometimes triggers re-evaluation, but in this case the controller re-entered the same stuck state. The only reliable recovery was full Application deletion + ApplicationSet recreation.

### Why the sync operations were hanging

The sync operations showed `Running` with "one or more tasks are running" but never completed. ArgoCD controller logs showed successful dry-run applies and Service applies, but the InferenceService apply appeared to hang. This may have been a transient issue with the webhook connection timing out silently, or the ArgoCD controller's sync worker getting into a deadlocked state from the earlier failures. The freshly created apps had no such issues.

## Lessons / Action Items

The unchecked items below were open at archive.

- [ ] (open at archive) **Add KServe health check to `inference-status`** — Include `kubectl get pods -n kserve` or check webhook readiness so controller issues surface immediately
- [ ] (open at archive) **Consider periodic `pulumi refresh`** — State drift is silent. A scheduled or pre-deploy refresh would catch it early
- [ ] (open at archive) **Increase ArgoCD retry limit for inference apps** — 3 retries over 35 seconds is too aggressive for infrastructure dependencies that may take minutes to recover. Consider increasing `limit` or `maxDuration` in the ApplicationSet template
- [ ] (open at archive) **Investigate what deleted KServe resources** — Check CloudTrail, Pulumi audit logs, or kubectl audit logs for the deletion event between Jan 28 and Feb 7

## Secondary Fix: inference-status bug

The `just inference-status` command was silently returning empty output because:
- `kubectl get` prints "No resources found" to **stderr**
- `2>/dev/null` suppressed stderr
- `kubectl` exits 0 even with no results, so the `|| echo "fallback"` never triggered

Fixed by merging stderr into stdout and checking for empty output.

## Secondary Fix: justfile using wrong ESC command

All justfile commands were using `pulumi env run` instead of `esc run` (the standalone ESC CLI). Additionally, `kubectl`/`helm`/`cluster-status` commands were using the `default` ESC environment (AWS-only, no kubeconfig) instead of the `dev` environment (includes kubeconfig). Fixed in the justfile.
