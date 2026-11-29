# Accessing Services

Snapshot: June 2026.

This guide covers the ways to reach what runs on tcluster: the tailnet, the public gateway,
kubectl and port forwarding.

## The Policy

**Admin UIs and model endpoints are tailnet-only. Only gateway routes with auth are public.**

Every service gets a private Tailscale hostname. A service goes on the public gateway only when
something outside the tailnet has to call it (an external API client, a webhook sender), and then
only with an auth policy attached to its route.

## Access Methods

| Method | Use it for | Requires |
|---|---|---|
| **Tailscale** | Admin UIs, model endpoints, internal APIs | Tailscale client, member of `<your-tailnet>` |
| **Public HTTPS** | Gateway routes that callers outside the tailnet need | DNS, TLS certificate, an auth policy on the route |
| **kubectl** | Cluster management and debugging | ESC access (AWS credentials and kubeconfig) |
| **Port forward** | Temporary local access to anything | kubectl |

## Tailscale Access

### Prerequisites

1. Install the Tailscale client.
2. Join `<your-tailnet>`.
3. Make sure your tailnet ACLs let you reach devices tagged `tag:k8s`.

### How It Works

The Tailscale operator watches for Services with `loadBalancerClass: tailscale` and gives each one
a hostname on the tailnet. Nothing outside the tailnet can reach it.

```yaml
apiVersion: v1
kind: Service
metadata:
  name: my-service-tailscale
  annotations:
    tailscale.com/hostname: "my-service-dev-tcluster"
    tailscale.com/tags: tag:k8s
spec:
  type: LoadBalancer
  loadBalancerClass: tailscale
  selector:
    app.kubernetes.io/name: my-service
  ports:
  - name: http
    port: 80
    targetPort: 8080
```

### Hostnames

Hostnames follow `<service>-<environment>-tcluster`. The ones defined in this repo:

| Service | Tailscale hostname | Defined in |
|---|---|---|
| ArgoCD | `argocd-admin-dev-tcluster` | `infra/tcluster-cluster-gitops` |
| Argo Workflows | `argo-workflows-dev-tcluster` | `gitops/services/argo-workflows` |
| Homepage | `tcluster` | `gitops/services/homepage` |
| Bifrost | `bifrost-dev-tcluster` | `gitops/services/bifrost` |
| Phoenix (opt-in example) | `phoenix-dev-tcluster` | `gitops/examples/phoenix` |
| MLflow | `mlflow-dev-tcluster` | `gitops/services/mlflow` |
| Bento (health and metrics only) | `bento-receiver-dev-tcluster` | `gitops/services/bento-receiver` |
| Each model | `<engine>-<model>-dev-tcluster`, e.g. `sglang-qwen35-9b-dev-tcluster` | `gitops/inference/<engine>/<model>` |

```
http://argocd-admin-dev-tcluster        # ArgoCD
http://argo-workflows-dev-tcluster      # Argo Workflows UI
http://tcluster                        # Homepage portal
http://bifrost-dev-tcluster             # Bifrost API and dashboard
http://phoenix-dev-tcluster             # Phoenix LLM tracing (only if you enable the example)
http://mlflow-dev-tcluster              # MLflow tracking
```

The tailnet is the auth boundary for these. Some of them (Phoenix, the Bifrost dashboard) store
full prompts and responses, so treat tailnet membership as access to that data and set ACLs
accordingly.

## Public HTTPS

### How It Works

1. An **HTTPRoute** attaches to the shared `tcluster-gateway` in `envoy-gateway-system`.
2. **Envoy Gateway** serves it behind an AWS load balancer.
3. **cert-manager** provisions a Let's Encrypt wildcard certificate for `*.dev.example.com`.
4. **external-dns** creates the Route 53 record.
5. A **SecurityPolicy** on the route decides who may call it.

Step 5 is not optional. Any HTTPRoute on the shared gateway is reachable from the internet as soon
as its DNS record exists. [External API Gateway](06-external-api-gateway.md) shows the
`SecurityPolicy` with `apiKeyAuth` we used.

Before you deploy, review every route in your fork and attach an auth policy or remove the route:

```bash
grep -rl 'kind: HTTPRoute' gitops/
```

On a running cluster:

```bash
just kubectl get httproute -A
just kubectl get securitypolicy -A
```

A route that appears in the first list and is not targeted by anything in the second has no
gateway auth.

## ArgoCD Access

### Web UI

Over the tailnet:

```
http://argocd-admin-dev-tcluster
```

### Credentials

