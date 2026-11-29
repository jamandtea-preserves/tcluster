# 008 - EFS Model Cache for GPU Inference Workloads

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Implemented (validation and cleanup not done)
- **Created:** 2026-03-05
- **Last modified:** 2026-03-05

> **Status (snapshot 2026-06):** Implemented: the EFS filesystem (owned by `tcluster-cloud-core`), the StorageClass and PVC, and the cache mount in InferenceService pods (TC-008-01 to 03). Not done: the spot-preemption validation (TC-008-04) and a cache cleanup mechanism (TC-008-05).

## Summary

Add a shared EFS-backed model cache so that inference pods (SGLang, vLLM) don't re-download multi-gigabyte model weights from HuggingFace on every restart or spot preemption. First boot downloads as usual; every subsequent start uses the cached weights, cutting cold-start time from 5-15 minutes to seconds.

## Motivation

Every time a GPU pod starts—whether from a fresh deployment, a spot instance reclamation, or a rolling update—it downloads the full model weights from HuggingFace Hub. For our current model lineup on L40S GPUs:

| Model                   | Size (approx) | Download Time |
|-------------------------|---------------|---------------|
| Qwen3.5-9B (BF16)       | ~18 GB        | 3-5 min       |
| DeepSeek-R1-Distill-14B | ~28 GB        | 5-8 min       |
| Mistral-Small-24B-FP8   | ~24 GB        | 5-8 min       |
| Qwen3.5-27B-FP8         | ~27 GB        | 5-10 min      |

This creates several problems:

1.  **Slow cold starts.** Spot preemption → new node → re-download → 10+ min before the model serves requests. With startup probe timeouts at 20 min, large models sometimes fail the probe and enter crash loops.

2.  **Wasted bandwidth.** The same weights are downloaded repeatedly across pods and nodes. With 4-8 inference services, this is 100-200 GB of redundant downloads per cluster churn event.

3.  **HuggingFace rate limits.** Frequent large downloads risk hitting HF Hub rate limits, especially from the same IP range.

4.  **Rolling update deadlocks.** New pods can't start until old pods release GPUs, but startup takes so long that the deployment times out.

## Design

### Option A: EFS Shared Cache (Recommended)

Use Amazon EFS as a shared, persistent model cache mounted into all inference pods.

#### Architecture

    ┌─────────────────────────────────────┐
    │           Amazon EFS                 │
    │  (Regional, cross-AZ, ReadWriteMany) │
    │                                     │
    │  /models/                            │
    │    hub/                              │
    │      models--Qwen--Qwen3.5-9B/      │
    │      models--deepseek-ai--...        │
    │      models--nm-testing--...         │
    └──────────┬──────────┬───────────────┘
               │          │
    ┌──────────┴──┐  ┌────┴──────────┐
    │ GPU Node A  │  │ GPU Node B    │
    │ (us-east-1a)│  │ (us-east-1b)  │
    │             │  │               │
    │ sglang-9b   │  │ vllm-27b      │
    │ vllm-24b    │  │ sglang-14b    │
    └─────────────┘  └───────────────┘

#### How It Works

1.  Create an EFS filesystem in the tcluster VPC
2.  Create mount targets in each subnet used by GPU nodes
3.  Define a StorageClass, PersistentVolume, and PersistentVolumeClaim
4.  Mount the PVC in each InferenceService pod at `/root/.cache/huggingface` (the default `HF_HOME` path used by both SGLang and vLLM)
5.  First pod to request a model downloads it to EFS; all subsequent pods find the cached snapshot and skip download

#### EFS Configuration

- **Throughput mode:** Elastic (burst up to 10 GiB/s, pay per use)
- **Performance mode:** General Purpose (sufficient for sequential reads)
- **Storage class:** Standard initially; enable Intelligent-Tiering to automatically move cold models to Infrequent Access ($0.025/GB/month)
- **Encryption:** At rest (default KMS key)
- **Security group:** Allow NFS (port 2049) from GPU node security group

#### Cost Estimate

us-east-1 list price at time of writing (March 2026); check current pricing.

| Item                  | Amount     | Monthly Cost  |
|-----------------------|------------|---------------|
| Standard storage      | ~100 GB    | $30.00       |
| IA storage (after 7d) | ~100 GB    | $2.50        |
| Elastic throughput    | ~200 GB/mo | $0.80        |
| **Total (with IA)**   |            | **~$3-5/mo** |

