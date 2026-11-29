# tcluster Complete Deploy Runbook

> This runbook is kept close to how it was used on the running cluster. The cluster no longer exists; to bring the published tree up or down, follow [running-it.md](../running-it.md) and replace every placeholder first.

Full deployment procedure for the tcluster infrastructure.

## Overview

This runbook deploys all tcluster infrastructure in the correct dependency order. Use this when:
- Initial cluster setup
- Deploying after a complete teardown
- Migrating to a new region

## Prerequisites

- [ ] Nix shell active (`nix develop` or direnv)
- [ ] Pulumi ESC credentials loaded (check `your-org/tcluster/default` environment)
- [ ] AWS region configured correctly in ESC and code
- [ ] Git working tree is clean (all changes committed)

## Pre-Deploy Checklist

### Verify Region Configuration

```bash
# Check .envrc
grep AWS_DEFAULT_REGION .envrc

# Check Pulumi config files
grep -r "aws:region" infra/*/Pulumi.dev.yaml

# Verify ESC environment (requires Pulumi Cloud access)
pulumi env open your-org/tcluster/default --format json | jq '.values.aws'
```

All should show the target region (e.g., `us-east-1`).

## Procedure

### Phase 1: Cloud Infrastructure

#### 1.1 Deploy Cloud Core (~5 min)

```bash
pulumi up -s your-org/tcluster-cloud-core/dev --yes
```

**Verification:**
```bash
# Confirm VPC in correct region
aws ec2 describe-vpcs --region us-east-1 --filters Name=tag:Name,Values=*tcluster* --query 'Vpcs[].VpcId'
```

#### 1.2 Deploy Cloud Persistence (~10 min)

```bash
pulumi up -s your-org/tcluster-cloud-persistence/dev --yes
```

**Verification:**
```bash
# Confirm RDS cluster
aws rds describe-db-clusters --region us-east-1 --query 'DBClusters[?contains(DBClusterIdentifier, `tcluster`)].DBClusterArn'
```

### Phase 2: Kubernetes Cluster

#### 2.1 Deploy Cluster Core (~15-20 min)

```bash
pulumi up -s your-org/tcluster-cluster-core/dev --yes
```

**Verification:**
```bash
# Confirm EKS cluster region (ARN contains region)
pulumi stack output -s your-org/tcluster-cluster-core/dev cluster_arn

# Update kubeconfig
aws eks update-kubeconfig --name tcluster-dev-cluster --region us-east-1

# Verify cluster access
kubectl get nodes
```

#### 2.2 Deploy Cluster Platform (~10-15 min)

```bash
pulumi up -s your-org/tcluster-cluster-platform/dev --yes
```

**Verification:**
```bash
# Check platform pods
kubectl get pods -n grafana
kubectl get pods -n envoy-gateway-system
kubectl get pods -n external-secrets
kubectl get pods -n cert-manager
```

### Phase 3: GitOps

#### 3.1 Deploy GitOps (~5 min)

```bash
pulumi up -s your-org/tcluster-cluster-gitops/dev --yes
```

**Verification:**
```bash
# Check ArgoCD pods
kubectl get pods -n argocd
```

Log in to ArgoCD over the tailnet with SSO or a named local account. Don't operate on the bootstrap admin password; disable the built-in admin once another login works.

### Phase 4: Post-Deploy Verification

#### 4.1 Cluster Health

```bash
# All nodes ready
kubectl get nodes

# All system pods running
kubectl get pods -n kube-system

# ArgoCD applications synced
kubectl get applications -n argocd
```

#### 4.2 Networking

```bash
# Gateway ready
kubectl get gateways -A

# Certificates issued
kubectl get certificates -A
```

#### 4.3 Secrets

```bash
# External secrets synced
kubectl get externalsecrets -A
```

#### 4.4 Bedrock Access (if applicable)

```bash
# Test Bedrock API access from new region
aws bedrock list-foundation-models --region us-east-1 --query 'modelSummaries[?contains(modelId, `claude`)].modelId' | head -5
```

## Troubleshooting

### Cluster Creation Fails

If EKS cluster creation fails:

```bash
# Check AWS service quotas
aws service-quotas list-service-quotas --service-code eks --region us-east-1

# Check cluster status and the Pulumi update log (Pulumi creates the cluster directly, no CloudFormation stack)
aws eks describe-cluster --name tcluster-dev-cluster --region us-east-1 --query 'cluster.status'
pulumi stack history -s your-org/tcluster-cluster-core/dev
```

### Node Groups Not Joining

```bash
# Check node group status
aws eks describe-nodegroup --cluster-name tcluster-dev-cluster --nodegroup-name <name> --region us-east-1

# Check for capacity issues
aws ec2 describe-instance-type-offerings --region us-east-1 --filters Name=instance-type,Values=g6e.2xlarge
```

### Platform Components Failing

```bash
# Check Helm releases
helm list -A

# Check specific release
helm status <release-name> -n <namespace>

# Get events
kubectl get events -n <namespace> --sort-by='.lastTimestamp'
```

### ArgoCD Sync Issues

```bash
# Check application status
kubectl get applications -n argocd -o wide

# Describe specific app
kubectl describe application <name> -n argocd
```

## Timing Estimates

| Stack | Typical Duration | Max Duration |
|-------|-----------------|--------------|
| cloud-core | 5 min | 10 min |
| cloud-persistence | 10 min | 15 min |
| cluster-core | 15 min | 25 min |
| cluster-platform | 10 min | 20 min |
| cluster-gitops | 5 min | 10 min |
| **Total** | **~45 min** | **~80 min** |
