# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
tcluster Cluster Core - Foundational Infrastructure

Creates the foundational infrastructure for tcluster:
- EKS cluster with modern authentication (Access Entries)
- GPU management (NVIDIA GPU Operator + KAI Scheduler)
- Cluster foundations (Prometheus CRDs)

Platform services (networking, monitoring) are deployed separately
by the tcluster-cluster-platform stack.
"""

import json
import pulumi
import pulumi_kubernetes as k8s
import pulumi_aws as aws
import sys
import os

# Add component paths for direct import
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-eks'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-gpu'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-foundations'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-autoscaler'))

from tcluster_cluster_eks import TclusterClusterEKS
from tcluster_cluster_gpu import TclusterClusterGPU
from tcluster_cluster_foundations import TclusterClusterFoundations
from tcluster_cluster_autoscaler import TclusterClusterAutoscaler


def main():
    # Get configuration
    config = pulumi.Config()
    cluster_name = config.get("cluster_name", "tcluster-dev-cluster")
    cluster_version = config.get("cluster_version")  # No default - use EKS latest
    environment = config.get("environment", "dev")

    # Get complex configuration objects
    node_groups = config.get_object("node_groups") or {}
    access_entries = config.get_object("access_entries") or {}
    gpu_config = config.get_object("gpu_config") or {"enabled": True}
    foundations_config = config.get_object("foundations_config") or {"enabled": True}
    autoscaler_config = config.get_object("autoscaler_config") or {"enabled": True}

    # Reference VPC from tcluster-cloud-core stack
    cloud_stack_name = config.get("cloud_stack", "your-org/tcluster-cloud-core/dev")
    cloud_stack = pulumi.StackReference(cloud_stack_name)

    # Get VPC information from cloud stack
    vpc_id = cloud_stack.get_output("vpc_id")
    private_subnet_ids = cloud_stack.get_output("private_subnet_ids")
    public_subnet_ids = cloud_stack.get_output("public_subnet_ids")

    # Create EKS cluster with modern patterns
    cluster = TclusterClusterEKS("tcluster-core-cluster", {
        "cluster_name": cluster_name,
        "cluster_version": cluster_version,
        "vpc_id": vpc_id,
        "private_subnet_ids": private_subnet_ids,
        "public_subnet_ids": public_subnet_ids,
        "node_groups": node_groups,
        "access_entries": access_entries,
        "tags": {
            "Environment": environment,
            "Project": "tcluster-cluster-core",
            "Component": "eks"
        }
    })

    # Create Kubernetes provider for GPU management
    k8s_provider = k8s.Provider(
        "tcluster-core-k8s-provider",
        kubeconfig=cluster.kubeconfig,
        opts=pulumi.ResourceOptions(depends_on=[cluster])
    )

    # Deploy GPU management
    gpu = None
    if gpu_config.get("enabled", True):
        gpu = TclusterClusterGPU(
            "tcluster-core-gpu",
            {
                "cluster": cluster.cluster,
                "provider": k8s_provider,
                "node_groups": node_groups,
                "enable_gpu_operator": gpu_config.get("enable_gpu_operator", True),
                "enable_kai_scheduler": gpu_config.get("enable_kai_scheduler", True),
                "enable_enhanced_monitoring": gpu_config.get("enable_enhanced_monitoring", True),
                "driver_strategy": gpu_config.get("driver_strategy", "pre-installed")
            }
        )

    # Deploy cluster foundations (Prometheus CRDs, etc.)
    foundations = None
    if foundations_config.get("enabled", True):
        foundations = TclusterClusterFoundations(
            "tcluster-core-foundations",
            {
                "k8s_provider": k8s_provider,
                "prometheus_crds_enabled": foundations_config.get("prometheus_crds_enabled", True),
                "prometheus_crds_version": foundations_config.get("prometheus_crds_version", "27.0.0"),
                "kyverno_enabled": foundations_config.get("kyverno_enabled", False)
            }
        )

    # Deploy Cluster Autoscaler for automatic node group scaling
    autoscaler = None
    if autoscaler_config.get("enabled", True):
        # Get AWS region for Cluster Autoscaler configuration
        aws_region = aws.get_region().name

        autoscaler = TclusterClusterAutoscaler(
            "tcluster-core-autoscaler",
            {
                "k8s_provider": k8s_provider,
                "cluster_name": cluster_name,
                "oidc_provider_arn": cluster.oidc_provider_arn,
                "aws_region": aws_region,
                "chart_version": autoscaler_config.get("chart_version", "9.56.0"),
                "scale_down_delay_after_add": autoscaler_config.get("scale_down_delay_after_add", "10m"),
                "scale_down_unneeded_time": autoscaler_config.get("scale_down_unneeded_time", "10m"),
                "max_node_provision_time": autoscaler_config.get("max_node_provision_time", "15m"),
                "scan_interval": autoscaler_config.get("scan_interval", "30s")
            },
            opts=pulumi.ResourceOptions(depends_on=[cluster])
        )

    # Deploy EFS CSI driver as EKS managed addon
    # Required for EFS-backed PersistentVolumes (model cache, application workspaces, etc.)
    efs_csi_config = config.get_object("efs_csi_config") or {"enabled": True}
    efs_csi_addon = None
    if efs_csi_config.get("enabled", True):
        # Get AWS account ID and region for IRSA
        aws_region = aws.get_region().name
        aws_account_id = aws.get_caller_identity().account_id

        # Extract OIDC issuer URL from provider ARN for trust policy
        oidc_provider_arn = cluster.oidc_provider_arn
        oidc_issuer_url = oidc_provider_arn.apply(
            lambda arn: arn.split("oidc-provider/")[-1]
        )

        # Create IRSA role for EFS CSI driver
        efs_csi_trust_policy = oidc_issuer_url.apply(lambda url: json.dumps({
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Principal": {"Federated": f"arn:aws:iam::{aws_account_id}:oidc-provider/{url}"},
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {
                    "StringLike": {
                        f"{url}:sub": "system:serviceaccount:kube-system:efs-csi-*",
                        f"{url}:aud": "sts.amazonaws.com"
                    }
                }
            }]
        }))

        efs_csi_role = aws.iam.Role(
            "efs-csi-driver-role",
            name=f"{cluster_name}-efs-csi-driver",
            description="IAM role for EFS CSI driver via IRSA",
            assume_role_policy=efs_csi_trust_policy,
        )

        aws.iam.RolePolicyAttachment(
            "efs-csi-driver-policy",
            role=efs_csi_role.name,
            policy_arn="arn:aws:iam::aws:policy/service-role/AmazonEFSCSIDriverPolicy",
        )

        efs_csi_addon = aws.eks.Addon(
            "efs-csi-driver",
            cluster_name=cluster_name,
            addon_name="aws-efs-csi-driver",
            addon_version=efs_csi_config.get("addon_version", "v2.3.0-eksbuild.2"),
            service_account_role_arn=efs_csi_role.arn,
            resolve_conflicts_on_create="OVERWRITE",
            resolve_conflicts_on_update="OVERWRITE",
            opts=pulumi.ResourceOptions(depends_on=[cluster]),
        )

    # Deploy EBS CSI driver as EKS managed addon
    # Required for gp2/gp3 EBS-backed PersistentVolumes (buildkitd, etc.)
    # K8s 1.34 redirects the in-tree aws-ebs provisioner to the CSI driver
    ebs_csi_config = config.get_object("ebs_csi_config") or {"enabled": True}
    ebs_csi_addon = None
    if ebs_csi_config.get("enabled", True):
        aws_region = aws.get_region().name
        aws_account_id = aws.get_caller_identity().account_id

        oidc_provider_arn = cluster.oidc_provider_arn
        oidc_issuer_url = oidc_provider_arn.apply(
            lambda arn: arn.split("oidc-provider/")[-1]
        )

        ebs_csi_trust_policy = oidc_issuer_url.apply(lambda url: json.dumps({
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Principal": {"Federated": f"arn:aws:iam::{aws_account_id}:oidc-provider/{url}"},
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {
                    "StringLike": {
                        f"{url}:sub": "system:serviceaccount:kube-system:ebs-csi-*",
                        f"{url}:aud": "sts.amazonaws.com"
                    }
                }
            }]
        }))

        ebs_csi_role = aws.iam.Role(
            "ebs-csi-driver-role",
            name=f"{cluster_name}-ebs-csi-driver",
            description="IAM role for EBS CSI driver via IRSA",
            assume_role_policy=ebs_csi_trust_policy,
        )

        aws.iam.RolePolicyAttachment(
            "ebs-csi-driver-policy",
            role=ebs_csi_role.name,
            policy_arn="arn:aws:iam::aws:policy/service-role/AmazonEBSCSIDriverPolicy",
        )

        ebs_csi_addon = aws.eks.Addon(
            "ebs-csi-driver",
            cluster_name=cluster_name,
            addon_name="aws-ebs-csi-driver",
            addon_version=ebs_csi_config.get("addon_version", "v1.56.0-eksbuild.1"),
            service_account_role_arn=ebs_csi_role.arn,
            resolve_conflicts_on_create="OVERWRITE",
            resolve_conflicts_on_update="OVERWRITE",
            opts=pulumi.ResourceOptions(depends_on=[cluster]),
        )

    # Export core infrastructure outputs for platform stack
    # Pass through VPC information from cloud stack for convenience
    pulumi.export("vpc_id", vpc_id)
    pulumi.export("private_subnet_ids", private_subnet_ids)
    pulumi.export("public_subnet_ids", public_subnet_ids)

    pulumi.export("cluster_name", cluster.cluster_name)
    pulumi.export("cluster_arn", cluster.cluster_arn)
    pulumi.export("cluster_endpoint", cluster.cluster_endpoint)
    pulumi.export("oidc_provider_arn", cluster.oidc_provider_arn)
    pulumi.export("kubeconfig", cluster.kubeconfig)

    # Export GPU management status
    if gpu:
        pulumi.export("gpu_operator_enabled", True)
        pulumi.export("kai_scheduler_enabled", True)
    else:
        pulumi.export("gpu_operator_enabled", False)
        pulumi.export("kai_scheduler_enabled", False)

    # Export foundations status (CRDs available for platform services)
    if foundations:
        pulumi.export("prometheus_crds_ready", foundations.prometheus_crds_ready)
        pulumi.export("prometheus_crds_version", foundations.prometheus_crds_version)
        pulumi.export("foundations_enabled", True)
    else:
        pulumi.export("prometheus_crds_ready", False)
        pulumi.export("foundations_enabled", False)

    # Export Cluster Autoscaler status
    if autoscaler:
        pulumi.export("cluster_autoscaler_enabled", True)
        pulumi.export("cluster_autoscaler_iam_role_arn", autoscaler.iam_role.arn)
    else:
        pulumi.export("cluster_autoscaler_enabled", False)

    # Export EFS CSI driver status
    if efs_csi_addon:
        pulumi.export("efs_csi_driver_enabled", True)
        pulumi.export("efs_csi_driver_version", efs_csi_config.get("addon_version", "v2.3.0-eksbuild.2"))
    else:
        pulumi.export("efs_csi_driver_enabled", False)

    # Export EBS CSI driver status
    if ebs_csi_addon:
        pulumi.export("ebs_csi_driver_enabled", True)
        pulumi.export("ebs_csi_driver_version", ebs_csi_config.get("addon_version", "v1.56.0-eksbuild.1"))
    else:
        pulumi.export("ebs_csi_driver_enabled", False)

    print("tcluster cluster core infrastructure successfully configured!")
    print(f"Configuration: {len(node_groups)} node groups, {len(access_entries)} access entries")
    print(f"GPU Management: {'enabled' if gpu else 'disabled'}")
    print(f"Cluster Autoscaler: {'enabled' if autoscaler else 'disabled'}")
    print(f"EFS CSI Driver: {'enabled' if efs_csi_addon else 'disabled'}")
    print(f"EBS CSI Driver: {'enabled' if ebs_csi_addon else 'disabled'}")
    print("Ready for platform stack deployment!")


if __name__ == "__main__":
    main()