ArgoCD creates a bootstrap `admin` account at install. Replace it before anyone else uses the
cluster: configure SSO (ArgoCD's Dex integration supports GitHub and other providers) or named
local accounts, then disable `admin`. The ArgoCD user-management docs cover both.

### ArgoCD CLI

The CLI's core mode talks to the Kubernetes API with your kubeconfig, so it needs no ArgoCD login
and no network path to the ArgoCD server:

```bash
esc run <org>/tcluster/dev -- argocd app list --core
esc run <org>/tcluster/dev -- argocd app sync <app-name> --core
```

The `justfile` also has `just argocd-status` and `just argocd-sync <app>`.

## Monitoring Access

Metrics, logs and traces go to Grafana Cloud (in our setup) through Grafana Alloy. Open your
Grafana stack at `https://<stack>.grafana.net`.

| Source | Metrics |
|---|---|
| Kubernetes | Pod CPU and memory, node resources, API server |
| GPU (DCGM) | GPU utilization, memory, temperature, power |
| SGLang, vLLM | Requests, queue depth, latency, KV cache |
| KAI Scheduler | Queue allocation, pending pods |
| Gateways | Request, token and error counts (see [Bifrost](12-bifrost-inference.md)) |

Useful dashboards:

- **Kubernetes / Compute Resources / Cluster**: overall cluster health
- **NVIDIA DCGM Exporter**: GPU metrics, when GPU nodes are running
- **Node Exporter**: per-node detail

`just dashboard-push` uploads the dashboards kept in the repo.

## kubectl Access

### Through the justfile

```bash
just kubectl get pods -A
just kubectl get nodes
just inference-status          # InferenceServices, GPU pods, GPU nodes
```

The recipes run through `esc run <org>/tcluster/dev`, which supplies the AWS credentials and the
kubeconfig.

### By Hand

```bash
# One command through ESC
esc run <org>/tcluster/dev -- kubectl get pods -A

# Or write the kubeconfig to a file for a long session
pulumi stack output kubeconfig -s <org>/tcluster-cluster-core/dev --show-secrets \
  > /tmp/tcluster-kubeconfig.json
export KUBECONFIG=/tmp/tcluster-kubeconfig.json
kubectl get pods -A
```

The kubeconfig grants cluster access. Don't share or commit the file.

### Common Commands

```bash
just kubectl cluster-info
just kubectl get pods -A -w
just kubectl exec -it <pod-name> -n <namespace> -- /bin/sh
just kubectl logs -f <pod-name> -n <namespace>
```

## Inference Endpoints

Models run as KServe InferenceServices in the `kserve` namespace, one per directory under
`gitops/inference/<engine>/<model>/`. Each gets a tailnet hostname, and Bifrost routes to
them.

### Starting a Model

Models ship at `minReplicas: 0`. At zero replicas a request returns 503, so scale up first. Set
`minReplicas` to 1 in the model's overlay, commit and push:

```yaml
# gitops/inference/sglang/qwen35-9b/kustomization.yaml, in the InferenceService patch
    - op: replace
      path: /spec/predictor/minReplicas
      value: 1
```

ArgoCD syncs the change. The Cluster Autoscaler then adds a GPU node if none has room, and the
engine loads the model from the shared EFS cache. A cold start took us 5 to 25 minutes, depending
on node availability and model size.

```bash
just kubectl wait --for=condition=ready inferenceservice/sglang-qwen35-9b \
  -n kserve --timeout=30m
```

### Calling a Model

Directly, over the tailnet:

```bash
curl http://sglang-qwen35-9b-dev-tcluster/v1/models

curl http://sglang-qwen35-9b-dev-tcluster/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "Qwen/Qwen3.5-9B",
    "messages": [{"role": "user", "content": "Hello!"}]
  }'
```

Through Bifrost, see [Bifrost Inference Gateway](12-bifrost-inference.md).

### Stopping a Model

Set `minReplicas` back to 0 and push. Nothing scales models down automatically in this snapshot,
so a model left at 1 keeps its GPU node running.

For an emergency stop that bypasses git, `just inference-down-all` scales every GPU workload to
zero. ArgoCD runs with self-heal on, so push the matching change to git straight after, or ArgoCD
restores the replicas git still asks for.

## Port Forwarding

For temporary local access to any Service:

```bash
just kubectl port-forward svc/bifrost -n bifrost 8080:8080
```

Port forwarding lasts as long as the terminal session.

## Service Discovery

```bash
# All services
just kubectl get svc -A

# Tailnet services
just kubectl get svc -A -o wide | grep tailscale

# Gateway routes and their auth policies
just kubectl get httproute,securitypolicy -A

# Models
just kubectl get inferenceservices -A
```

## DNS and Certificates

```bash
# external-dns
just kubectl logs -n external-dns -l app.kubernetes.io/name=external-dns --tail=50

# Certificates
just kubectl get certificates -A
just kubectl describe certificate <cert-name> -n <namespace>
```

## Security Notes

1. Admin UIs and model endpoints stay on the tailnet.
2. Every public route carries an auth policy. Prefer one key per client, so you can revoke one
   caller without rotating everyone.
3. kubectl access requires AWS credentials through ESC. Don't share kubeconfig files.
4. Secrets come from External Secrets. Don't put them in manifests.
5. Rotate any client keys you configure on public gateways on a schedule.

## Troubleshooting

### Can't Reach a Tailscale Service

```bash
just kubectl get pods -n tailscale
just kubectl get svc <service-name> -n <namespace>
just kubectl describe svc <service-name> -n <namespace> | grep tailscale
```

Also check that your device is connected to the tailnet and that ACLs allow `tag:k8s`.

### HTTPS Certificate Not Working

```bash
just kubectl get certificates -A
just kubectl describe certificate <cert-name> -n <namespace>
just kubectl logs -n cert-manager -l app=cert-manager
```

### Model Returns 503

```bash
just inference-status
just kubectl describe inferenceservice <name> -n kserve
just kubectl get pods -n kserve
```

A pending pod usually means no GPU node yet; check the Cluster Autoscaler logs and KAI queue
allocation.

### Bifrost Errors

```bash
just kubectl logs -n bifrost -l app.kubernetes.io/name=bifrost
curl http://bifrost-dev-tcluster/health
```

For another organization's tailnet setup, see [Tailscale](10-tailscale.md).

## Next Steps

- [GPU Workloads](04-gpu-workloads.md): running inference with KServe
- [Observability](07-observability.md): Phoenix, gateway telemetry, inference metrics
- [External API Gateway](06-external-api-gateway.md): public routes with auth
- [Operations](03-operations.md): deploy, destroy and manage stacks
