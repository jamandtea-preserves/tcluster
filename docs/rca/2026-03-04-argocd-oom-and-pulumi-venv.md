# RCA: ArgoCD Controller OOMKilled + Pulumi Python venv Missing Dependencies

> **About this write-up.** People and AI coding agents wrote this together, at the time of the incident. Not every claim in it was checked, including claims about how other projects behave, and not every follow-up it proposes was carried out. We publish it to show how we worked with AI to diagnose and run the cluster in early 2026, not as a verified account of root cause.

**Date**: 2026-03-04
**Severity**: Service degradation (ArgoCD unable to sync, new model endpoints stuck)
**Status**: Resolved

## Summary

After merging a change that added 6 new inference model endpoints (3 SGLang, 3 vLLM), the ArgoCD application controller began OOMing. The controller's 512Mi memory limit was insufficient for reconciling 16 apps (up from ~8). This prevented the `vllm` ClusterServingRuntime from being created, blocking all 3 vLLM InferenceServices.

Separately, attempting to deploy the fix via `pulumi up` on `tcluster-cluster-gitops` failed with `ModuleNotFoundError: No module named 'pulumi'` because the `pyproject.toml` had empty dependencies despite using `toolchain: uv`.

## Timeline

- **~17:45 UTC-8** — Change merged to main, adding SGLang and vLLM model endpoints. ArgoCD begins syncing.
- **~17:50** — ArgoCD controller starts CrashLoopBackOff (OOMKilled at 512Mi). Sync operations enter zombie `Running` state.
- **~18:00** — Investigation reveals: vLLM ClusterServingRuntime never created (kserve-runtimes-dev stuck OutOfSync), all 3 vLLM InferenceServices failing with `RuntimeNotRecognized`. SGLang models show Ready at KServe level but ArgoCD reports Degraded.
- **~18:10** — Root cause identified: controller pod OOMKilled (Exit Code 137), 36 restarts, memory limit 512Mi.
- **~18:15** — Attempted `terminate-op` on stuck sync, then controller restart — controller keeps OOMing on startup.
- **~18:25** — Fix prepared: bump controller memory to 1536Mi in Pulumi component.
- **~18:30** — `pulumi up` fails with `ModuleNotFoundError: No module named 'pulumi'` — second issue discovered.
- **~18:35** — Root cause: `pyproject.toml` had `dependencies = []`. Fixed by adding pulumi packages. Same issue found in `tcluster-cluster-core` and `tcluster-cluster-platform` (missing `pyproject.toml` entirely).

## Root Cause 1: ArgoCD Controller OOM

The ArgoCD application controller was configured with 512Mi memory limit for the dev (lightweight) environment. This was set when the cluster had ~8 ArgoCD Applications. The merged change added 7 new apps (3 sglang, 3 vllm, plus updated kserve-runtimes), bringing the total to 16.

On startup, the controller attempts to reconcile all apps simultaneously. With 16 apps — several involving large CRD specs (InferenceService, ClusterServingRuntime) — it exceeded 512Mi and was OOMKilled within ~9 seconds.

**Cascading failure:**
1. Controller OOMs → sync operations start but never complete
2. `kserve-runtimes-dev` sync stuck → `vllm` ClusterServingRuntime never created
3. Missing runtime → vLLM InferenceServices fail with `RuntimeNotRecognized`
4. Other OutOfSync apps (`argo-workflows-dev`, `litellm-dev`, `sglang-gemma2-9b-dev`) also unable to sync

### Fix

Bumped controller memory in `infra/components/tcluster-cluster-argo/tcluster_cluster_argo.py`:
- Limit: 512Mi → 1536Mi
- Request: 256Mi → 512Mi

## Root Cause 2: Pulumi Python venv Missing Dependencies

Three Pulumi stacks using `toolchain: uv` had broken or missing `pyproject.toml` files:

| Stack | Issue |
|-------|-------|
| `tcluster-cluster-gitops` | `pyproject.toml` existed but had `dependencies = []` |
| `tcluster-cluster-core` | No `pyproject.toml` at all |
| `tcluster-cluster-platform` | No `pyproject.toml` at all |

When Pulumi uses `toolchain: uv`, it delegates venv creation to `uv`. Without dependencies listed, `uv` creates a venv with no packages, and Pulumi's Python executor fails with `ModuleNotFoundError`.

The two working stacks (`tcluster-cloud-core`, `tcluster-cloud-persistence`) had correct `pyproject.toml` files with pulumi dependencies listed. The cluster-tier stacks were likely created at a different time or by a different process that didn't populate the dependencies.

### Fix

Added `pyproject.toml` with correct dependencies to all three stacks, matching the pattern from working stacks:
```toml
dependencies = [
    "pulumi>=3.139.0,<4.0.0",
    "pulumi-aws>=6.0.2,<8.0.0",
    "pulumi-kubernetes>=4.0.0,<5.0.0",
]
```

## Why This Wasn't Caught Earlier

- The cluster-tier stacks previously had venvs committed or cached locally from initial setup. A fresh checkout (new machine, CI, or `git clean`) exposes the missing dependencies.
- The OOM was a capacity issue that only manifested when enough apps were added. The 512Mi limit was adequate for the original ~8 apps.

## Lessons / Action Items

The unchecked items below were open at archive.

- [ ] (open at archive) **Validate pyproject.toml in CI** — Add a check that all Pulumi stacks with `toolchain: uv` have a `pyproject.toml` with non-empty dependencies
- [ ] (open at archive) **Add .venv and uv.lock to .gitignore** — These should be generated, not committed (they were in `tcluster-cluster-gitops`)
- [ ] (open at archive) **Size ArgoCD controller for growth** — When adding batches of new ArgoCD apps, consider whether controller resources need scaling. The lightweight defaults assume a small number of apps
- [ ] (open at archive) **Monitor ArgoCD controller restarts** — OOMKill + CrashLoopBackOff should trigger an alert. The controller was in this state for 36 restarts before being noticed
