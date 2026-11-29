#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster Autoscaler Component

Manages AWS Cluster Autoscaler for EKS clusters. Cluster Autoscaler monitors
pending pods and automatically adjusts the desired capacity of Auto Scaling
Groups to accommodate workloads.

Key features:
- Auto-discovery mode: finds ASGs tagged for the cluster
- IRSA integration for secure AWS API access
- ARM64 affinity for cost optimization (runs on Graviton nodes)
- Scale-down configuration to avoid premature node removal

Dependencies:
- ASGs must be tagged with:
  - k8s.io/cluster-autoscaler/enabled=true
  - k8s.io/cluster-autoscaler/{cluster_name}=owned
"""

from typing import Dict, Any, Optional
import json
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_aws as aws
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs


# IAM policy document for Cluster Autoscaler
CLUSTER_AUTOSCALER_POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "DescribeResources",
            "Effect": "Allow",
            "Action": [
                "autoscaling:DescribeAutoScalingGroups",
                "autoscaling:DescribeAutoScalingInstances",
                "autoscaling:DescribeLaunchConfigurations",
                "autoscaling:DescribeScalingActivities",
                "autoscaling:DescribeTags",
                "ec2:DescribeImages",
                "ec2:DescribeInstanceTypes",
                "ec2:DescribeLaunchTemplateVersions",
                "ec2:GetInstanceTypesFromInstanceRequirements",
                "eks:DescribeNodegroup"
            ],
            "Resource": "*"
        },
        {
            "Sid": "ModifyASG",
            "Effect": "Allow",
            "Action": [
                "autoscaling:SetDesiredCapacity",
                "autoscaling:TerminateInstanceInAutoScalingGroup"
            ],
            "Resource": "*",
            "Condition": {
                "StringEquals": {
                    "aws:ResourceTag/k8s.io/cluster-autoscaler/enabled": "true"
                }
            }
        }
    ]
}


class TclusterClusterAutoscaler(ComponentResource):
    """
    TCLUSTER Cluster Autoscaler Component

    Deploys AWS Cluster Autoscaler for EKS, enabling automatic node group
    scaling based on pending pod resource requests. Uses auto-discovery
    mode to find ASGs tagged for the cluster.

    Features:
    - IRSA-based authentication (no long-lived credentials)
    - Auto-discovery of tagged ASGs
    - ARM64 scheduling preference for cost optimization
    - Configurable scale-down behavior
    """

    def __init__(self,
                 name: str,
                 args: Optional[Dict[str, Any]] = None,
                 opts: Optional[ResourceOptions] = None):
        """
        Initialize the TCLUSTER Cluster Autoscaler component.

        Args:
            name: The name of this component instance
            args: Component configuration arguments
                - k8s_provider: Kubernetes provider for the cluster
                - cluster_name: EKS cluster name (required)
                - oidc_provider_arn: OIDC provider ARN for IRSA (required)
                - aws_region: AWS region (required)
                - chart_version: Helm chart version (default: "9.56.0")
                - namespace: Namespace for deployment (default: "kube-system")
                - scale_down_delay_after_add: Time to wait after scale-up (default: "10m")
                - scale_down_unneeded_time: Time before scaling down unneeded node (default: "10m")
                - max_node_provision_time: Max time to wait for node to become ready (default: "15m")
                - scan_interval: How often to re-evaluate cluster state (default: "30s")
            opts: Pulumi resource options
        """

        super().__init__("tcluster-cluster:autoscaler:TclusterClusterAutoscaler", name, None, opts)

        args = args or {}

        # Required configuration
        self.k8s_provider = args.get("k8s_provider")
        self.cluster_name = args.get("cluster_name")
        self.oidc_provider_arn = args.get("oidc_provider_arn")
        self.aws_region = args.get("aws_region")

        if not self.cluster_name:
            raise ValueError("cluster_name is required")
        if not self.oidc_provider_arn:
            raise ValueError("oidc_provider_arn is required")
        if not self.aws_region:
            raise ValueError("aws_region is required")

        # Optional configuration with sensible defaults
        self.chart_version = args.get("chart_version", "9.56.0")
        self.namespace_name = args.get("namespace", "kube-system")
        self.scale_down_delay_after_add = args.get("scale_down_delay_after_add", "10m")
        self.scale_down_unneeded_time = args.get("scale_down_unneeded_time", "10m")
        self.max_node_provision_time = args.get("max_node_provision_time", "15m")
        self.scan_interval = args.get("scan_interval", "30s")

        # Create IRSA role for Cluster Autoscaler
        self.iam_role = self._create_irsa_role(name)

        # Deploy Cluster Autoscaler via Helm
        self.helm_release = self._deploy_cluster_autoscaler(name)

        # Export component outputs
        self.register_outputs({
            "namespace": self.namespace_name,
            "chart_version": self.chart_version,
            "iam_role_arn": self.iam_role.arn
        })

    def _create_irsa_role(self, name: str) -> aws.iam.Role:
        """
        Create IAM role with OIDC trust policy for Cluster Autoscaler.

        Returns:
            IAM role for IRSA
        """

        # Build trust policy for the service account
        assume_role_policy = self.oidc_provider_arn.apply(
            lambda arn: self._build_trust_policy(arn)
        )

        # Create IAM role
        role = aws.iam.Role(
            f"{name}-role",
            name=Output.from_input(self.cluster_name).apply(
                lambda cn: f"{cn}-cluster-autoscaler"
            ),
            description="IAM role for Cluster Autoscaler via IRSA",
            assume_role_policy=assume_role_policy.apply(json.dumps),
            opts=ResourceOptions(parent=self)
        )

        # Create and attach policy
        policy = aws.iam.Policy(
            f"{name}-policy",
            name=Output.from_input(self.cluster_name).apply(
                lambda cn: f"{cn}-cluster-autoscaler-policy"
            ),
            description="Policy for Cluster Autoscaler to manage ASGs",
            policy=json.dumps(CLUSTER_AUTOSCALER_POLICY),
            opts=ResourceOptions(parent=role)
        )

        aws.iam.RolePolicyAttachment(
            f"{name}-policy-attachment",
            role=role.name,
            policy_arn=policy.arn,
            opts=ResourceOptions(parent=role)
        )

        return role

    def _build_trust_policy(self, oidc_arn: str) -> Dict[str, Any]:
        """Build OIDC trust policy for the Cluster Autoscaler service account."""

        # Extract OIDC provider URL from ARN
        # ARN format: arn:aws:iam::ACCOUNT:oidc-provider/oidc.eks.REGION.amazonaws.com/id/CLUSTER_ID
        oidc_url = oidc_arn.split("oidc-provider/")[-1]

        return {
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Principal": {
                    "Federated": oidc_arn
                },
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {
                    "StringEquals": {
                        f"{oidc_url}:sub": f"system:serviceaccount:{self.namespace_name}:cluster-autoscaler",
                        f"{oidc_url}:aud": "sts.amazonaws.com"
                    }
                }
            }]
        }

    def _deploy_cluster_autoscaler(self, name: str) -> Release:
        """
        Deploy Cluster Autoscaler using Helm.

        Returns:
            Helm release for Cluster Autoscaler
        """

        return Release(
            "cluster-autoscaler",
            k8s.helm.v3.ReleaseArgs(
                chart="cluster-autoscaler",
                version=self.chart_version,
                namespace=self.namespace_name,
                repository_opts=RepositoryOptsArgs(
                    repo="https://kubernetes.github.io/autoscaler"
                ),
                values={
                    # Pin image tag explicitly — Helm's three-way merge can
                    # preserve stale appVersion-derived tags across chart upgrades
                    "image": {
                        "tag": "v1.35.0",
                    },
                    # Auto-discovery mode - finds ASGs with proper tags
                    "autoDiscovery": {
                        "clusterName": self.cluster_name,
                        "enabled": True
                    },
                    # AWS configuration
                    "awsRegion": self.aws_region,
                    # IRSA configuration - use service account with role annotation
                    "rbac": {
                        "serviceAccount": {
                            "create": True,
                            "name": "cluster-autoscaler",
                            "annotations": {
                                "eks.amazonaws.com/role-arn": self.iam_role.arn
                            }
                        }
                    },
                    # Scaling behavior
                    "extraArgs": {
                        # Disabled: GPU spot nodes should land wherever capacity
                        # exists, not rebalance across AZs. Rebalancing terminates
                        # working GPU nodes (long model-load startup) to chase AZ
                        # symmetry that spot workloads don't need.
                        "balance-similar-node-groups": False,
                        "skip-nodes-with-system-pods": False,
                        "scale-down-delay-after-add": self.scale_down_delay_after_add,
                        "scale-down-unneeded-time": self.scale_down_unneeded_time,
                        "max-node-provision-time": self.max_node_provision_time,
                        "scan-interval": self.scan_interval,
                        "expander": "least-waste"
                    },
                    # Resource limits - minimal footprint
                    "resources": {
                        "requests": {
                            "cpu": "25m",
                            "memory": "64Mi"
                        },
                        "limits": {
                            "cpu": "200m",
                            "memory": "256Mi"
                        }
                    },
                    # Prefer ARM64 nodes for cost optimization
                    "affinity": {
                        "nodeAffinity": {
                            "preferredDuringSchedulingIgnoredDuringExecution": [{
                                "weight": 100,
                                "preference": {
                                    "matchExpressions": [{
                                        "key": "kubernetes.io/arch",
                                        "operator": "In",
                                        "values": ["arm64"]
                                    }]
                                }
                            }]
                        }
                    }
                },
                wait_for_jobs=True,
                timeout=600,  # 10 minutes
                create_namespace=False,  # kube-system already exists
                cleanup_on_fail=True,
                atomic=True
            ),
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.iam_role]
            )
        )
