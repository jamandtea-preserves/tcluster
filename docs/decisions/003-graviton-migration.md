# 003 - Graviton Migration and CPU Node Right-Sizing

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Implemented (task list below was not updated)
- **Created:** 2026-01-26
- **Last modified:** 2026-01-26
- **Accepted:** 2026-01-26

> **Status (snapshot 2026-06):** Implemented: the Graviton `arm-platform` node group and the x86 `cpu-general` group (the cluster ran ARM and x86 CPU nodes), and local Prometheus for KEDA. The task headings below were never reconciled with that work, so each still reads "Not done" even where the work shipped. Designed, not built: the Data Analytics Layer. The `node.jamandtea.net/node-type` label used here was later removed by [014](014-workload-placement-labels-taints.md). Region figures are from before the move from us-west-2 to us-east-1.

## Summary

Migrate platform services to AWS Graviton (ARM64) nodes for better price/performance, then right-size x86 nodes for GPU management workloads. This addresses current cluster capacity constraints (95-98% CPU, 59/58 pods) while preparing for future growth.

## Motivation

### Current State

The cluster runs on 2x m6i.large (x86) instances:

- 2 vCPU, 8GB RAM per node
- 29 pods max per node (ENI limit on m6i.large)
- 95-98% CPU request allocation
- 59 pods running on 58 capacity

This leaves no headroom for:

- Local Prometheus for KEDA auto-scaling
- Additional platform services
- Burst capacity during deployments

### Why Graviton?

- ~20% better price/performance vs x86
- Most Kubernetes platform services support ARM64
- AWS invests heavily in Graviton (better long-term support)
- Separates platform services from GPU management workloads

### Why Not Just Add More x86?

- Doesn't address architectural separation
- Higher cost per vCPU
- Missed opportunity to validate ARM compatibility

## Current Service Catalog

### Namespace: argocd (6 pods)

| Component                 | Image  | ARM64 Support | Notes               |
|---------------------------|--------|---------------|---------------------|
| application-controller    | argocd | Yes           | Official multi-arch |
| applicationset-controller | argocd | Yes           | Official multi-arch |
| notifications-controller  | argocd | Yes           | Official multi-arch |
| redis                     | redis  | Yes           | Official multi-arch |
| repo-server               | argocd | Yes           | Official multi-arch |
| server                    | argocd | Yes           | Official multi-arch |

### Namespace: cert-manager (3 pods)

| Component  | Image                   | ARM64 Support | Notes               |
|------------|-------------------------|---------------|---------------------|
| cainjector | cert-manager-cainjector | Yes           | Official multi-arch |
| controller | cert-manager-controller | Yes           | Official multi-arch |
| webhook    | cert-manager-webhook    | Yes           | Official multi-arch |

### Namespace: envoy-gateway-system (2 pods)

| Component | Image   | ARM64 Support | Notes                    |
|-----------|---------|---------------|--------------------------|
| envoy     | envoy   | Yes           | Envoy has ARM builds     |
| gateway   | gateway | Yes           | Envoy Gateway multi-arch |

### Namespace: external-secrets (4 pods)

| Component             | Image            | ARM64 Support | Notes               |
|-----------------------|------------------|---------------|---------------------|
| external-secrets (x2) | external-secrets | Yes           | Official multi-arch |
| cert-controller       | external-secrets | Yes           | Official multi-arch |
| webhook               | external-secrets | Yes           | Official multi-arch |

### Namespace: grafana (12 pods)

| Component           | Image              | ARM64 Support | Notes                 |
|---------------------|--------------------|---------------|-----------------------|
| alloy-logs (x2)     | alloy              | Yes           | Grafana multi-arch    |
| alloy-metrics       | alloy              | Yes           | Grafana multi-arch    |
| alloy-operator      | alloy-operator     | Yes           | Grafana multi-arch    |
| alloy-receiver (x2) | alloy              | Yes           | Grafana multi-arch    |
| alloy-singleton     | alloy              | Yes           | Grafana multi-arch    |
| kepler (x2)         | kepler             | Verify        | May need x86 for eBPF |
| kube-state-metrics  | kube-state-metrics | Yes           | Official multi-arch   |
| node-exporter (x2)  | node-exporter      | Yes           | Official multi-arch   |