With Intelligent-Tiering, rarely-used models auto-move to IA tier. Active models stay in Standard for fast access.

#### Kubernetes Resources

StorageClass (dynamic or static provisioning):

> Note: this sample uses dynamic provisioning (`provisioningMode: efs-ap`), but the decision below settled on static provisioning: one PV/PVC on a single access point shared by every inference pod. As built (`infra/tcluster-cluster-platform`), `efs-model-cache` is a static class with one PV on the filesystem and one shared PVC; a separate `efs-dynamic` class uses `efs-ap` for workloads that want their own access point.

``` yaml
apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: efs-model-cache
provisioner: efs.csi.aws.com
parameters:
  provisioningMode: efs-ap
  fileSystemId: fs-XXXXXXXX
  directoryPerms: "755"
  basePath: "/models"
mountOptions:
  - tls
```

PVC (shared across all inference pods):

``` yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: model-cache
  namespace: kserve
spec:
  accessModes:
    - ReadWriteMany
  storageClassName: efs-model-cache
  resources:
    requests:
      storage: 200Gi  # EFS is elastic; this is a soft limit
```

InferenceService changes (each service adds volume mount):

``` yaml
spec:
  predictor:
    model:
      storageUri: ""  # Disable KServe's built-in model download
      env:
        - name: HF_HOME
          value: "/model-cache/hub"
    volumes:
      - name: model-cache
        persistentVolumeClaim:
          claimName: model-cache
    volumeMounts:
      - name: model-cache
        mountPath: /model-cache
```

#### Tradeoffs

