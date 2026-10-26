# Dynamic Workloads: Application-Managed Pods

Snapshot: June 2026.

## Overview

Some applications on tcluster create and manage their own Kubernetes resources at runtime
(Deployments, Services, PVCs and Argo Workflows) outside Pulumi and ArgoCD. We call these
**dynamic workloads**. They are a first-class pattern, not an escape hatch: they follow the same
scheduling, storage and labelling conventions as anything deployed from git.

Two kinds of application used the pattern on our cluster:

- **an image-generation platform that creates pool pods at runtime:** per-workspace GPU dev
  instances, a pool of GPU workers behind an API, and Argo Workflows for training and data
  preparation jobs;
- **a dev-container platform:** per-workspace CPU development environments, each with its own
  persistent volume and a private tailnet hostname.

Operators need to know about dynamic workloads because:

- **Capacity:** dynamic pods use GPU, CPU and memory that no manifest in `gitops/` and no Pulumi
  resource accounts for.
- **Autoscaling:** they trigger Cluster Autoscaler scale-ups and compete in KAI Scheduler queues.
- **Debugging:** `kubectl get pods` shows pods that no manifest in git describes.
- **RBAC:** each application needs permission to create resources in its own namespace, and no
  more.

## The Pattern

```
Platform service (always on, deployed by ArgoCD)
    │
    ├── REST API / MCP server
    │       ↓
    ├── Kubernetes client (typed)
    │   ├── Load a YAML template
    │   ├── Fill in placeholders ({WORKSPACE}, image tag, resources)
    │   ├── Create or update Deployment + Service + PVC
    │   └── Scale replicas 0 ↔ 1 to start and stop
    │
    └── Kubernetes client (dynamic, for Argo)
        ├── Build a Workflow object
        ├── Set workflowTemplateRef and parameters
        └── Submit to the Argo Workflows controller
```

The platform service itself is an ordinary GitOps service under `gitops/services/` or in its own
repo. Only what it creates is dynamic.

### Conventions

**Lifecycle.** Deployments are created at `replicas: 0`. Start scales to 1, stop scales to 0, and
delete removes the Deployment and Service. The PVC outlives stop and start, so a workspace keeps
its files.

**GPU placement: ask for a need, not a node.** Workloads never name an instance type or a custom
node label. They request a GPU, a VRAM range and a queue
([decision 014](../decisions/014-workload-placement-labels-taints.md)):

```yaml
metadata:
  labels:
    kai.scheduler/queue: standard
spec:
  schedulerName: kai-scheduler
  priorityClassName: standard
  affinity:
    nodeAffinity:
      requiredDuringSchedulingIgnoredDuringExecution:
        nodeSelectorTerms:
        - matchExpressions:
          - key: nvidia.com/gpu.memory      # MiB, set by the GPU Operator
            operator: Gt
            values: ["40000"]
  tolerations:
  - key: node.jamandtea.net/preemptible   # only if the pod can run on spot capacity
    operator: Exists
    effect: NoSchedule
  containers:
  - name: worker
    resources:
      requests:
        nvidia.com/gpu: "1"
        cpu: "4"
        memory: 32Gi
      limits:
        nvidia.com/gpu: "1"
```

Every GPU node group carries the `nvidia.com/gpu:NoSchedule` taint, and the device plugin adds the
matching toleration to any pod that requests a GPU. Spot node groups also carry
`node.jamandtea.net/preemptible:NoSchedule`; tolerate it only if the pod can be interrupted.

**CPU placement.** Pick an architecture and nothing else: `nodeSelector: {kubernetes.io/arch:
amd64}` (or `arm64`).

**Queues and priorities.** Every GPU pod sets `schedulerName: kai-scheduler`, a
`kai.scheduler/queue` label and a matching `priorityClassName`. The tiers are in
`gitops/platform/kai-queues/`:

| Tier | Use it for | Behaviour |
|---|---|---|
| `critical` | Production worker pools, production inference | Guaranteed GPU quota; not preemptible; never on spot |
| `standard` | Interactive dev instances, regular inference, training jobs | Preemptible by `critical`; capped GPU limit |
| `backfill` | Opportunistic jobs, and CPU work that borrows idle GPU nodes | Lowest priority; never preempts; evicted first |

