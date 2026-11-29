# tcluster Complete Destroy Runbook

> This runbook is kept close to how it was used on the running cluster. The cluster no longer exists; to bring the published tree up or down, follow [running-it.md](../running-it.md) and replace every placeholder first.

Full teardown procedure for the tcluster infrastructure.

## Overview

This runbook destroys all tcluster infrastructure in the correct dependency order. Use this when:
- Migrating to a new region
- Completely decommissioning the cluster
- Starting fresh after infrastructure drift

## Prerequisites

- [ ] Nix shell active (`nix develop` or direnv)
- [ ] Pulumi ESC credentials loaded
- [ ] AWS CLI configured with appropriate permissions
- [ ] kubectl access to the cluster (if still running)

## Procedure

### Phase 1: Pre-Destroy Preparation

#### 1.1 Scale Down GPU Workloads

```bash
# Scale all inference services to zero
just inference-down-all

# Verify no GPU pods running
kubectl get pods -n kserve
```

#### 1.2 Backup Critical Outputs (Optional)

```bash
# Create backup directory
mkdir -p /tmp/tcluster-backup

# Export stack outputs
for stack in cloud-core cloud-persistence cluster-core cluster-platform cluster-gitops; do
  pulumi stack output -s your-org/tcluster-${stack}/dev --json > /tmp/tcluster-backup/${stack}-outputs.json 2>/dev/null || true
done
```

### Phase 2: Destroy Stacks

Stacks must be destroyed in reverse dependency order.

#### 2.1 Destroy GitOps (~2 min)

```bash
pulumi destroy -s your-org/tcluster-cluster-gitops/dev --yes
```

**Expected behavior:** ArgoCD and applications are removed.

#### 2.2 Destroy Platform (~15-20 min)

```bash
pulumi destroy -s your-org/tcluster-cluster-platform/dev --yes
```

**High-risk resources that may hang:**
- Grafana Alloy (finalizers)
- External Secrets (finalizers)
- Cert-Manager (certificate finalizers)
- Gateway API (gateway finalizers)

**If stuck > 10 minutes, see Troubleshooting.**

#### 2.3 Destroy Cluster Core (~25-30 min)

```bash
pulumi destroy -s your-org/tcluster-cluster-core/dev --yes
```

**Expected behavior:**
- GPU node groups take longest (spot instance termination)
- EKS cluster deletion follows node group cleanup

#### 2.4 Destroy Cloud Persistence (~5 min)

```bash
pulumi destroy -s your-org/tcluster-cloud-persistence/dev --yes
```

**Expected behavior:** RDS cluster and ElastiCache deleted.

#### 2.5 Destroy Cloud Core (~5 min)

```bash
pulumi destroy -s your-org/tcluster-cloud-core/dev --yes
```

**Expected behavior:** VPC and networking resources removed.

### Phase 3: Verification

```bash
# Check for orphaned resources
REGION="us-east-1"  # your region

# VPCs
aws ec2 describe-vpcs --region $REGION --filters Name=tag:Name,Values=*tcluster*

# Load Balancers
aws elbv2 describe-load-balancers --region $REGION | jq '.LoadBalancers[] | {Name: .LoadBalancerName}'

# EKS Clusters
aws eks list-clusters --region $REGION

# RDS Clusters
aws rds describe-db-clusters --region $REGION --query 'DBClusters[?contains(DBClusterIdentifier, `tcluster`)]'
```

## Troubleshooting

### Finalizers Blocking Deletion

Remove finalizers from stuck resources:

```bash
# KServe InferenceServices
kubectl patch inferenceservice --all -n kserve -p '{"metadata":{"finalizers":null}}' --type=merge

# Alloy (Grafana monitoring)
kubectl patch alloy --all -n grafana -p '{"metadata":{"finalizers":null}}' --type=merge

# External Secrets
kubectl patch externalsecret --all -A -p '{"metadata":{"finalizers":null}}' --type=merge
kubectl patch clustersecretstore --all -p '{"metadata":{"finalizers":null}}' --type=merge

# Cert-Manager
kubectl patch certificate --all -A -p '{"metadata":{"finalizers":null}}' --type=merge
kubectl patch clusterissuer --all -p '{"metadata":{"finalizers":null}}' --type=merge

# Gateway API
kubectl patch gateway --all -A -p '{"metadata":{"finalizers":null}}' --type=merge
kubectl patch httproute --all -A -p '{"metadata":{"finalizers":null}}' --type=merge
```

After removing finalizers, refresh and retry:

```bash
pulumi refresh -s your-org/tcluster-<stack>/dev --yes
pulumi destroy -s your-org/tcluster-<stack>/dev --yes
```

### Orphaned AWS Resources

#### Load Balancers

```bash
# List orphaned ELBs
aws elbv2 describe-load-balancers --region $REGION | jq '.LoadBalancers[] | {Name: .LoadBalancerName, ARN: .LoadBalancerArn}'

# Delete (use ARN from above)
aws elbv2 delete-load-balancer --load-balancer-arn <ARN> --region $REGION
```

#### ENIs (Network Interfaces)

```bash
# Find orphaned ENIs in VPC
VPC_ID="<vpc-id>"
aws ec2 describe-network-interfaces --region $REGION \
  --filters Name=vpc-id,Values=$VPC_ID \
  | jq '.NetworkInterfaces[] | {Id: .NetworkInterfaceId, Status: .Status, Description: .Description}'

# Delete available ENIs
aws ec2 delete-network-interface --network-interface-id <eni-id> --region $REGION
```

#### Security Groups

```bash
# List security groups in VPC
aws ec2 describe-security-groups --region $REGION \
  --filters Name=vpc-id,Values=$VPC_ID \
  | jq '.SecurityGroups[] | {Id: .GroupId, Name: .GroupName}'

# Delete (except default)
aws ec2 delete-security-group --group-id <sg-id> --region $REGION
```

#### EKS Node Groups Stuck

```bash
# Force delete stuck node group
aws eks delete-nodegroup \
  --cluster-name tcluster-dev-cluster \
  --nodegroup-name <NAME> \
  --region $REGION
```

### Pulumi State Issues

If Pulumi state is out of sync with AWS:

```bash
# Refresh state to match reality
pulumi refresh -s your-org/tcluster-<stack>/dev --yes

# Then retry destroy
pulumi destroy -s your-org/tcluster-<stack>/dev --yes
```

## Timing Estimates

| Stack | Typical Duration | Max Duration |
|-------|-----------------|--------------|
| cluster-gitops | 2 min | 5 min |
| cluster-platform | 15 min | 30 min |
| cluster-core | 25 min | 45 min |
| cloud-persistence | 5 min | 10 min |
| cloud-core | 5 min | 10 min |
| **Total** | **~50 min** | **~100 min** |
