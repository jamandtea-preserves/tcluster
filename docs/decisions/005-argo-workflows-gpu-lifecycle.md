# 005 - Argo Workflows for GPU Lifecycle Management

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Accepted
- **Created:** 2026-01-28
- **Last modified:** 2026-06 (rewritten for publication)

> **Snapshot 2026-06. Partially implemented.** Implemented: Argo Workflows (Pulumi component `tcluster-cluster-workflows`), the `gpu-scale-up` and `gpu-scale-down` WorkflowTemplates and their git credentials (`gitops/services/argo-workflows/`), `minReplicas: 0` as the default for every InferenceService, and `just inference-up` / `inference-down` recipes that commit the replica change to git (the recipes are not in the published `justfile`; edit `minReplicas` in the model's overlay instead, as [the services guide](../guides/05-accessing-services.md#starting-a-model) shows). Designed, not built: Slack notifications. The gpu-watchdog CronJob that was meant to trigger scale-down was suspended at archive after spurious scale-downs; see [LESSONS](../LESSONS.md#scale-down-automation). Task list frozen at archive; open items were not carried out.

## Summary

The gpu-watchdog CronJob scaled idle inference services down by editing cluster resources directly, so git and the cluster disagreed. This record evaluates ways to keep git as the source of truth while keeping an asymmetric scaling model: a developer scales up on purpose, and idle services scale down on their own.

## Context

### The asymmetric scaling problem

| Direction | Trigger | Latency | Cost impact |
|---|---|---|---|
| **Scale up** | Manual (developer) | 15-20 min | A GPU at roughly $1/hr (L40S spot, us-east-1 list price, 2026-01) |
| **Scale down** | Automatic (idle) | Immediate | Savings |

Scale-up should be manual because cold start (GPU node provisioning plus model load) takes 15-20 minutes, the GPU costs money, and a developer who asks for it knows they are waiting. Scale-down should be automatic because people forget to turn things off, an idle GPU overnight is money spent for nothing, and scaling down is fast and free.

### The GitOps consistency problem

[004](004-inference-service-lifecycle.md) chose KServe, with KEDA for autoscaling. KEDA scales both ways, which conflicts with the asymmetric model. We implemented a gpu-watchdog CronJob as a workaround:

```
Developer commits minReplicas: 1  ->  ArgoCD syncs  ->  service scales up
    ... developer works, then goes idle for an hour ...
gpu-watchdog: kubectl scale deployment --replicas=0
    -> cluster: 0 replicas
    -> git: minReplicas: 1
    -> drift
```

Two problems follow:

- **Drift.** After the watchdog acts, git says 1 and the cluster says 0. ArgoCD `selfHeal` would fight back; the watchdog avoided that by scaling the KServe-created Deployment, not the InferenceService.
- **No way back through git.** To use the service again, the developer would commit `minReplicas: 0 → 1`, but git already says 1. There is nothing to commit. The workaround, `just inference-up` running `kubectl scale`, bypassed GitOps.

### Requirements

1. Git is always the source of truth for desired state.
2. A developer scales up explicitly, through a git commit.
3. Idle timeout scales down without a human.
4. After an automatic scale-down, the developer can scale up again through git.
5. There is an audit trail of who changed what and when.
6. Minimal complexity: a small team with one primary maintainer.

## Options

### Option A: KEDA

A ScaledObject with `minReplicaCount: 0`, triggered on running plus queued requests, 90-minute cooldown.

```yaml
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata:
  name: sglang-qwen25-7b-scaler
spec:
  scaleTargetRef:
    name: sglang-qwen25-7b-predictor
  minReplicaCount: 0
  maxReplicaCount: 1
  cooldownPeriod: 5400  # 90 minutes
  triggers:
  - type: prometheus
    metadata:
      query: sum(sglang:num_running_reqs{...}) + sum(sglang:num_queue_reqs{...})
      threshold: "1"
```

Problems: it scales both ways on metrics; there is no manual control over scale-up; the first request hangs 15-20 minutes or times out during cold start; concurrent requests during cold start race. We had tried it and abandoned it. **Not suitable.**

### Option B: Argo Events plus Argo Workflows

A webhook EventSource for scale-up requests and a cron EventSource for idle checks, Sensors to route events, and Workflows that commit to git and wait for sync. Everything stays in the Argo ecosystem and new triggers are easy to add. But it adds two components and a chain of abstractions (EventSource → Sensor → Trigger → Workflow) for what is a "cron plus CLI" trigger pattern. **Viable but more than needed.**

### Option C: Argo Workflows only

Argo Workflows performs the git commits. The existing CronJob keeps idle detection but submits a workflow instead of scaling directly.

```
SCALE UP
  just inference-up sglang-qwen25-7b
    -> argo submit gpu-scale-up -p workload=sglang-qwen25-7b
       git clone -> set minReplicas 0->1 -> commit, push -> argocd sync -> wait for pod

SCALE DOWN
  gpu-watchdog CronJob (every 15m) queries Prometheus, finds an idle service
    -> argo submit gpu-scale-down -p workload=... -p reason="idle 1h"
       git clone -> set minReplicas 1->0 -> commit, push -> argocd sync
```

Git history becomes the audit log:

```
ops(gpu-lifecycle): scale down sglang-qwen25-7b (idle 1h)
ops(gpu-lifecycle): scale up sglang-qwen25-7b
```

Pros: one new component; every state change goes through git; the CronJob's detection logic stays as it is; workflows show progress and failures in a UI. Cons: git credentials in the cluster, and 30-60 seconds of added latency per scale operation. **Recommended.**

## Decision

**Option C, Argo Workflows only.** One new component, a closed GitOps loop, and a clean split: the CronJob detects, the workflow acts.

| Component | Before | After |
|---|---|---|
| gpu-watchdog | `kubectl scale` | submits `gpu-scale-down` |
| `just inference-up` | `kubectl scale` | commits the replica change to git |
| InferenceService | `minReplicas: 1` that git no longer matches | `minReplicas: 0` or `1`, matching the cluster |
| Git state | Drifts from the cluster | Matches the cluster |

### Git credentials

**What we decided and ran (2026-01-28).** We reused an existing GitHub bot user's personal access token, with write access to the repository, already stored in Pulumi ESC. An ExternalSecret pulled the token and the bot's username into the `argo` namespace, and the workflows cloned and pushed over HTTPS with the token in the clone URL (`https://${GITHUB_USER}:${GITHUB_TOKEN}@github.com/...`). It worked, but the token was broader than the job needed and it ended up in places a token should not be.

**The pattern to use instead** (recommendations added for publication). Workflows that push to the repo need a credential in the cluster:

- **Use a narrowly scoped identity.** Prefer a GitHub App installation token or a deploy key with write access to this one repository. A fine-grained personal access token scoped to the single repo, with only contents write, is the fallback. Avoid broad classic tokens.
- **Sync it from the secret store.** An ExternalSecret pulls it from Pulumi ESC into the `argo` namespace, so nothing secret is in git:

  ```yaml
  apiVersion: external-secrets.io/v1
  kind: ExternalSecret
  metadata:
    name: github-credentials
    namespace: argo
  spec:
    refreshInterval: 1h
    secretStoreRef:
      name: esc-dev-secrets
      kind: ClusterSecretStore
    target:
      name: github-credentials
      creationPolicy: Owner
    data:
    - secretKey: GITHUB_TOKEN
      remoteRef:
        key: <path-to-repo-scoped-token>
    - secretKey: GITHUB_USER
      remoteRef:
        key: <path-to-bot-username>
  ```

- **Keep the token out of the clone URL.** A token embedded in `https://user:token@github.com/...` ends up in `.git/config`, in process arguments and in logs. Use a credential helper or an `http.extraHeader`, and clone the plain URL. The templates in `gitops/services/argo-workflows/base/workflow-templates.yaml` write a `~/.git-credentials` file inside the step container and clone `https://github.com/your-org/tcluster.git`.
- **Rotate it** on a schedule, and when anyone with access leaves.

### ArgoCD sync after push

Waiting for ArgoCD's poll can take up to 3 minutes. Triggering a sync through the ArgoCD API right after the push gives faster feedback, and the templates do that.

## Consequences

- Every scale event is a commit. Git history answers "who turned this GPU on, and when did it go off".
- The cluster holds a credential that can push to the repo, so its scope and rotation matter.
- Scale-down correctness now depends on the idle signal. If the metric is wrong, the workflow faithfully commits the wrong thing to git.

## Tasks

Task list frozen at archive; open items were not carried out.

| Task | Status at archive |
|---|---|
| TC-005-01 Install Argo Workflows | Done (Pulumi component) |
| TC-005-02 Git credentials ExternalSecret | Done |
| TC-005-03 Scale-up WorkflowTemplate | Done |
| TC-005-04 Scale-down WorkflowTemplate | Done |
| TC-005-05 Shared steps (clone, commit-push, ArgoCD sync, wait) | Done, inline in the two templates |
| TC-005-06 gpu-watchdog submits workflows | Built, then suspended |
| TC-005-07 `just inference-up` / `inference-down` through git | Done; the recipes commit locally and trigger a sync |
| TC-005-08 `minReplicas: 0` as the default | Done (`gitops/inference/*/base`) |
| TC-005-09 ArgoCD Application for the workflows | Done |
| TC-005-10 Documentation | Partial |
| TC-005-11 Slack notification on scale-down | Not done |
| TC-005-12 Workflows UI over Tailscale | Done |

## Questions

- **Argo Events or Workflows only?** Decided 2026-01-28: Workflows only. Argo Events pays off with many event sources (queues, object storage, many webhooks). For cron plus CLI, it is not needed.
- **KEDA for GPU workloads?** Decided 2026-01-28: no. Traffic-driven scale-up makes a request hang through a 15-20 minute cold start.
- **Workflow failure handling** (push conflict, sync failure, pod that will not start)? Deferred; start with a basic retry policy.

## What Happened Next

The scale-up path worked and stayed in use: `just inference-up` commits the change and ArgoCD applies it. The scale-down path failed for a reason unrelated to Argo. The watchdog's idle query used recording-rule metric names that had no recording rules behind them, and an `or vector(0)` fallback made "no data" look the same as "no traffic". Services read as idle and were scaled down while in use. We suspended the CronJob in April 2026 and did not replace it. When standing GPUs were removed in June, every InferenceService was already at `minReplicas: 0`, so a GPU ran only after a deliberate commit. See [the capacity timeline](../timeline.md).

## References

- [Argo Workflows documentation](https://argoproj.github.io/argo-workflows/)
- [Argo Events documentation](https://argoproj.github.io/argo-events/)
- [004 - Inference Service Lifecycle Management](004-inference-service-lifecycle.md)
- [002 - GPU Workload Management and Scale-to-Zero](002-gpu-workload-management.md)