### Namespace: keda (3 pods)

| Component | Image | ARM64 Support | Notes |
|----|----|----|----|
| admission-webhooks | keda-admission-webhooks | Yes | Official multi-arch |
| operator | keda | Yes | Official multi-arch |
| metrics-apiserver | keda-metrics-apiserver | Yes | Official multi-arch |

### Namespace: kube-system (8 pods)

| Component | Image | ARM64 Support | Notes |
|----|----|----|----|
| alb-controller (x2) | aws-load-balancer-controller | Yes | AWS multi-arch |
| aws-node (x2) | amazon-k8s-cni | Yes | AWS native ARM |
| coredns (x2) | coredns | Yes | AWS EKS managed |
| external-dns | external-dns | Yes | Official multi-arch |
| kube-proxy (x2) | kube-proxy | Yes | AWS EKS managed |

### Namespace: tailscale (4 pods)

| Component              | Image        | ARM64 Support | Notes                |
|------------------------|--------------|---------------|----------------------|
| operator               | k8s-operator | Yes           | Tailscale multi-arch |
| tailscale proxies (x3) | tailscale    | Yes           | Tailscale multi-arch |

### Namespace: gpu-operator (5 pods) - KEEP ON x86

| Component | Image | ARM64 Support | Notes |
|----|----|----|----|
| gpu-operator | gpu-operator | No | NVIDIA x86 only |
| node-feature-discovery-gc | node-feature-discovery | Verify | NFD has ARM, but NVIDIA labels? |
| node-feature-discovery-master | node-feature-discovery | Verify | NFD has ARM, but NVIDIA labels? |
| node-feature-discovery-worker (x2) | node-feature-discovery | Verify | NFD has ARM, but NVIDIA labels? |

### Namespace: kai-scheduler (7 pods) - KEEP ON x86

| Component | Image | ARM64 Support | Notes |
|----|----|----|----|
| binder | binder | Verify | NVIDIA KAI - likely x86 only |
| kai-admission | admission | Verify | NVIDIA KAI - likely x86 only |
| node-scale-adjuster | nodescaleadjuster | Verify | NVIDIA KAI - likely x86 only |
| podgroup-controller | podgroupcontroller | Verify | NVIDIA KAI - likely x86 only |
| podgrouper | podgrouper | Verify | NVIDIA KAI - likely x86 only |
| queuecontroller | queuecontroller | Verify | NVIDIA KAI - likely x86 only |
| scheduler | scheduler | Verify | NVIDIA KAI - likely x86 only |

### Namespace: litellm (1 pod) - GitOps managed, KEEP ON x86

| Component | Image   | ARM64 Support | Notes                                     |
|-----------|---------|---------------|-------------------------------------------|
| litellm   | litellm | N/A           | Scheduled on x86 to avoid ARM uncertainty |

### Namespace: whoami (1 pod) - GitOps managed

| Component | Image  | ARM64 Support | Notes                    |
|-----------|--------|---------------|--------------------------|
| whoami    | whoami | Yes           | Traefik multi-arch image |

### Namespace: gpu-watchdog (1 pod) - GitOps managed

| Component | Image   | ARM64 Support | Notes              |
|-----------|---------|---------------|--------------------|
| kubectl   | kubectl | Yes           | Bitnami multi-arch |

### Namespace: sglang-qwen25-7b (0 pods) - Scale-to-zero

| Component | Image  | ARM64 Support | Notes                          |
|-----------|--------|---------------|--------------------------------|
| sglang    | sglang | No            | GPU workload, runs on GPU spot |

## Design

### Node Group Architecture

#### Option A: Graviton Primary + x86 Secondary (Recommended)

