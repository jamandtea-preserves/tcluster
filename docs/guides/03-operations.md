# Common Operations

> **Pre-design-014 snapshot:** describes the all-spot g6e tier and the deprecated `node.jamandtea.net/node-type` label. The GPU watchdog was suspended at archive. See the [capacity timeline](../timeline.md) and [design 014](../decisions/014-workload-placement-labels-taints.md).

This guide covers day-to-day operations for managing the tcluster infrastructure.

## Quick Reference

| Task | Command |
|------|---------|
| Check cluster status | `just kubectl get nodes` |
| Check inference services | `just inference-status` |
| Start inference model | Set the model overlay minReplicas to 1, then commit and sync |
| Stop inference model | Set the model overlay minReplicas to 0, then commit and sync |
| Deploy infrastructure | `pulumi up -s your-org/tcluster-<stack>/dev` |
| View ArgoCD | http://argocd-admin-dev-tcluster |

## Using justfile Commands

The justfile provides ergonomic wrappers for common operations:

```bash
# Enter nix shell (if not using direnv)
nix develop

# Run kubectl commands
just kubectl get pods -A
just kubectl get nodes

# Inference operations
just inference-status
# Start: set minReplicas to 1 in the model overlay, then commit and sync
# Stop: set minReplicas to 0 in the model overlay, then commit and sync
```

## Stack Management

### View Stack Status

```bash
# List all tcluster stacks
pulumi stack ls -a --org your-org | grep tcluster

# View specific stack outputs
pulumi stack output -s your-org/tcluster-cluster-core/dev

# View stack resources
pulumi stack -s your-org/tcluster-cluster-core/dev
```

### Preview Changes

Always preview before applying:

```bash
cd infra/tcluster-cluster-core
pulumi preview -s your-org/tcluster-cluster-core/dev
```

### Apply Changes

```bash
cd infra/tcluster-cluster-core
pulumi up -s your-org/tcluster-cluster-core/dev

# Non-interactive (CI/scripts)
pulumi up -s your-org/tcluster-cluster-core/dev --yes
```

### Refresh State

If resources were modified outside Pulumi:

```bash
pulumi refresh -s your-org/tcluster-cluster-core/dev
```

## Deploying the Full Stack

Deploy in order (each layer depends on the previous):

```bash
# 1. Cloud Core (VPC, DNS) - shared, rarely changed
cd infra/tcluster-cloud-core
pulumi up -s your-org/tcluster-cloud-core/dev --yes

# 2. Cloud Persistence (RDS) - shared, rarely changed
cd infra/tcluster-cloud-persistence
pulumi up -s your-org/tcluster-cloud-persistence/dev --yes

# 3. Cluster Core (~15-20 min)
cd infra/tcluster-cluster-core
pulumi up -s your-org/tcluster-cluster-core/dev --yes

# 4. Cluster Platform (~5-10 min)
cd infra/tcluster-cluster-platform
pulumi up -s your-org/tcluster-cluster-platform/dev --yes

# 5. GitOps (~2-5 min)
cd infra/tcluster-cluster-gitops
pulumi up -s your-org/tcluster-cluster-gitops/dev --yes
```

## Destroying Infrastructure

Destroy in reverse order:

```bash
# 1. GitOps
cd infra/tcluster-cluster-gitops
pulumi destroy -s your-org/tcluster-cluster-gitops/dev --yes

# 2. Platform
cd infra/tcluster-cluster-platform
pulumi destroy -s your-org/tcluster-cluster-platform/dev --yes

# 3. Cluster Core (~15 min)
cd infra/tcluster-cluster-core
pulumi destroy -s your-org/tcluster-cluster-core/dev --yes

# Note: Cloud Core and Cloud Persistence are usually kept running
```

**Warning**: Do NOT destroy cloud-core or cloud-persistence without understanding the impact.

See [GPU Workloads](04-gpu-workloads.md) for the exact per-model overlay patch; do not change a shared base to start only one model.

## Inference Operations

### Check Status

