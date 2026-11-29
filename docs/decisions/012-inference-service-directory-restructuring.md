# 012 - Inference Service Directory Restructuring

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Implemented
- **Created:** 2026-03-28
- **Last modified:** 2026-03-28

> **Status (snapshot 2026-06):** Implemented: TC-012-01 to 05, i.e. `gitops/inference/` with per-engine SGLang and vLLM bases, per-model overlays and the `inference-services` ApplicationSet. The published tree keeps two example models per engine (`qwen35-9b`, `qwen35-27b`); the other models listed here were trimmed for the release. `repoURL` is shown as `your-org`: point it at your fork of [the public repo](https://github.com/jamandtea-preserves/tcluster).

## Summary

Restructure inference service definitions from a flat `gitops/services/` layout into a dedicated `gitops/inference/` directory using Kustomize components with shared per-engine bases. This reduces duplication (~90% boilerplate today), establishes a documented pattern for adding new models and engines, and separates inference concerns from general cluster services.

A new `inference-services` ApplicationSet replaces the auto-discovery of inference services from the main `dev-services` ApplicationSet.

## Motivation

### Current State

11 inference services (6 SGLang, 5 vLLM) live in `gitops/services/` alongside non-inference services (homepage, litellm, bifrost, etc.). Each service is a complete copy of ~150 lines of manifests with only ~5 fields varying per model:

| Field         | Example Values                          |
|---------------|-----------------------------------------|
| MODEL_PATH    | `Qwen/Qwen3.5-27B-FP8`                  |
| Memory        | 32Gi (small), 48Gi (24B+)               |
| Engine args   | `--tool-call-parser`, `--max-model-len` |
| minReplicas   | 0 (scale-to-zero) or 1 (always-on)      |
| Extra volumes | Chat template configmap (gemma2 only)   |

The `tailscale-service.yaml` is 100% boilerplate — only the service name changes. The `overlays/dev/kustomization.yaml` is identical across all 11 services.

### Problems

1.  **Adding a new model requires copying ~6 files** and carefully editing names in multiple places. Error-prone and tedious.
2.  **Changes to common patterns require 11 edits** — e.g., fixing the metrics port required touching every service.
3.  **Inference services have different concerns** from general services (GPU scheduling, KServe, scale-to-zero, model cache PVCs) but share a flat namespace with homepage, MLflow, etc.
4.  **No documented pattern** for adding new models or inference engines.

### Goals

- Reduce per-model boilerplate to ~20 lines (patches only)
- Document the pattern for adding new models and engines
- Separate inference from general services in the directory structure
- Support adding new inference engines beyond SGLang and vLLM
- Maintain ArgoCD auto-discovery via a dedicated ApplicationSet

## Design

### Directory Structure

``` example
gitops/inference/
├── sglang/
│   ├── base/
│   │   ├── inferenceservice.yaml       # SGLang defaults (runtime, common env, volumes)
│   │   ├── tailscale-service.yaml      # Template — name set via kustomize namePrefix/patches
│   │   └── kustomization.yaml
│   ├── deepseek-r1-14b/
│   │   └── kustomization.yaml          # ~20 lines: patches for MODEL_PATH, memory, args
│   ├── gemma2-9b/
│   │   ├── kustomization.yaml          # patches + extra configmap resource
│   │   └── chat-template-configmap.yaml
│   ├── mistral-small-24b/
│   │   └── kustomization.yaml
│   ├── qwen35-9b/
│   │   └── kustomization.yaml
│   ├── qwen35-27b/
│   │   └── kustomization.yaml          # patches + minReplicas: 1 override
│   └── qwen35-35b-a3b/
│       └── kustomization.yaml
├── vllm/
│   ├── base/
│   │   ├── inferenceservice.yaml       # vLLM defaults
│   │   ├── tailscale-service.yaml
│   │   └── kustomization.yaml
│   ├── deepseek-r1-14b/
│   │   └── kustomization.yaml
│   ├── mistral-small-24b/
│   │   └── kustomization.yaml
│   ├── qwen35-9b/
│   │   └── kustomization.yaml
│   ├── qwen35-27b/
│   │   └── kustomization.yaml
│   └── qwen35-35b-a3b/
│       └── kustomization.yaml
└── <future-engine>/
    ├── base/ ...
    └── <model>/ ...
```

### Engine Base (shared per engine)

Each engine base contains the full InferenceService template with sensible defaults. Per-model directories patch only what differs.

#### SGLang Base `inferenceservice.yaml`

Contains the complete InferenceService with:

- `runtime: sglang`
- `inference-engine: sglang` label
- Default memory: 32Gi
- Default minReplicas: 0
- Model cache PVC mount
- GPU tolerations and node selector
- Placeholder `MODEL_PATH` env var (patched per model)

#### vLLM Base `inferenceservice.yaml`

Same structure but with:

- `runtime: vllm`
- `inference-engine: vllm` label
- Default args: `--enable-auto-tool-choice`

#### Tailscale Service Template

The base `tailscale-service.yaml` uses a generic name. Each model's `kustomization.yaml` uses `namePrefix` or `patches` to set the correct service name, hostname annotation, and selector.

### Per-Model Overlay

Each model directory contains a single `kustomization.yaml` that references the engine base and applies patches. Example for `sglang/qwen35-27b/`:

``` yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization

resources:
  - ../base

namespace: kserve

labels:
  - includeSelectors: true
    pairs:
      app.kubernetes.io/part-of: sglang-qwen35-27b
      tcluster.jamandtea.net/model: qwen35-27b

patches:
  # Set model-specific fields on InferenceService
  - target:
      kind: InferenceService
    patch: |-
      - op: replace
        path: /metadata/name
        value: sglang-qwen35-27b
      - op: replace
        path: /spec/predictor/minReplicas
        value: 1
      - op: replace
        path: /spec/predictor/model/args
        value:
          - "--tool-call-parser"
          - "qwen3_coder"
      - op: replace
        path: /spec/predictor/model/env/0/value
        value: "Qwen/Qwen3.5-27B-FP8"
      - op: replace
        path: /spec/predictor/model/resources/requests/memory
        value: "48Gi"
  # Set tailscale service name and hostname
  - target:
      kind: Service
      name: inference-tailscale
    patch: |-
      - op: replace
        path: /metadata/name
        value: sglang-qwen35-27b-tailscale
      - op: replace
        path: /metadata/annotations/tailscale.com~1hostname
        value: sglang-qwen35-27b-dev-tcluster
      - op: replace
        path: /spec/selector/app
        value: isvc.sglang-qwen35-27b-predictor
```

Models with default values (minReplicas=0, memory=32Gi) need even fewer patches.

### ApplicationSet

A new `inference-services` ApplicationSet discovers model directories:

``` yaml
apiVersion: argoproj.io/v1alpha1
kind: ApplicationSet
metadata:
  name: inference-services
  namespace: argocd
spec:
  goTemplate: true
  generators:
    - git:
        repoURL: https://github.com/your-org/tcluster
        revision: main
        directories:
          - path: gitops/inference/*/[!base]*
            exclude: false
          - path: gitops/inference/*/base
            exclude: true
  template:
    metadata:
      name: '{{ index (splitList "/" .path.path) 2 }}-{{ index (splitList "/" .path.path) 3 }}-dev'
      namespace: argocd
      labels:
        tcluster.jamandtea.net/component: inference
    spec:
      source:
        repoURL: https://github.com/your-org/tcluster
        targetRevision: main
        path: '{{.path.path}}'
      destination:
        server: https://kubernetes.default.svc
        namespace: kserve
      syncPolicy:
        automated:
          prune: true
          selfHeal: true
```

The generator discovers `gitops/inference/{engine}/{model}` directories (excluding `base/`). The Application name combines engine and model: e.g., `sglang-qwen35-27b-dev`.

### How to Add a New Model

1.  Choose the engine (`sglang/`, `vllm/`, or create a new engine base)
2.  Create `gitops/inference/{engine}/{model-slug}/kustomization.yaml`
3.  Set patches for: name, MODEL_PATH, memory (if not 32Gi), args, minReplicas (if not 0)
4.  Commit and push — the ApplicationSet auto-discovers and deploys

**Minimal example** for a new SGLang model with defaults:

``` yaml
# gitops/inference/sglang/llama-4-scout/kustomization.yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization

resources:
  - ../base

namespace: kserve

labels:
  - includeSelectors: true
    pairs:
      app.kubernetes.io/part-of: sglang-llama-4-scout
      tcluster.jamandtea.net/model: llama-4-scout

patches:
  - target:
      kind: InferenceService
    patch: |-
      - op: replace
        path: /metadata/name
        value: sglang-llama-4-scout
      - op: replace
        path: /spec/predictor/model/env/0/value
        value: "meta-llama/Llama-4-Scout-17B-16E-Instruct"
  - target:
      kind: Service
      name: inference-tailscale
    patch: |-
      - op: replace
        path: /metadata/name
        value: sglang-llama-4-scout-tailscale
      - op: replace
        path: /metadata/annotations/tailscale.com~1hostname
        value: sglang-llama-4-scout-dev-tcluster
      - op: replace
        path: /spec/selector/app
        value: isvc.sglang-llama-4-scout-predictor
```

### How to Add a New Inference Engine

1.  Create `gitops/inference/{engine}/base/` with:
    - `inferenceservice.yaml` — KServe InferenceService with engine-specific defaults (runtime name, default args, labels)
    - `tailscale-service.yaml` — Generic template with placeholder name
    - `kustomization.yaml` — References the above resources
2.  Create a corresponding `ClusterServingRuntime` in `gitops/platform/kserve-runtimes/`
3.  Add a `ServiceMonitor` in `gitops/platform/inference-metrics/` with the engine label selector
4.  Add model directories under `gitops/inference/{engine}/{model}/` following the per-model pattern above
5.  The ApplicationSet auto-discovers — no generator changes needed

### Migration Plan

The migration must handle the running `sglang-qwen35-27b` instance. Strategy:

1.  **Create the new structure** — `gitops/inference/` with bases and model overlays
2.  **Create the new ApplicationSet** — `inference-services` in `gitops/clusters/dev/`
3.  **Remove inference services from the old path** — Delete `gitops/services/sglang-*/` and `gitops/services/vllm-*/` directories
4.  **Update homepage references** if any point to old service names

The old `dev-services` ApplicationSet will prune the old Applications (triggering resource deletion via finalizer), and the new `inference-services` ApplicationSet will recreate them. For the running `sglang-qwen35-27b`, this means a brief interruption (~1-2 minutes) while the pod is deleted and recreated.

To minimize downtime for the always-on model:

- Option A: Accept the brief interruption (simplest)
- Option B: Remove the finalizer from `sglang-qwen35-27b-dev` before migration, then let the new ApplicationSet adopt the existing resources

## Tasks

Task list frozen at archive. The restructure (TC-012-01 to 05) was done; its markers were set to done during release preparation, without close dates. The guide (TC-012-06) was not written, and this doc's "How to Add" sections stand in for it.

### DONE [TC-012-01] Create SGLang engine base

Create `gitops/inference/sglang/base/` with the shared InferenceService template, Tailscale service template, and kustomization. Extract common fields from the existing `gitops/services/sglang-qwen35-27b/` as the reference implementation.

### DONE [TC-012-02] Create per-model SGLang overlays

Create overlay directories for all 6 SGLang models under `gitops/inference/sglang/`. Each should be a single `kustomization.yaml` with patches for model-specific fields. Verify with `kustomize build` that output matches current manifests.

### DONE [TC-012-03] Create vLLM engine base and overlays

Same as TC-012-01 and TC-012-02 but for vLLM. Create `gitops/inference/vllm/base/` and 5 model overlay directories.

### DONE [TC-012-04] Create inference-services ApplicationSet

Create `gitops/clusters/dev/inference-services.yaml` with a git generator that discovers `gitops/inference/{engine}/{model}` directories. Deploy and verify it creates the expected Applications.

### DONE [TC-012-05] Migrate and remove old service directories

Remove `gitops/services/sglang-*/` and `gitops/services/vllm-*/` directories. Handle the running `sglang-qwen35-27b` migration with minimal downtime. Update any references (homepage, LiteLLM config, docs).

### TODO [TC-012-06] Document the pattern in a guide

Write `docs/guides/NN-adding-inference-models.md` covering:

- How to add a new model to an existing engine
- How to add a new inference engine
- Required labels and conventions
- Testing with `kustomize build` before pushing

## Questions

### DECIDED Keep -dev suffix on ApplicationSet names

Current `dev-services` ApplicationSet generates names like `{service}-dev`. The new `inference-services` set will follow the same convention: `{engine}-{model}-dev`. Matches existing pattern and avoids naming collisions if a prod cluster is added later.

### DECIDED Use JSON patches for all per-model name fields

`namePrefix` only sets `metadata.name` — the hostname annotation and selector still need patches. Using JSON patches for everything is explicit, predictable, and keeps all per-model configuration in one place rather than mixing mechanisms.

### DECIDED Separate bases per engine, not a shared base

SGLang and vLLM differ in runtime name, default args, and label values. A shared base would require more patches per model than separate engine bases save. Each engine also has different arg patterns (SGLang: `--tool-call-parser`, vLLM: `--enable-auto-tool-choice --tool-call-parser --max-model-len`).