``` yaml
node_groups:
  # Primary: Graviton for platform services (HA)
  arm-platform:
    ami_type: AL2023_ARM_64_STANDARD
    instance_types: [m7g.xlarge]  # 4 vCPU, 16GB, ~58 pods
    capacity_type: ON_DEMAND
    desired: 2, min: 2, max: 3  # HA: always 2 nodes

  # Secondary: x86 for GPU management only
  cpu-general:
    ami_type: AL2023_x86_64_STANDARD
    instance_types: [m6i.2xlarge]  # 8 vCPU, 32GB, ~58 pods
    capacity_type: ON_DEMAND
    desired: 1, min: 1, max: 2

  # GPU: Spot instances for inference
  gpu-spot:
    # Unchanged
```

Pros:

- Clear separation of concerns
- Graviton handles majority of pods
- x86 has headroom for GPU operator growth
- Future-proof for ARM ecosystem

Cons:

- Slightly higher total cost than pure Graviton
- Must maintain x86 node even if GPU operator pods are few

#### Option B: All-Graviton (Not Recommended)

``` yaml
node_groups:
  arm-platform:
    instance_types: [m7g.2xlarge]  # 8 vCPU, 32GB
    desired: 2, min: 1, max: 3
```

Pros:

- Simplest configuration
- Lowest cost

Cons:

- GPU Operator and KAI Scheduler need x86
- Would require finding ARM-compatible GPU management tools

#### Option C: x86 Only - Larger Instances

``` yaml
node_groups:
  cpu-general:
    instance_types: [m6i.2xlarge]  # 8 vCPU, 32GB
    desired: 2, min: 1, max: 3
```

Pros:

- No migration complexity
- Works today

Cons:

- Higher cost
- Misses Graviton benefits
- No architectural separation

### Cost Analysis (us-west-2)

Prices are us-west-2 on-demand list prices, January 2026, for a planned configuration, not a bill; check current pricing.

| Configuration     | Instances                      | Hourly Cost | Monthly Est |
|-------------------|--------------------------------|-------------|-------------|
| Current           | 2x m6i.large                   | $0.192     | ~$140      |
| Option A (chosen) | 2x m7g.xlarge + 1x m6i.2xlarge | $0.628     | ~$452      |
| Option B          | 2x m7g.2xlarge                 | $0.489     | ~$352      |
| Option C          | 2x m6i.2xlarge                 | $0.768     | ~$553      |

Note: GPU spot costs dwarf CPU costs (~$1.50-3.00/hr when running). The ~$310/mo increase from current provides 3x the CPU capacity and proper HA.

### Migration Strategy

1.  Deploy Graviton node group (no disruption)
2.  Add nodeAffinity to platform helm charts preferring ARM
3.  Cordon x86 nodes, let pods reschedule to Graviton
4.  Verify all ARM-compatible services running on Graviton
5.  Resize x86 node group (rolling replacement)
6.  Uncordon x86, GPU management schedules there
7.  Enable local Prometheus (now have capacity)

### Workload Placement

| Target | Workloads |
|----|----|
| arm-platform | ArgoCD, cert-manager, envoy-gateway, external-secrets, grafana/monitoring, KEDA, tailscale, whoami, gpu-watchdog |
| cpu-general (x86) | gpu-operator, kai-scheduler, LiteLLM, any x86-only workloads |
| gpu-spot | sglang, vLLM, inference workloads |

Note: LiteLLM placed on x86 to avoid ARM compatibility uncertainty. It's lightweight (1 pod) and co-locating with GPU management simplifies the architecture.

## Decision

Option A: Graviton Primary + x86 Secondary

Rationale:

- GPU Operator and KAI Scheduler are NVIDIA tools likely requiring x86
- Clear separation makes troubleshooting easier
- Cost increase is acceptable given GPU costs dominate
- Validates ARM compatibility for future cost optimization

## Tasks

Task list frozen at archive; open items were not carried out as tracked here (see the status banner for what was built).

### Not done: [TC-003-01] Verify Kepler ARM64 compatibility