```bash
# Overview of all inference services
just inference-status

# Detailed InferenceService status
just kubectl get inferenceservices -A

# Check GPU nodes
just kubectl get nodes -l eks.amazonaws.com/nodegroup=gpu-spot

# Check KEDA ScaledObjects
just kubectl get scaledobjects -A
```

### Start an Inference Service

```bash
# Start a model (scales InferenceService to 1 replica)
# Start: set minReplicas to 1 in the model overlay, then commit and sync

# This triggers:
# 1. InferenceService minReplicas set to 1
# 2. Predictor pod created (Pending)
# 3. Cluster Autoscaler provisions GPU node (~5 min)
# 4. Pod scheduled and model loads (~10-15 min)
# 5. Service becomes Ready
```

### Stop an Inference Service

```bash
# Stop a specific model
# Stop: set minReplicas to 0 in the model overlay, then commit and sync

# Stop all GPU workloads
just inference-down-all

# This triggers:
# 1. InferenceService minReplicas set to 0
# 2. Predictor pod terminated
# 3. GPU node becomes idle
# 4. Cluster Autoscaler terminates node (~10 min)
```

### Monitor Scaling

```bash
# Watch pod scaling
just kubectl get pods -n sglang-qwen25-7b -w

# Watch node scaling
just kubectl get nodes -w

# Check Cluster Autoscaler logs
just kubectl logs -n kube-system -l app.kubernetes.io/name=cluster-autoscaler --tail=50

# Check KEDA logs
just kubectl logs -n keda -l app=keda-operator --tail=50
```

## Cluster Access

### Using kubectl

```bash
# Via justfile (recommended)
just kubectl get pods -A

# Direct via Pulumi ESC
pulumi env run your-org/tcluster/dev -- kubectl get pods -A
```

### Common kubectl Commands

```bash
# Check nodes
just kubectl get nodes

# Check all pods
just kubectl get pods -A

# Check specific namespace
just kubectl get pods -n argocd
just kubectl get pods -n kserve

# Describe a resource
just kubectl describe node <node-name>
just kubectl describe pod <pod-name> -n <namespace>

# View logs
just kubectl logs <pod-name> -n <namespace>
just kubectl logs -f <pod-name> -n <namespace>  # Follow
```

## Checking Component Health

### Cluster Core

```bash
# Nodes ready?
just kubectl get nodes

# GPU operator running?
just kubectl get pods -n gpu-operator

# Cluster Autoscaler running?
just kubectl get pods -n kube-system -l app.kubernetes.io/name=cluster-autoscaler
```

### Platform Services

```bash
# KServe controller
just kubectl get pods -n kserve

# KEDA
just kubectl get pods -n keda

# Monitoring
just kubectl get pods -n grafana

# Networking
just kubectl get pods -n envoy-gateway-system
just kubectl get pods -n cert-manager
just kubectl get pods -n external-dns

# Secrets
just kubectl get pods -n external-secrets

# Gateway status
just kubectl get gateway -n envoy-gateway-system
```

### GitOps

```bash
# ArgoCD pods
just kubectl get pods -n argocd

# ArgoCD applications
just kubectl get applications -n argocd

# Sync status
just kubectl get applications -n argocd -o custom-columns=NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status
```

## ArgoCD Operations

### Access ArgoCD UI

**Via Tailscale:**
```
http://argocd-admin-dev-tcluster
```

Admin UIs, ArgoCD included, are tailnet-only; only gateway routes with auth are public.

### ArgoCD CLI

```bash
# Login with a named account or SSO (not the bootstrap admin)
argocd login argocd-admin-dev-tcluster --grpc-web

# List applications
argocd app list

# Sync an application
argocd app sync sglang-qwen25-7b-dev

# Hard refresh (re-read from git)
argocd app get sglang-qwen25-7b-dev --hard-refresh
```

### Force Sync

```bash
# Via kubectl
just kubectl patch application sglang-qwen25-7b-dev -n argocd \
  --type=merge -p '{"metadata":{"annotations":{"argocd.argoproj.io/refresh":"hard"}}}'

# Via ArgoCD CLI
argocd app sync sglang-qwen25-7b-dev --force
```

## Troubleshooting

### Pod Not Starting

