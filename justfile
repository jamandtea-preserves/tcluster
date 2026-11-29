# justfile
# tcluster infrastructure commands

# ========================
# Variables
# ========================

# ESC environment for infrastructure operations (before cluster exists)
env := "your-org/tcluster/default"

# ESC environment for cluster operations (after cluster exists)
# Use: just kubectl get nodes env=your-org/tcluster/dev
cluster_env := "your-org/tcluster/dev"

# ========================
# Help & Status
# ========================

# Show available commands
default:
    @just --list

# Show environment setup help
env-help:
    @echo "Environment Setup Options:"
    @echo ""
    @echo "Option 1 - Use direnv (recommended):"
    @echo "  cd to project root and direnv will load the environment"
    @echo ""
    @echo "Option 2 - Manual shell entry:"
    @echo "  nix develop"
    @echo "  eval \"\$(just esc-refresh)\""
    @echo ""
    @echo "Option 3 - One-off commands with ESC:"
    @echo "  just aws sts get-caller-identity"
    @echo "  just kubectl get nodes"
    @echo ""
    @echo "Default environment: {{env}}"

# ========================
# Nix/Flake Commands
# ========================

# Enter dev shell (if not using direnv)
shell:
    nix develop

# Update nixpkgs pin
update:
    nix flake update

# Check flake
check:
    nix flake check

# ========================
# ESC Operations
# ========================

# Refresh ESC environment (use with eval)
# Usage: eval "$(just esc-refresh)"
esc-refresh:
    @pulumi env open {{env}} --format shell

# List available ESC environments
esc-list:
    @pulumi env ls

# Check ESC status
esc-status:
    @echo "Pulumi ESC Status:"
    @pulumi env ls 2>/dev/null | head -5 || echo "Not logged in to Pulumi ESC"

# ========================
# AWS Operations
# ========================

# Show current AWS identity
aws-whoami:
    @echo "Current AWS Identity:"
    @aws sts get-caller-identity || echo "No AWS credentials available"

# Run AWS CLI with ESC environment
aws *args:
    @esc run {{env}} -- aws {{args}}

# ========================
# Kubernetes Operations
# ========================

# Run kubectl with ESC environment
kubectl *args:
    @esc run {{cluster_env}} -- kubectl {{args}}

# Run helm with ESC environment
helm *args:
    @esc run {{cluster_env}} -- helm {{args}}

# Show cluster status
cluster-status:
    @echo "tcluster Status:"
    @esc run {{cluster_env}} -- aws sts get-caller-identity | jq -r '"Account: " + .Account + " | Role: " + (.Arn | split("/")[-1])'
    @echo ""
    @echo "Nodes:"
    @esc run {{cluster_env}} -- kubectl get nodes || echo "Cluster not available"

# ========================
# Pulumi Stack Operations
# ========================

# Preview cloud-core changes
cloud-preview:
    @cd infra/tcluster-cloud-core && pulumi preview

# Deploy cloud-core
cloud-up:
    @cd infra/tcluster-cloud-core && pulumi up

# Show cloud-core outputs
cloud-outputs:
    @cd infra/tcluster-cloud-core && pulumi stack output --json | jq .

# Preview cluster-core changes
cluster-preview:
    @cd infra/tcluster-cluster-core && pulumi preview

# Deploy cluster-core
cluster-up:
    @cd infra/tcluster-cluster-core && pulumi up

# Show cluster-core outputs
cluster-outputs:
    @cd infra/tcluster-cluster-core && pulumi stack output --json | jq .

# Preview platform changes
platform-preview:
    @cd infra/tcluster-cluster-platform && pulumi preview

# Deploy platform
platform-up:
    @cd infra/tcluster-cluster-platform && pulumi up

# Show platform outputs
platform-outputs:
    @cd infra/tcluster-cluster-platform && pulumi stack output --json | jq .

# Preview gitops changes
gitops-preview:
    @cd infra/tcluster-cluster-gitops && pulumi preview

# Deploy gitops (ArgoCD)
gitops-up:
    @cd infra/tcluster-cluster-gitops && pulumi up

# Show gitops outputs
gitops-outputs:
    @cd infra/tcluster-cluster-gitops && pulumi stack output --json | jq .

# ========================
# Full Stack Operations
# ========================

# Preview all stacks in order
preview-all:
    @echo "Previewing all stacks..."
    @just cloud-preview
    @just cluster-preview
    @just platform-preview
    @just gitops-preview