**Storage.** EFS (`ReadWriteMany`) for everything persistent: `efs-dynamic` for per-workspace
volumes, and the shared model cache (`efs-model-cache`) mounted read-only where the pod only reads
weights.

**Labels.** `app.kubernetes.io/*` on everything, plus a `type` label in the application's own
prefix to tell resource kinds apart (instance, workspace, platform). The cluster's own
`tcluster.jamandtea.net/*` labels go on workload objects only, never on Nodes; `node.jamandtea.net/*`
is reserved for Nodes.

**Private access.** A Service with `loadBalancerClass: tailscale` gives each instance a tailnet
hostname ([Accessing Services](05-accessing-services.md#tailscale-access)). Instances are not put
on the public gateway.

**RBAC.** Each platform service has its own ServiceAccount with namespace-scoped Roles for
Deployments, Services, PVCs and Workflows. AWS access (ECR, S3) comes from an IRSA annotation on
that ServiceAccount, scoped to the buckets and repositories the application uses.

**Images.** Pin by SHA tag (`sha-<short-hash>`), never a floating tag.

**Telemetry.** Pods export OTLP to `alloy-otlp-receiver.grafana.svc:4318`.

## Capacity Implications

### What the Autoscaler Sees

When a user starts a GPU dev instance or submits a training job, a pod appears requesting
`nvidia.com/gpu: 1`. KAI decides whether the pod's queue may have a GPU. If it may and no node has
room, the pod stays pending and the Cluster Autoscaler adds a node from a group whose labels
satisfy the pod's VRAM affinity. When the instance stops and the node sits idle, the autoscaler
removes it.

GPU node count is therefore driven by dynamic workloads more than by anything in git.

### Worst-Case Concurrent GPU Demand

| Source | Concurrent GPU pods |
|---|---|
| Interactive dev instances | One per active workspace |
| Worker pool behind an API | The pool's configured replicas |
| Batch training jobs | One per running GPU step |
| Data preparation jobs (captioning, conversion) | One per running workflow |
| Inference (KServe) | One per model scaled up |

All GPU pods compete through the KAI queues. Production pools in `critical` take precedence;
interactive instances and training jobs share `standard`; anything in `backfill` gives way to
both. Size the `standard` limit for the cost you will accept from a burst of training jobs.

### Watching Dynamic Workloads

```bash
# Pods an application created
esc run <org>/tcluster/dev -- kubectl get pods -n <app-namespace>

# Its workflows
esc run <org>/tcluster/dev -- kubectl get workflows -n <app-namespace>

# GPU nodes and what they hold
esc run <org>/tcluster/dev -- kubectl get nodes -l nvidia.com/gpu.product
esc run <org>/tcluster/dev -- kubectl describe nodes -l nvidia.com/gpu.product

# KAI queue allocation
esc run <org>/tcluster/dev -- kubectl get queues
```

## Adding a Dynamic Workload Application

A service that manages its own pods should follow this checklist:

1. **Own namespace**, to isolate resources and RBAC.
2. **Template-based creation:** YAML templates with placeholders, not pod specs built in code.
3. **Scale 0 ↔ 1** to start and stop; don't delete and recreate Deployments.
4. **KAI Scheduler for every GPU pod:** `schedulerName`, `kai.scheduler/queue` and
   `priorityClassName`.
5. **Needs, not hardware:** a `nvidia.com/gpu.memory` affinity range and, if spot is acceptable, a
   `node.jamandtea.net/preemptible` toleration. No instance types, no custom node labels.
6. **EFS for persistence:** a `ReadWriteMany` StorageClass for workspace data.
7. **SHA-pinned images**, no floating tags.
8. **OTLP export** to `alloy-otlp-receiver.grafana.svc:4318`.
9. **Scoped RBAC:** a least-privilege ServiceAccount with namespace Roles.

The application contract ([app-contract.md](../app-contract.md)) lists what such an application
can rely on from the cluster.