```bash
# Check pod status
just kubectl describe pod <pod-name> -n <namespace>

# Check events
just kubectl get events -n <namespace> --sort-by='.lastTimestamp'

# Check logs (if container started)
just kubectl logs <pod-name> -n <namespace>
```

### GPU Pod Pending

```bash
# Check if GPU nodes exist
just kubectl get nodes -l eks.amazonaws.com/nodegroup=gpu-spot

# Check Cluster Autoscaler logs
just kubectl logs -n kube-system -l app.kubernetes.io/name=cluster-autoscaler --tail=100

# Check pod events
just kubectl describe pod <pod-name> -n <namespace> | grep -A 20 Events
```

### InferenceService Not Ready

```bash
# Check InferenceService conditions
just kubectl describe inferenceservice <name> -n <namespace>

# Check KServe controller logs
just kubectl logs -n kserve -l control-plane=kserve-controller-manager --tail=100

# Check predictor deployment
just kubectl get deployment -n <namespace> | grep predictor
```

### KEDA Not Scaling

```bash
# Check ScaledObject status
just kubectl describe scaledobject <name> -n <namespace>

# Check KEDA operator logs
just kubectl logs -n keda -l app=keda-operator --tail=100

# Check metrics server logs
just kubectl logs -n keda -l app=keda-metrics-apiserver --tail=100
```

### DNS Not Resolving

```bash
# Check external-dns logs
just kubectl logs -n external-dns -l app.kubernetes.io/name=external-dns --tail=50

# Check Route 53 records (via AWS CLI)
aws route53 list-resource-record-sets --hosted-zone-id <zone-id> | grep <hostname>
```

### Certificate Issues

```bash
# Check cert-manager
just kubectl get certificates -A
just kubectl get certificaterequests -A
just kubectl describe certificate <cert-name> -n <namespace>

# Check cert-manager logs
just kubectl logs -n cert-manager -l app=cert-manager
```

## Updating Components

### Update Helm Chart Versions

Edit the relevant `Pulumi.dev.yaml` or component file, then:

```bash
pulumi preview -s your-org/tcluster-cluster-platform/dev
pulumi up -s your-org/tcluster-cluster-platform/dev
```

### Update Node Group Configuration

Edit `infra/tcluster-cluster-core/Pulumi.dev.yaml`, then:

```bash
pulumi preview -s your-org/tcluster-cluster-core/dev
pulumi up -s your-org/tcluster-cluster-core/dev
```

Note: Changing instance types or AMI may trigger node replacement.

### Update GitOps Services

1. Edit manifests in `gitops/services/<service>/`
2. Commit and push to git
3. ArgoCD auto-syncs within 3 minutes, or force sync:

```bash
argocd app sync <app-name>
```

## Cost Management

### Check Running Resources

```bash
# EC2 instances
aws ec2 describe-instances \
  --filters "Name=tag:eks:cluster-name,Values=tcluster-dev-cluster" \
  --query 'Reservations[].Instances[].[InstanceId,InstanceType,State.Name]' \
  --output table

# GPU nodes specifically
just kubectl get nodes -l eks.amazonaws.com/nodegroup=gpu-spot
```

### Scale Down GPU Resources

GPU nodes scale to 0 automatically when no pods request GPU resources:

```bash
# Check GPU workloads
just inference-status

# Stop all inference services
just inference-down-all

# Verify nodes are scaling down (watch for ~10 min)
just kubectl get nodes -w
```

### GPU Watchdog

Designed; suspended at snapshot. The CronJob was meant to run hourly to prevent runaway costs:
- Check all workloads with `tcluster.jamandtea.net/gpu-workload: true`
- Scale down any running longer than 10 hours

It was suspended (`suspend: true`) pending a redesign, is not part of the published tree, and was not running at archive, so GPU spin-down relied on manual GitOps changes to minReplicas and Cluster Autoscaler. Don't count on it as a cost guardrail.

## Next Steps

- [GPU Workloads](04-gpu-workloads.md) - Running ML inference with KServe
- [Accessing Services](05-accessing-services.md) - ArgoCD, Tailscale, API access
- [Architecture](01-architecture.md) - Understanding the cluster design
