# The Application Contract

What an application running on tcluster can assume is there, written as interfaces (Kubernetes
objects, labels, endpoints) rather than products. If you build an application against these
interfaces, it runs on tcluster; if you swap in a different implementation of a row, it runs
elsewhere.

| # | Capability | What the application can assume | tcluster provides it with | Elsewhere |
|---|---|---|---|---|
| 1 | GPU nodes | A pod that requests `nvidia.com/gpu` lands on a node with working drivers and device plugin | GPU node groups + NVIDIA GPU Operator | Any NVIDIA device plugin setup |
| 2 | Hardware by need | Nodes carry `nvidia.com/gpu.memory` and `nvidia.com/gpu.product`; select with node affinity on a VRAM range | GPU Operator labels (decision 014) | The same labels from GPU Operator or Node Feature Discovery |
| 3 | GPU from zero | A pending GPU pod eventually gets a node; idle GPU nodes go away | Cluster Autoscaler on zero-sized node groups | Karpenter, or fixed GPU nodes |
| 4 | Fair sharing | `schedulerName: kai-scheduler`, a `kai.scheduler/queue` label and a PriorityClass decide who gets scarce GPUs | KAI Scheduler; queues critical / standard / backfill | The default scheduler plus PriorityClasses; or Kueue or Volcano |
| 5 | Shared model cache | A ReadWriteMany volume of model weights, mounted by every pod that needs them | EFS, StorageClass `efs-model-cache` | Any RWX StorageClass (NFS, Filestore, CephFS) |
| 6 | Workspace volumes | Dynamically provisioned RWX volumes, one per user or workspace | EFS, StorageClass `efs-dynamic` | Any RWX StorageClass |
| 7 | Object storage | S3 API access from pods, without static keys | S3 + IAM roles for service accounts | An S3-compatible store with credentials in a Secret |
| 8 | Batch and training jobs | Argo Workflows; templates request GPUs like any pod | Argo Workflows | Install Argo Workflows |
| 9 | Secrets | `ExternalSecret` objects resolve against a named `ClusterSecretStore` | External Secrets Operator reading Pulumi ESC | Plain Secrets, or External Secrets with any backend |
| 10 | Private access | A Service annotated for the tailnet gets a stable private hostname | Tailscale operator (`loadBalancerClass: tailscale`) | ClusterIP and port-forward, or an internal Ingress |
| 11 | Public routes | Gateway API `HTTPRoute`s on a shared Gateway, with auth by policy | Envoy Gateway + `SecurityPolicy`, cert-manager, external-dns | Any Gateway API implementation |
| 12 | Cache and queues | A Redis endpoint | ElastiCache | Redis in the cluster |
| 13 | Experiment tracking | An MLflow tracking URL | MLflow on Aurora and S3 | Any MLflow server |
| 14 | Metrics and traces | `ServiceMonitor`s are scraped; an OTLP endpoint takes traces | Prometheus Operator CRDs + Grafana Alloy | Prometheus Operator and any OTLP collector |
| 15 | Images | A registry the cluster can pull from; optional in-cluster builds | ECR; BuildKit | Any registry |
| 16 | Delivery | An ArgoCD `Application` pointing at the application's repo | ArgoCD | `kubectl apply -k` |
| 17 | LLM access | One OpenAI-compatible URL for in-cluster and hosted models | Bifrost | Any OpenAI-compatible endpoint |

## Conventions

- **Label prefixes** such as `tcluster.jamandtea.net/` and `node.jamandtea.net/` are only names.
  Keep them or rename them consistently.
- **Pods created at runtime follow the same rules.** A pod created by an application's own service
  (rows 2, 4, 5, 10) is labelled and scheduled exactly like one from git.
- **One namespace per application**, with its RBAC scoped to that namespace, and to Argo Workflows
  if it submits jobs.