Check if Kepler (eBPF-based energy monitoring) works on ARM64. If ARM incompatible: add nodeSelector `kubernetes.io/arch: amd64` to Kepler DaemonSet. If ARM compatible: no action needed, Kepler will run on all nodes.

### Not done: [TC-003-02] Configure LiteLLM for x86 scheduling

Add nodeSelector `kubernetes.io/arch: amd64` to LiteLLM deployment in gitops. LiteLLM will run on x86 node alongside GPU management to avoid ARM uncertainty.

### Not done: [TC-003-03] Add arm-platform node group to cluster config

Update `tcluster-cluster-core/Pulumi.dev.yaml` to add:

- m7g.xlarge instance type
- AL2023_ARM_64_STANDARD AMI type
- desired_size: 2, min_size: 2, max_size: 3 (HA)
- Labels: `kubernetes.io/arch: arm64`, `node.jamandtea.net/node-type: arm-platform`

### Not done: [TC-003-04] Deploy Graviton node group

Run `pulumi up` on tcluster-cluster-core to create the new node group. Verify node comes up healthy with `kubectl get nodes`.

### Not done: [TC-003-05] Add nodeAffinity to platform Helm charts

Update platform components to prefer ARM64 scheduling:

- tcluster-cluster-monitoring (Alloy, etc.)
- tcluster-cluster-networking (cert-manager, envoy-gateway)
- tcluster-cluster-secrets (external-secrets)
- tcluster-cluster-keda
- tcluster-cluster-gitops (ArgoCD)

### Not done: [TC-003-06] Add nodeAffinity to GPU management components

Update GPU components to require x86 scheduling:

- tcluster-cluster-gpu (GPU Operator, KAI Scheduler)

Add nodeSelector or affinity for `kubernetes.io/arch: amd64`.

### Not done: [TC-003-07] Migrate workloads to Graviton

1.  Cordon existing x86 nodes
2.  Delete pods to trigger reschedule (or wait for rolling updates)
3.  Verify all ARM-compatible pods running on arm-platform
4.  Verify GPU management pods stay on x86

### Not done: [TC-003-08] Resize x86 node group to m6i.2xlarge

Update `tcluster-cluster-core/Pulumi.dev.yaml`:

- Change cpu-general instance_types to m6i.2xlarge
- Set desired_size to 1 (scale to 2 if needed)

This is a rolling update - EKS will replace nodes.

### DONE [TC-003-09] Enable local Prometheus for KEDA

*Closed: 2026-01-27*

Now that we have capacity:

1.  Set `enable_local_prometheus: true` in platform config
2.  Run `pulumi up` on tcluster-cluster-platform
3.  Re-enable scaled-object.yaml in sglang kustomization
4.  Verify KEDA ScaledObject is healthy

### Not done: [TC-003-10] Document node architecture in guides

Update `docs/guides/` with:

- Node group architecture overview
- How to determine which node type for new workloads
- Troubleshooting node scheduling issues

## Future Considerations

### Current Platform Capabilities

For reference, the cluster is already "batteries included" with:

| Capability           | Solution                          | Status |
|----------------------|-----------------------------------|--------|
| L7 Gateway / Ingress | Envoy Gateway                     | Have   |
| Autoscaling          | KEDA (scale-to-zero)              | Have   |
| Observability        | Grafana Cloud + Alloy             | Have   |
| Relational DB        | RDS Aurora Serverless             | Have   |
| Caching              | ElastiCache Redis                 | Have   |
| Secrets              | External Secrets + Pulumi ESC     | Have   |
| Certificates         | cert-manager + Let's Encrypt      | Have   |
| DNS                  | External DNS (Route53)            | Have   |
| IaC                  | Pulumi (layered stacks)           | Have   |
| GitOps               | ArgoCD                            | Have   |
| GPU Compute          | Cluster Autoscaler + KAI + NVIDIA Operator | Have   |
| Private Network      | Tailscale                         | Have   |

### Identified Gaps

#### Service Mesh (East-West Traffic)

Envoy Gateway handles north-south (ingress) but not east-west (service-to-service).

