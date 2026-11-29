# tcluster Architecture

> **Pre-design-014 snapshot:** describes the all-spot g6e tier and the deprecated `node.jamandtea.net/node-type` label. The GPU watchdog was suspended at archive. See the [capacity timeline](../timeline.md) and [design 014](../decisions/014-workload-placement-labels-taints.md).

This guide explains the Pulumi layers of tcluster and how the pieces fit together. For all seven
layers, including what is deployed from git, see [How It's Built](../../README.md#how-its-built).

## Overview

tcluster is an AWS EKS-based compute cluster for development, inference, and related workloads. It uses a layered Pulumi architecture where each layer builds on the previous one.

```
┌─────────────────────────────────────────────────────────────┐
│                    tcluster-cluster-gitops                   │
│                         (ArgoCD)                             │
├─────────────────────────────────────────────────────────────┤
│                   tcluster-cluster-platform                  │
│     (Monitoring, Networking, Secrets, KServe, KEDA)          │
├─────────────────────────────────────────────────────────────┤
│                    tcluster-cluster-core                     │
│       (EKS, Node Groups, GPU Operator, Autoscaler)           │
├─────────────────────────────────────────────────────────────┤
│              tcluster-cloud-core / persistence               │
│                   (VPC, DNS, RDS, S3)                        │
└─────────────────────────────────────────────────────────────┘
```

## Layer 1: Cloud Core

**Stacks**:
- `your-org/tcluster-cloud-core/dev` - VPC, networking, DNS
- `your-org/tcluster-cloud-persistence/dev` - RDS, stateful resources

This layer provides foundational AWS resources:

| Resource | Details |
|----------|---------|
| VPC | 10.2.0.0/16 across 3 availability zones |
| Route 53 | `dev.example.com` hosted zone |
| NAT Gateways | For private subnet internet access |
| RDS (Aurora Serverless v2) | PostgreSQL for Bifrost, MLflow and optional Phoenix storage |

## Layer 2: Cluster Core

**Stack**: `your-org/tcluster-cluster-core/dev`

Creates the EKS cluster and compute resources:

| Component | Purpose |
|-----------|---------|
| EKS Cluster | Kubernetes control plane (v1.34) |
| ARM Platform Nodes | Graviton4 instances for platform services |
| CPU General Nodes | x86 instances for GPU management |
| GPU Spot Nodes | Scale 0→4 on demand for inference |
| GPU Operator | NVIDIA drivers, DCGM exporter |
| KAI Scheduler | GPU-aware workload scheduling |
| Cluster Autoscaler | Node group scaling (EKS managed) |
| Prometheus CRDs | ServiceMonitor, PodMonitor definitions |

### Node Groups

**ARM Platform Nodes** (always running):
- Instance: m7g.xlarge (Graviton4, 4 vCPU, 16GB RAM)
- Architecture: ARM64
- Capacity: ON_DEMAND
- Scaling: 2 nodes (min 2, max 3)
- Purpose: Platform services (monitoring, networking, ArgoCD)
- Cost: ~20% savings vs x86

**CPU General Nodes** (always running):
- Instance: m6i.2xlarge (8 vCPU, 32GB RAM)
- Architecture: x86_64
- Capacity: ON_DEMAND
- Scaling: 1 node (min 1, max 2)
- Purpose: GPU management plane, x86-only workloads

**GPU Spot Nodes** (scale to zero):
- Instances: g6e.2xlarge, g6e.4xlarge (L40S GPU, 48GB VRAM)
- Architecture: x86_64
- Capacity: SPOT
- Scaling: 0-4 nodes
- Purpose: ML inference (SGLang, vLLM)
- Labels: `node.jamandtea.net/node-type: gpu-spot`

## Layer 3: Cluster Platform

**Stack**: `your-org/tcluster-cluster-platform/dev`

Deploys platform services on top of the cluster:

| Component | Purpose |
|-----------|---------|
| **Monitoring** | Grafana Cloud integration (metrics, logs, traces) |
| **Envoy Gateway** | API gateway with TLS termination |
| **cert-manager** | Automatic Let's Encrypt certificates |
| **external-dns** | Automatic Route 53 DNS record management |
| **Tailscale Operator** | Private network access to services |
| **External Secrets** | Pulumi ESC integration for secrets |
| **KEDA** | Event-driven pod autoscaling (scale-to-zero) |
| **KServe** | Inference serving with stable endpoints |

### Networking Flow

```
Internet → Route 53 → ALB → Envoy Gateway → Services
                              ↓
                         TLS termination
                         (cert-manager)

Tailscale → Tailscale Operator → Services (private access)
```

### Inference Architecture

```
Request → Bifrost → KServe InferenceService → SGLang Pod
                              ↓
                         KEDA monitors metrics
                         (scale to 0 after 90min idle;
                          designed, no ScaledObjects
                          active at archive)
                              ↓
                         Cluster Autoscaler
                         (scale GPU nodes 0→N)
```

## Layer 4: GitOps

**Stack**: `your-org/tcluster-cluster-gitops/dev`

Deploys ArgoCD for GitOps-based application management:

| Component | Purpose |
|-----------|---------|
| ArgoCD | GitOps controller |
| ApplicationSet | Auto-discovers services in `gitops/services/` |
| Bootstrap Apps | Self-managing application definitions |

ArgoCD manages applications defined in the `gitops/` directory, enabling:
- Declarative application deployment
- Automatic sync from Git
- Rollback capabilities
- Per-service namespaces (namespace = service name)

## Pulumi ESC Environments

Secrets and configuration are managed through Pulumi ESC:

| Environment | Purpose | When Available |
|-------------|---------|----------------|
| `tcluster/default` | AWS creds, Grafana, Tailscale tokens | Always |
| `tcluster/dev` | Imports default + kubeconfig | After cluster-core deployed |

**Important**: The `dev` environment won't work until `tcluster-cluster-core/dev` has been deployed and exported its kubeconfig.

## Stack Dependencies

```
tcluster-cloud-core/dev
        ↓ (StackReference: VPC, DNS zone)
tcluster-cluster-core/dev
        ↓ (StackReference: kubeconfig, OIDC provider)
tcluster-cluster-platform/dev
        ↓ (Kubernetes APIs: CRDs, namespaces)
tcluster-cluster-gitops/dev
```

Each stack exports outputs that downstream stacks consume via StackReference.

## Directory Structure

```
infra/
├── components/                       # Reusable Pulumi components
│   ├── tcluster-cluster-eks/         # EKS cluster component
│   ├── tcluster-cluster-gpu/         # GPU operator + KAI scheduler
│   ├── tcluster-cluster-kserve/      # KServe inference serving
│   ├── tcluster-cluster-keda/        # KEDA autoscaling
│   ├── tcluster-cluster-autoscaler/  # Cluster Autoscaler
│   ├── tcluster-cluster-foundations/
│   ├── tcluster-cluster-monitoring/
│   ├── tcluster-cluster-networking/
│   ├── tcluster-cluster-secrets/
│   ├── tcluster-cluster-tailnet-services/
│   └── tcluster-cluster-argo/
├── tcluster-cloud-core/              # Layer 1 cloud resources
├── tcluster-cloud-persistence/       # Layer 1 stateful resources
├── tcluster-cluster-core/            # Layer 2 assembly
├── tcluster-cluster-platform/        # Layer 3 assembly
└── tcluster-cluster-gitops/          # Layer 4 assembly

gitops/
├── platform/                         # Platform manifests (KServe runtimes)
│   ├── kserve/                       # KServe standalone manifests
│   └── kserve-runtimes/              # ClusterServingRuntimes (SGLang)
├── inference/                        # One overlay per model, per engine (SGLang, vLLM)
└── services/                         # Shared services
    ├── bifrost/                      # LLM gateway
    └── ...                           # MLflow, Argo Workflows, event pipeline, BuildKit, Homepage
```

## Cost Structure

us-east-1 on-demand list prices at time of writing (early 2026), not a bill; check current pricing.

| Component | Monthly Cost (approx) |
|-----------|----------------------|
| EKS Control Plane | $73 |
| ARM Platform Nodes (2x m7g.xlarge) | $180 |
| CPU General Node (1x m6i.2xlarge) | $140 |
| NAT Gateway | $35 |
| ALB | $22 |
| RDS (Aurora Serverless, when active) | $0.12/ACU-hour |
| GPU Nodes (spot, when running) | $0.80-1.40/hr |

GPU nodes scale to zero when not in use, so GPU costs are usage-based.
ARM nodes provide ~20% savings over equivalent x86.

## Key Technologies

| Layer | Technology | Purpose |
|-------|------------|---------|
| IaC | Pulumi (Python) | Infrastructure as Code |
| Cluster | AWS EKS 1.34 | Kubernetes |
| Ingress | Envoy Gateway | Gateway API L7 routing |
| Inference | KServe + SGLang | Model serving |
| Autoscaling | KEDA + Cluster Autoscaler | Pod + Node scaling |
| Monitoring | Grafana Cloud | Metrics, logs, traces |
| Secrets | Pulumi ESC | Centralized secret management |
| GitOps | ArgoCD | Application deployment |
| VPN | Tailscale | Private access |

## Next Steps

- [Getting Started](02-getting-started.md) - Set up your environment
- [Common Operations](03-operations.md) - Deploy, destroy, manage stacks
- [GPU Workloads](04-gpu-workloads.md) - Running ML inference with KServe
- [Accessing Services](05-accessing-services.md) - ArgoCD, Tailscale, kubectl
- [Observability](07-observability.md) - optional Phoenix, gateway telemetry, inference metrics
- [Model Cache](08-model-cache.md) - EFS shared model cache
- [Event Pipeline](14-event-pipeline.md) - HTTP and Redis Streams to S3, through Bento
- [Design 014](../decisions/014-workload-placement-labels-taints.md) - Current node labels, taints and scheduling scheme
