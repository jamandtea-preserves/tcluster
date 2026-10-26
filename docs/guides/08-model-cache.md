# EFS Model Cache

> **Snapshot: June 2026.** The GPU watchdog mentioned here was suspended at archive. See the
> [capacity timeline](../timeline.md).

This guide covers the shared EFS-backed model cache that accelerates inference pod startup by caching HuggingFace model weights across restarts and spot preemptions.

## Overview

Every inference pod (SGLang, vLLM) needs to load model weights before serving requests. Without caching, each pod downloads weights from HuggingFace Hub on every start -- taking 3-15 minutes depending on model size. The EFS model cache stores downloaded weights on a shared filesystem so that only the first pod downloads; all subsequent pods reuse the cached weights.

| Model | Size | Without Cache | With Cache |
|-------|------|---------------|------------|
| Qwen3.5-9B | ~18 GB | 3-5 min download | ~36 sec from EFS |
| DeepSeek-R1-Distill-14B | ~28 GB | 5-8 min download | ~56 sec from EFS |
| Mistral-Small-24B-FP8 | ~24 GB | 5-8 min download | ~48 sec from EFS |
| Qwen3.5-27B-FP8 | ~27 GB | 5-10 min download | ~54 sec from EFS |

## How It Works

```
┌──────────────────────────────────────────────┐
│              Amazon EFS                       │
│  (Regional, cross-AZ, ReadWriteMany)          │
│                                              │
│  /models/hub/                                │
│    models--Qwen--Qwen3.5-9B/                 │
│    models--deepseek-ai--DeepSeek-R1-.../      │
│    models--nm-testing--Mistral-Small-.../      │
└──────────┬──────────────┬────────────────────┘
           │              │
    ┌──────┴──────┐ ┌─────┴──────────┐
    │ GPU Node A  │ │ GPU Node B     │
    │ sglang-9b   │ │ vllm-27b       │
    └─────────────┘ └────────────────┘
```

1. **Pulumi creates** an EFS filesystem in `tcluster-cloud-core` with mount targets in each private subnet
2. **Pulumi creates** a StorageClass, PersistentVolume, and PersistentVolumeClaim in `tcluster-cluster-platform`
3. **Each InferenceService** mounts the PVC at `/model-cache` and sets `HF_HOME=/model-cache/hub`
4. **First pod** to request a model downloads it to EFS via HuggingFace Hub
5. **Subsequent pods** find the cached snapshot and skip the download entirely

The cache persists across spot preemptions, node replacements, and rolling updates. Any pod on any GPU node in any AZ can read cached models.

## EFS Configuration

| Setting | Value | Rationale |
|---------|-------|-----------|
| Throughput mode | Elastic | Burst up to 10 GiB/s, pay per use |
| Performance mode | General Purpose | Sufficient for sequential model reads |
| Encryption | At rest (default KMS) + in transit (TLS mount) | Security baseline |
| Lifecycle | Standard -> Infrequent Access after 7 days | Rarely-used models auto-tier down |
| Security group | NFS (2049) from VPC CIDR | GPU nodes access via NFS over TLS |

**Estimated cost:** $3-5/month (mostly IA storage after models tier down; us-east-1 list price at time of writing, March 2026; check current pricing).

## Kubernetes Resources

| Resource | Name | Namespace | Purpose |
|----------|------|-----------|---------|
| StorageClass | `efs-model-cache` | (cluster-scoped) | EFS CSI provisioner config |
| PersistentVolume | `efs-model-cache` | (cluster-scoped) | Points to EFS filesystem |
| PersistentVolumeClaim | `model-cache` | `kserve` | Shared claim for all inference pods |

All InferenceService manifests reference the `model-cache` PVC:

```yaml
spec:
  predictor:
    model:
      env:
        - name: HF_HOME
          value: "/model-cache/hub"
      volumeMounts:
        - name: model-cache
          mountPath: /model-cache
    volumes:
      - name: model-cache
        persistentVolumeClaim:
          claimName: model-cache
```

## Verifying the Cache

### Check PVC is Bound

```bash
just kubectl get pvc -n kserve model-cache
# Should show STATUS: Bound
```

### Check a Pod Is Using the Cache

```bash
# Start an inference service
# Set the model overlay minReplicas to 1, then commit and sync (see guide 04)

# Once the pod is running, check the mount
just kubectl exec -n kserve -l serving.kserve.io/inferenceservice=sglang-qwen35-9b \
  -- ls /model-cache/hub/

# Check HF_HOME is set
just kubectl exec -n kserve -l serving.kserve.io/inferenceservice=sglang-qwen35-9b \
  -- env | grep HF_HOME
```

### Verify Cache Reuse After Restart

1. Start a model and wait for it to become Ready
2. Stop the model: set its overlay minReplicas to 0, then commit and sync
3. Start it again: set its overlay minReplicas to 1, then commit and sync
4. Watch the pod logs -- it should skip the download phase:
   ```bash
   just kubectl logs -n kserve -l serving.kserve.io/inferenceservice=sglang-qwen35-9b -f
   ```

### Check Cache Contents

```bash
# Exec into any running inference pod to see cached models
just kubectl exec -n kserve -l serving.kserve.io/inferenceservice=sglang-qwen35-9b \
  -- du -sh /model-cache/hub/models--*
```

## Troubleshooting

### PVC Not Binding

```bash
# Check PVC events
just kubectl describe pvc model-cache -n kserve

# Check PV exists
just kubectl get pv efs-model-cache

# Check StorageClass
just kubectl get storageclass efs-model-cache
```

Common causes:
- EFS filesystem not created yet (check `tcluster-cloud-core` stack)
- Mount targets not in the right subnets
- Security group not allowing NFS (port 2049) from GPU nodes

### Pod Can't Mount Volume

```bash
# Check pod events for mount errors
just kubectl describe pod <pod-name> -n kserve | grep -A 10 Events

# Check EFS CSI driver is running
just kubectl get pods -n kube-system -l app.kubernetes.io/name=aws-efs-csi-driver
```

### Model Download Still Happening

If a pod downloads despite cached weights:
- The model version may have been updated on HuggingFace Hub
- A different model variant is being requested
- Check `HF_HOME` is set correctly: `just kubectl exec <pod> -n kserve -- env | grep HF_HOME`

## Key Files

| File | Purpose |
|------|---------|
| `infra/components/tcluster-cloud-efs/tcluster_cloud_efs.py` | EFS filesystem, mount targets, security group |
| `infra/tcluster-cloud-core/__main__.py` | Creates EFS component, exports filesystem ID |
| `infra/tcluster-cluster-platform/__main__.py` | Creates StorageClass, PV, PVC |
| `gitops/inference/sglang/base/inferenceservice.yaml` | Volume mount + HF_HOME in SGLang services |
| `gitops/inference/vllm/base/inferenceservice.yaml` | Volume mount + HF_HOME in vLLM services |

## Design Reference

For full design rationale and alternatives considered, see [design 008](../decisions/008-efs-model-cache.md).

## Next Steps

- [GPU Workloads](04-gpu-workloads.md) -- Running inference with KServe
- [Observability](07-observability.md) -- Monitoring inference performance
- [Architecture](01-architecture.md) -- Understanding the cluster layers