# Show status of all stacks
stacks-status:
    @echo "Stack Status:"
    @echo ""
    @echo "cloud-core:"
    @cd infra/tcluster-cloud-core && pulumi stack --show-urns 2>/dev/null | head -5 || echo "  Not initialized"
    @echo ""
    @echo "cluster-core:"
    @cd infra/tcluster-cluster-core && pulumi stack --show-urns 2>/dev/null | head -5 || echo "  Not initialized"
    @echo ""
    @echo "cluster-platform:"
    @cd infra/tcluster-cluster-platform && pulumi stack --show-urns 2>/dev/null | head -5 || echo "  Not initialized"
    @echo ""
    @echo "cluster-gitops:"
    @cd infra/tcluster-cluster-gitops && pulumi stack --show-urns 2>/dev/null | head -5 || echo "  Not initialized"

# ========================
# Component Development
# ========================

# List available components
components-list:
    @echo "Available Components:"
    @find infra/components -name "pyproject.toml" -exec dirname {} \; 2>/dev/null | sed 's|infra/components/||' | sort || echo "No components yet"

# Build a component (setup venv and install)
components-build component:
    @echo "Building component: {{component}}"
    @cd infra/components/{{component}} && uv venv venv --python 3.12
    @cd infra/components/{{component}} && uv pip install -e . -p venv/bin/python
    @echo "Component {{component}} built successfully"

# ========================
# ArgoCD Operations
# ========================

# Get Argo Workflows access token
workflows-token:
    @echo "Argo Workflows Token:"
    @echo "URL: http://argo-workflows-dev-tcluster"
    @echo -n "Bearer Token: "
    @esc run {{cluster_env}} -- sh -c 'SECRET=$(kubectl get sa argo-workflow -n argo-workflows -o jsonpath="{.secrets[0].name}" 2>/dev/null); if [ -n "$SECRET" ]; then kubectl get secret "$SECRET" -n argo-workflows -o jsonpath="{.data.token}" | base64 -d; else kubectl create token argo-workflow -n argo-workflows --duration=720h; fi'
    @echo ""

# ========================
# Inference Services
# ========================

# ArgoCD URL for monitoring (Tailscale)
argocd_url := "http://argocd-admin-dev-tcluster"

# To start or stop a model, set minReplicas in its overlay under
# gitops/inference/<engine>/<model>/ and push; ArgoCD applies it.
# See docs/guides/05-accessing-services.md.

# Show status of all inference services (KServe and raw deployments)
inference-status:
    #!/usr/bin/env bash
    set -euo pipefail

    run_kubectl() {
        local output
        output=$(esc run {{cluster_env}} -- kubectl "$@" 2>&1) || true
        if [ -n "$output" ]; then
            echo "$output"
        else
            echo "  (none)"
        fi
    }

    echo "=== KServe InferenceServices ==="
    run_kubectl get inferenceservices -A -o wide
    echo ""
    echo "=== Inference Deployments ==="
    run_kubectl get deployments -l tcluster.jamandtea.net/gpu-workload=true -A -o wide
    echo ""
    echo "=== GPU Pods ==="
    run_kubectl get pods -l tcluster.jamandtea.net/gpu-workload=true -A -o wide
    echo ""
    echo "=== GPU Nodes ==="
    run_kubectl get nodes -l nvidia.com/gpu.product

# ========================
# Argo Workflows (GPU Lifecycle)
# ========================

# Scale down a workload via Argo Workflow (commits to git)
# Usage: just workflow-scale-down sglang-qwen35-9b manual
workflow-scale-down workload reason="manual":
    #!/usr/bin/env bash
    set -euo pipefail
    if [[ "{{workload}}" == *" "* ]]; then
        echo "ERROR: workload cannot contain spaces: '{{workload}}'"
        echo "Use hyphens instead, e.g.: sglang-qwen35-9b"
        exit 1
    fi
    if [[ "{{reason}}" == *" "* ]]; then
        echo "ERROR: reason cannot contain spaces: '{{reason}}'"
        echo "Use hyphens instead, e.g.: idle-timeout or manual-test"
        exit 1
    fi
    esc run {{cluster_env}} -- argo submit -n argo-workflows \
        --from workflowtemplate/gpu-scale-down \
        -p workload={{workload}} \
        -p reason={{reason}} \
        --wait --log

# Scale up a workload via Argo Workflow (commits to git)
# Usage: just workflow-scale-up sglang-qwen35-9b
workflow-scale-up workload:
    #!/usr/bin/env bash
    set -euo pipefail
    if [[ "{{workload}}" == *" "* ]]; then
        echo "ERROR: workload cannot contain spaces: '{{workload}}'"
        echo "Use hyphens instead, e.g.: sglang-qwen35-9b"
        exit 1
    fi
    esc run {{cluster_env}} -- argo submit -n argo-workflows \
        --from workflowtemplate/gpu-scale-up \
        -p workload={{workload}} \
        --wait --log

