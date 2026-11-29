# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Workload IRSA - IAM Roles for Service Accounts

Creates IRSA roles for gitops-deployed workloads that need AWS API access.
Workloads are deployed via ArgoCD but need IAM roles managed by Pulumi.

Pattern:
  - Pulumi creates IAM role with OIDC trust policy
  - Gitops manifests reference role ARN via ServiceAccount annotation
  - Convention: role name = {cluster_name}-{environment}-{workload_name}
"""

from typing import Dict, Any, List, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_aws as aws
import json


class WorkloadIRSARole:
    """Configuration for a single workload's IRSA role."""

    def __init__(
        self,
        name: str,
        namespace: str,
        service_account: str,
        policy_document: Dict[str, Any],
        description: str = ""
    ):
        self.name = name
        self.namespace = namespace
        self.service_account = service_account
        self.policy_document = policy_document
        self.description = description


class TclusterClusterWorkloadIRSA(ComponentResource):
    """
    Creates IRSA roles for gitops-deployed workloads.

    Example usage:
        workload_irsa = TclusterClusterWorkloadIRSA(
            "workload-irsa",
            {
                "cluster_name": "tcluster",
                "environment": "dev",
                "oidc_provider_arn": oidc_provider_arn,
                "workloads": [
                    {
                        "name": "bifrost-bedrock",
                        "namespace": "bifrost",
                        "service_account": "bifrost",
                        "policy_document": {...}
                    }
                ]
            }
        )
    """

    def __init__(
        self,
        name: str,
        args: Dict[str, Any],
        opts: Optional[ResourceOptions] = None
    ):
        super().__init__("tcluster:workload-irsa:TclusterClusterWorkloadIRSA", name, None, opts)

        self.cluster_name = args["cluster_name"]
        self.environment = args["environment"]
        self.oidc_provider_arn = args["oidc_provider_arn"]
        workloads = args.get("workloads", [])

        self.roles: Dict[str, aws.iam.Role] = {}
        self.role_arns: Dict[str, Output[str]] = {}

        for workload in workloads:
            role = self._create_workload_role(workload)
            self.roles[workload["name"]] = role
            self.role_arns[workload["name"]] = role.arn

        self.register_outputs({
            "role_arns": self.role_arns
        })

    def _create_workload_role(self, workload: Dict[str, Any]) -> aws.iam.Role:
        """Create IRSA role for a workload."""

        workload_name = workload["name"]
        namespace = workload["namespace"]
        service_account = workload["service_account"]
        policy_document = workload["policy_document"]
        description = workload.get("description", f"IRSA role for {workload_name}")

        # Role name follows convention: {cluster_name}-{workload}
        # cluster_name already includes env (e.g., tcluster-dev-cluster)
        role_name = Output.from_input(self.cluster_name).apply(
            lambda cn: f"{cn}-{workload_name}"
        )

        # Create trust policy for OIDC
        assume_role_policy = self.oidc_provider_arn.apply(
            lambda arn: self._build_trust_policy(arn, namespace, service_account)
        )

        # Create IAM role
        role = aws.iam.Role(
            f"{self._name}-{workload_name}-role",
            name=role_name,
            description=description,
            assume_role_policy=assume_role_policy.apply(json.dumps),
            opts=ResourceOptions(parent=self)
        )

        # Create and attach policy
        policy_name = role_name.apply(lambda n: f"{n}-policy")
        policy = aws.iam.Policy(
            f"{self._name}-{workload_name}-policy",
            name=policy_name,
            description=f"Policy for {workload_name}",
            policy=json.dumps(policy_document),
            opts=ResourceOptions(parent=role)
        )

        aws.iam.RolePolicyAttachment(
            f"{self._name}-{workload_name}-attachment",
            role=role.name,
            policy_arn=policy.arn,
            opts=ResourceOptions(parent=role)
        )

        return role

    def _build_trust_policy(
        self,
        oidc_arn: str,
        namespace: str,
        service_account: str
    ) -> Dict[str, Any]:
        """Build OIDC trust policy for a service account."""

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
                        f"{oidc_url}:sub": f"system:serviceaccount:{namespace}:{service_account}",
                        f"{oidc_url}:aud": "sts.amazonaws.com"
                    }
                }
            }]
        }


# Pre-built policy documents for common workloads

def s3_write_policy(bucket_name_prefix: str) -> dict:
    """Build an S3 write policy scoped to a bucket name prefix."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "S3PutObjects",
                "Effect": "Allow",
                "Action": [
                    "s3:PutObject",
                    "s3:PutObjectAcl"
                ],
                "Resource": f"arn:aws:s3:::{bucket_name_prefix}*/*"
            },
            {
                "Sid": "S3ListBucket",
                "Effect": "Allow",
                "Action": [
                    "s3:ListBucket"
                ],
                "Resource": f"arn:aws:s3:::{bucket_name_prefix}*"
            }
        ]
    }


def s3_readwrite_policy(bucket_name: str) -> dict:
    """Build an S3 read/write/delete policy for a specific bucket."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "S3ReadWriteObjects",
                "Effect": "Allow",
                "Action": [
                    "s3:GetObject",
                    "s3:PutObject",
                    "s3:DeleteObject"
                ],
                "Resource": f"arn:aws:s3:::{bucket_name}/*"
            },
            {
                "Sid": "S3ListBucket",
                "Effect": "Allow",
                "Action": [
                    "s3:ListBucket",
                    "s3:GetBucketLocation"
                ],
                "Resource": f"arn:aws:s3:::{bucket_name}"
            }
        ]
    }


def ecr_push_policy(account_id: str, region: str, repo_names: list[str]) -> dict:
    """Build an ECR push/pull policy scoped to specific repositories."""
    repo_arns = [f"arn:aws:ecr:{region}:{account_id}:repository/{name}" for name in repo_names]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ECRGetAuthToken",
                "Effect": "Allow",
                "Action": [
                    "ecr:GetAuthorizationToken"
                ],
                "Resource": "*"
            },
            {
                "Sid": "ECRPushPull",
                "Effect": "Allow",
                "Action": [
                    "ecr:BatchCheckLayerAvailability",
                    "ecr:GetDownloadUrlForLayer",
                    "ecr:BatchGetImage",
                    "ecr:PutImage",
                    "ecr:InitiateLayerUpload",
                    "ecr:UploadLayerPart",
                    "ecr:CompleteLayerUpload",
                    "ecr:DescribeRepositories"
                ],
                "Resource": repo_arns
            }
        ]
    }


BEDROCK_INVOKE_POLICY = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "BedrockInvokeModels",
            "Effect": "Allow",
            "Action": [
                "bedrock:InvokeModel",
                "bedrock:InvokeModelWithResponseStream",
                "bedrock:Converse",
                "bedrock:ConverseStream"
            ],
            "Resource": "*"
        },
        {
            "Sid": "BedrockListModels",
            "Effect": "Allow",
            "Action": [
                "bedrock:ListFoundationModels",
                "bedrock:GetFoundationModel",
                "bedrock:ListInferenceProfiles"
            ],
            "Resource": "*"
        },
        {
            "Sid": "MarketplaceSubscriptionCheck",
            "Effect": "Allow",
            "Action": [
                "aws-marketplace:ViewSubscriptions"
            ],
            "Resource": "*"
        }
    ]
}