- **Pro:** Cross-AZ, ReadWriteMany, persistent across node churn
- **Pro:** EFS CSI driver already installed in tcluster
- **Pro:** No changes to SGLang/vLLM code—just mount the right path
- **Pro:** Negligible cost ($3-5/month)
- **Con:** First read from EFS is slower than local NVMe (~500 MB/s vs ~3 GB/s)
- **Con:** Adds AWS resource dependency (EFS filesystem + mount targets)
- **Con:** Concurrent writes from multiple pods to same model could race (mitigated by HF Hub's atomic snapshot mechanism)

### Option B: S3 + Mountpoint for Amazon S3

Use the S3 CSI driver (Mountpoint) to mount an S3 bucket as a POSIX filesystem.

#### How It Works

1.  Create an S3 bucket for model weights
2.  Install the S3 CSI driver (not currently in tcluster)
3.  Mount as a read-only filesystem in inference pods
4.  Pre-populate bucket with model weights via a one-time job

#### Tradeoffs

- **Pro:** Cheapest storage ($0.023/GB/month Standard, $0.004/GB Glacier IR)
- **Pro:** No mount targets needed, truly regional
- **Con:** Requires installing a new CSI driver
- **Con:** Read performance is lower than EFS for sequential loads
- **Con:** Not a real filesystem—no writes from pods, must pre-populate
- **Con:** Models need to be manually synced when updating versions

### Option C: hostPath with Node DaemonSet

Cache models on node-local NVMe storage and pre-warm with a DaemonSet.

#### How It Works

1.  DaemonSet runs on GPU nodes, downloads models to `/opt/model-cache/`
2.  Inference pods mount `/opt/model-cache` via hostPath
3.  Models are available instantly (local NVMe speed)

#### Tradeoffs

- **Pro:** Fastest possible read speed (local NVMe)
- **Pro:** No additional AWS resources
- **Con:** Re-downloads on every new spot node (defeats the purpose for spot)
- **Con:** hostPath has security implications (pod escapes)
- **Con:** DaemonSet competes for disk space with system
- **Con:** Must manage which models are cached on which nodes

### Comparison Matrix

| Criteria              | EFS (A)      | S3 Mountpoint (B) | hostPath (C) |
|-----------------------|--------------|-------------------|--------------|
| Survives spot preempt | Yes          | Yes               | No           |
| Cross-AZ              | Yes          | Yes               | N/A          |
| First load speed      | ~500 MB/s    | ~200 MB/s         | ~3 GB/s      |
| Ongoing cost          | ~$3-5/mo    | ~$2-3/mo         | $0          |
| New infra needed      | EFS + mounts | S3 + CSI driver   | DaemonSet    |
| Already have driver   | Yes          | No                | N/A          |
| Write from pods       | Yes          | No                | Yes          |
| Complexity            | Low          | Medium            | Medium       |

## Decision

**Option A: EFS Shared Cache** is the recommended approach.

Rationale:

1.  EFS CSI driver is already installed—lowest friction to implement
2.  Cross-AZ persistence solves the spot preemption problem directly
3.  ReadWriteMany allows any pod to populate the cache naturally
4.  Cost is negligible ($3-5/month)
5.  No changes to inference engine code or container images

The ~500 MB/s sequential read from EFS is slower than local NVMe but still loads a 27 GB model in ~54 seconds—dramatically better than a 5-10 minute download.

## Tasks

Task list frozen at archive; open items were not carried out.

Implementation tasks with IDs in format `[TC-008-XX]`.

### DONE [TC-008-01] Create EFS filesystem in Pulumi

Add an EFS filesystem resource to `tcluster-cloud-core` (or `tcluster-cluster-platform`).

- Create the filesystem with Elastic throughput, General Purpose mode
- Enable encryption at rest
- Create mount targets in each private subnet used by GPU nodes
- Security group: allow NFS (2049) from GPU node SG
- Enable Intelligent-Tiering lifecycle policy (Standard → IA after 7 days)
- Export filesystem ID as a stack output for downstream consumption

### DONE [TC-008-02] Create StorageClass and PVC for model cache

Add Kubernetes resources to gitops (or Pulumi platform layer):

- StorageClass `efs-model-cache` using `efs.csi.aws.com` provisioner
- PVC `model-cache` in `kserve` namespace with `ReadWriteMany` access mode
- Verify the PVC binds successfully

### DONE [TC-008-03] Mount model cache in InferenceService pods

Update all InferenceService manifests to mount the shared PVC:

- Add volume and volumeMount for `/model-cache`
- Set `HF_HOME=/model-cache/hub` environment variable
- Verify SGLang and vLLM both respect the `HF_HOME` override
- Test that first pod downloads to EFS and second pod reuses cache

### TODO [TC-008-04] Validate cache behavior under spot preemption

Not done at archive.

End-to-end test:

- Start a model, confirm it downloads to EFS
- Simulate spot preemption (drain node or scale down)
- Confirm replacement pod starts using cached weights (seconds, not minutes)
- Verify startup probe passes quickly

### TODO [TC-008-05] Add cache cleanup mechanism

Not done at archive.

Prevent unbounded cache growth:

- Option: CronJob that removes model snapshots not used in N days
- Option: Rely on EFS Intelligent-Tiering + manual cleanup
- Document the cleanup strategy chosen

## Questions

### DECIDED Which Pulumi layer should own the EFS filesystem?

`tcluster-cloud-core` owns the EFS filesystem, mount targets, and security groups (it's a fundamental cloud/VPC resource). The filesystem ID is exported as a stack output. Downstream layers (platform or gitops) consume it for StorageClass/PVC.

This follows the existing pattern: cloud-core owns VPC, subnets, and security groups; the EFS filesystem is the same tier of resource.

### DECIDED Should we use static or dynamic EFS provisioning?

**Static provisioning.** One PV/PVC pointing to a single EFS access point, shared by all inference pods.

Dynamic provisioning (`efs-ap` mode) auto-creates a separate access point per PVC, giving each consumer its own isolated directory. That's useful for multi-tenant isolation but defeats the purpose here — we want every pod to read from the same cache so a model downloaded by sglang-9b is reusable by vllm-9b.

### DECIDED How to handle concurrent first-downloads of the same model?

*Closed: 2026-03-05*

If two pods start simultaneously and both try to download the same model to the shared cache, HuggingFace Hub's snapshot mechanism should handle this (atomic symlink swap). Need to verify this works correctly over NFS/EFS.

[DECIDED]: Trust HuggingFace Hub's atomic snapshot mechanism (symlink swap). HF Hub is designed to handle concurrent access. Verify in testing during TC-008-04.

### DECIDED KServe volume mount compatibility

KServe `InferenceService` supports `volumes` and `volumeMounts` in the predictor spec. Verified in KServe docs and existing tcluster manifests.

KServe Standard mode (which we use) allows arbitrary volumes. No blockers.