# List recent GPU lifecycle workflows
workflow-list:
    @esc run {{cluster_env}} -- argo list -n argo-workflows --prefix gpu-scale

# Get logs from a specific workflow
workflow-logs name:
    @esc run {{cluster_env}} -- argo logs -n argo-workflows {{name}}

# ========================
# Grafana Dashboards
# ========================

# Grafana Cloud instance
grafana_url := "https://your-stack.grafana.net"

# Push all dashboards to Grafana Cloud
# Requires GRAFANA_CLOUD_API_KEY in ESC environment (service account token with Editor role)
dashboard-push:
    #!/usr/bin/env bash
    set -euo pipefail
    API_KEY=$(esc env open {{env}} --format json 2>/dev/null | jq -r '.environmentVariables.GRAFANA_CLOUD_API_KEY // empty')
    if [ -z "$API_KEY" ]; then
        echo "ERROR: GRAFANA_CLOUD_API_KEY not found in ESC environment '{{env}}'"
        echo "Add a Grafana Cloud service account token with Editor role to ESC."
        exit 1
    fi
    for f in observability/dashboards/*.json; do
        echo "Pushing $(basename "$f")..."
        DASHBOARD=$(jq '{dashboard: ., overwrite: true}' "$f")
        HTTP_CODE=$(curl -s -o /dev/null -w '%{http_code}' \
            -X POST "{{grafana_url}}/api/dashboards/db" \
            -H "Authorization: Bearer $API_KEY" \
            -H "Content-Type: application/json" \
            -H "User-Agent: Mozilla/5.0" \
            -d "$DASHBOARD")
        if [ "$HTTP_CODE" = "200" ]; then
            echo "  OK"
        else
            echo "  FAILED (HTTP $HTTP_CODE)"
            curl -s -X POST "{{grafana_url}}/api/dashboards/db" \
                -H "Authorization: Bearer $API_KEY" \
                -H "Content-Type: application/json" \
                -H "User-Agent: Mozilla/5.0" \
                -d "$DASHBOARD" | jq .
        fi
    done

# Push a single dashboard to Grafana Cloud
# Usage: just dashboard-push-one observability/dashboards/bifrost-gateway.json
dashboard-push-one file:
    #!/usr/bin/env bash
    set -euo pipefail
    API_KEY=$(esc env open {{env}} --format json 2>/dev/null | jq -r '.environmentVariables.GRAFANA_CLOUD_API_KEY // empty')
    if [ -z "$API_KEY" ]; then
        echo "ERROR: GRAFANA_CLOUD_API_KEY not found in ESC environment '{{env}}'"
        exit 1
    fi
    echo "Pushing {{file}}..."
    DASHBOARD=$(jq '{dashboard: ., overwrite: true}' "{{file}}")
    curl -s -X POST "{{grafana_url}}/api/dashboards/db" \
        -H "Authorization: Bearer $API_KEY" \
        -H "Content-Type: application/json" \
        -H "User-Agent: Mozilla/5.0" \
        -d "$DASHBOARD" | jq .

# ========================
# ArgoCD Sync
# ========================

# Force ArgoCD hard refresh + sync for an app
# Usage: just argocd-sync bifrost-dev
argocd-sync app:
    @echo "Hard-refreshing ArgoCD app: {{app}}"
    @esc run {{cluster_env}} -- kubectl annotate application "{{app}}" -n argocd \
        argocd.argoproj.io/refresh=hard --overwrite
    @echo "Refresh triggered. Sync will follow automatically."
    @echo "Monitor: esc run {{cluster_env}} -- kubectl get app {{app}} -n argocd -o jsonpath='{.status.sync.status}'"

# Show ArgoCD app sync status for all apps
argocd-status:
    @echo "ArgoCD Application Status:"
    @esc run {{cluster_env}} -- kubectl get applications -n argocd -o custom-columns='NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status,REVISION:.status.sync.revision' 2>/dev/null || echo "ArgoCD not available"

# ========================
# Post-Upgrade Verification
# ========================

# Verify running images match expected versions for Helm-managed components
# Run after any Helm chart upgrade to catch stale images (Helm three-way merge issue)
verify-images:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "=== Verifying Running Images vs Helm Chart Versions ==="
    echo ""
    CHECKS=(
        "kube-system:deployment/cluster-autoscaler-d1ce3fdd-aws-cluster-autoscaler:cluster-autoscaler"
        "keda:deployment/keda-operator:keda-operator"
        "keda:deployment/keda-operator-metrics-apiserver:keda-operator-metrics-apiserver"
        "tailscale:deployment/tailscale-operator:operator"
        "cert-manager:deployment/cert-manager:cert-manager-controller"
        "external-secrets:deployment/external-secrets-b6c9cafd:external-secrets"
        "argocd:deployment/argocd-6d37417d-server:argocd-server"
        "envoy-gateway-system:deployment/envoy-gateway:envoy-gateway"
    )
    fail=0
    for check in "${CHECKS[@]}"; do
        IFS=: read -r ns resource container <<< "$check"
        image=$(esc run {{cluster_env}} -- kubectl get "$resource" -n "$ns" \
            -o jsonpath="{.spec.template.spec.containers[?(@.name==\"$container\")].image}" 2>/dev/null) || image="NOT FOUND"
        printf "  %-60s %s\n" "$ns/$resource" "$image"
    done
    echo ""
    echo "Compare against expected versions in Pulumi components and chart appVersions."

# Recover all OutOfSync/Failed ArgoCD apps
# Clears exhausted retry state and forces git re-fetch
argocd-recover:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "=== ArgoCD Recovery: Clearing failed state and forcing refresh ==="
    echo ""
    # Find apps that are OutOfSync or have failed operations
    APPS=$(esc run {{cluster_env}} -- kubectl get applications -n argocd \
        -o jsonpath='{range .items[?(@.status.sync.status!="Synced")]}{.metadata.name}{"\n"}{end}' 2>/dev/null)
    if [ -z "$APPS" ]; then
        echo "All apps are Synced. Nothing to recover."
        exit 0
    fi
    echo "OutOfSync apps:"
    echo "$APPS" | sed 's/^/  /'
    echo ""
    for app in $APPS; do
        echo "Recovering $app..."
        # Clear failed operation state (resets retry counter)
        esc run {{cluster_env}} -- kubectl -n argocd patch application "$app" \
            --type json -p '[{"op":"remove","path":"/status/operationState"}]' 2>/dev/null || true
        # Force hard refresh to re-fetch git
        esc run {{cluster_env}} -- kubectl -n argocd patch application "$app" \
            --type merge -p '{"metadata":{"annotations":{"argocd.argoproj.io/refresh":"hard"}}}' 2>/dev/null || true
    done
    echo ""
    echo "Recovery triggered. Checking status in 5s..."
    sleep 5
    esc run {{cluster_env}} -- kubectl get applications -n argocd

# ========================
# OTEL Pipeline
# ========================

# Check OTEL pipeline health (Alloy receiver status)
otel-status:
    #!/usr/bin/env bash
    set -euo pipefail
    echo "=== Alloy Receiver Pods ==="
    esc run {{cluster_env}} -- kubectl get pods -n grafana -l app.kubernetes.io/name=alloy-receiver -o wide
    echo ""
    echo "=== Alloy Receiver Service Ports ==="
    esc run {{cluster_env}} -- kubectl get svc alloy-otlp-receiver -n grafana -o jsonpath='{range .spec.ports[*]}{.name}: {.port}{"\n"}{end}'
    echo ""
    echo "=== Recent Alloy Errors (last 20 lines with 'error') ==="
    esc run {{cluster_env}} -- kubectl logs -n grafana -l app.kubernetes.io/name=alloy-receiver --tail=200 2>/dev/null | grep -i error | tail -20 || echo "  (no recent errors)"

# ========================
# Emergency Operations
# ========================

# EMERGENCY: Stop all GPU workloads immediately (bypasses GitOps)
# Use only for cost emergencies or runaway workloads.
# This creates ArgoCD drift: set minReplicas: 0 in the overlays and push afterward.
inference-down-all:
    @echo "============================================"
    @echo "  EMERGENCY: Stopping ALL GPU workloads"
    @echo "============================================"
    @echo ""
    @echo "WARNING: This bypasses GitOps and creates ArgoCD drift."
    @echo "         Set minReplicas: 0 in each model's overlay and push to resolve it."
    @echo ""
    @echo "Scaling down InferenceServices..."
    @esc run {{cluster_env}} -- kubectl get inferenceservices -A --no-headers 2>/dev/null | while read ns name rest; do \
        echo "  $$ns/$$name"; \
        esc run {{cluster_env}} -- kubectl patch inferenceservice "$$name" -n "$$ns" \
            --type=merge -p '{"spec":{"predictor":{"minReplicas":0}}}' 2>/dev/null || true; \
    done
    @echo ""
    @echo "Scaling down Deployments..."
    @esc run {{cluster_env}} -- kubectl scale deployment -l tcluster.jamandtea.net/gpu-workload=true --replicas=0 -A 2>/dev/null || true
    @echo ""
    @echo "Done. GPU nodes will terminate after pods are removed."
    @echo ""
    @echo "NEXT STEPS:"
    @echo "  1. Set minReplicas: 0 in each affected overlay under gitops/inference/"
    @echo "     and push, to resolve the ArgoCD drift."
    @echo "  2. Or manually revert the git files if this was unintended."