Options when needed:

- **Istio**: Full-featured, complex, resource heavy
- **Linkerd**: Lightweight, simpler, lower overhead
- **Cilium Service Mesh**: eBPF-based, if already using Cilium CNI

Recommendation: Linkerd for simplicity, unless specific Istio features needed.

#### Storage (RWX and Model Caching)

Current gp2 StorageClass only supports ReadWriteOnce.

| Use Case | Solution | Cost |
|----|----|----|
| Devcontainers (shared workspace) | EFS StorageClass | ~$0.30/GB/mo |
| Model weights (read-heavy) | S3 Mountpoint or EFS | Varies |
| Fast ephemeral | Instance store on GPU nodes | Free (ephemeral) |

Recommendation: Add EFS StorageClass for RWX workloads.

#### Backup/DR

- RDS: Automated backups (already configured)
- Cluster state: No Velero or equivalent
- PVs: Would need Velero or EBS snapshots

Recommendation: Add Velero if cluster-level DR needed.

### Data Analytics Layer (considered, not built)

A future data platform layer was considered but was not part of this migration, and was never built:

#### Components Under Consideration

| Component | Purpose | Resource Needs |
|----|----|----|
| Redpanda | Kafka-compatible streaming | 3 brokers × 2-4 vCPU × 8-16GB |
| Bento/Benthos | Stream processing, ETL | 2-3 workers × 500m × 1GB |
| S3 (Parquet) | Long-term storage | Egress only, no cluster compute |
| RDS | Metrics/metadata storage | Already provisioned in cloud layer |
| ClickHouse | OLAP queries | 1-3 nodes × 4-8 vCPU × 16-32GB |
| DuckDB | Embedded analytics | In-process, lightweight |

#### Resource Estimates

| Tier | Components               | CPU      | RAM   |
|------|--------------------------|----------|-------|
| MVP  | Redpanda (small) + Bento | ~8 vCPU  | ~27GB |
| Full | \+ ClickHouse (single)   | ~16 vCPU | ~60GB |

#### Recommended Approach

Add a dedicated `data-platform` node group when ready:

``` yaml
data-platform:
  ami_type: AL2023_ARM_64_STANDARD
  instance_types: [m7g.2xlarge]  # 8 vCPU, 32GB
  capacity_type: ON_DEMAND
  desired: 2, min: 1, max: 3
  labels:
    node.jamandtea.net/node-type: data-platform
```

Estimated cost: +$490/mo for 2-node HA (on-demand list price, January 2026)

#### Why Separate Node Group?

- Redpanda and ClickHouse benefit from dedicated resources
- Avoids noisy neighbor issues with platform services
- Can scale data layer independently
- All components support ARM64

#### Alternative: Managed Services

For initial experimentation, consider:

- Redpanda Cloud (managed Kafka-compatible)
- ClickHouse Cloud (managed OLAP)

Higher per-unit cost but no cluster overhead. Good for validating use cases before committing to self-hosted infrastructure.

## Questions

### DECIDED Keep HA for platform nodes with 2x Graviton

Scale arm-platform to 2x m7g.xlarge minimum.

Rationale:

- Cost difference (~$0.12/hr, ~$87/mo) is not significant
- Operational risk of single-node platform outweighs savings
- GPU costs dominate the budget anyway
- Maintains same HA posture as current 2x m6i.large setup

### DECIDED Run Kepler on x86 only if ARM incompatible

If Kepler doesn't support ARM64, configure DaemonSet with nodeSelector for amd64.

Rationale:

- Energy metrics are nice-to-have, not critical
- x86 node will still provide energy data for GPU management workloads
- Avoids blocking migration on Kepler ARM support
- Can revisit if Kepler adds ARM support later

### DECIDED Use m7g.xlarge over m7g.large

m7g.xlarge (4 vCPU, 16GB) provides:

- Headroom for local Prometheus
- Room for additional platform services
- ~58 pod capacity vs 29 on .large

Cost difference (~$0.04/hr) is negligible vs operational benefits.
