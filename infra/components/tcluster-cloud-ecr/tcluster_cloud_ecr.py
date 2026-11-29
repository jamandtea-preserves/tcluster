# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cloud ECR Component

Manages a shared ECR repository for container images, including:
- Configurable repository settings (tag mutability, force delete)
- Lifecycle policies for automatic image cleanup
- Image scanning on push
"""

from typing import Dict, Any, Optional
import json
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_aws as aws
import pulumi_awsx as awsx


class TclusterCloudEcr(ComponentResource):
    """
    TCLUSTER Cloud ECR Component

    Creates and manages a shared ECR repository that clusters and CI/CD
    pipelines can use to store and retrieve container images.

    Args (via dict):
        repository_name: Name for the ECR repository (default: "tcluster-repository")
        image_tag_mutability: Tag mutability setting (default: "MUTABLE").
            MUTABLE allows overwriting tags (e.g., "latest").
            Use "IMMUTABLE" if you need to enforce unique tags per push.
        force_delete: Whether to allow deleting the repository even if it
            contains images (default: False). Safe default prevents accidental
            data loss; override to True in dev environments where cleanup is
            more important than preservation.
        max_tagged_images: Maximum number of tagged images to retain before
            older images are expired by lifecycle policy (default: 50).
        tags: Additional tags to apply to resources.
    """

    def __init__(self,
                 name: str,
                 args: Dict[str, Any],
                 opts: Optional[ResourceOptions] = None):

        super().__init__("tcluster-cloud:ecr:TclusterCloudEcr", name, None, opts)

        # Parse arguments with sensible defaults
        repo_name = args.get("repository_name", "tcluster-repository")
        tag_mutability = args.get("image_tag_mutability", "MUTABLE")
        force_delete = args.get("force_delete", False)
        max_tagged_images = args.get("max_tagged_images", 50)
        tags = args.get("tags", {})

        # Build lifecycle policy for automatic image cleanup
        lifecycle_rules = json.dumps({
            "rules": [
                {
                    "rulePriority": 1,
                    "description": f"Keep last {max_tagged_images} tagged images",
                    "selection": {
                        "tagStatus": "tagged",
                        "tagPrefixList": ["v", "sha-"],
                        "countType": "imageCountMoreThan",
                        "countNumber": max_tagged_images
                    },
                    "action": {
                        "type": "expire"
                    }
                },
                {
                    "rulePriority": 2,
                    "description": "Expire untagged images after 1 day",
                    "selection": {
                        "tagStatus": "untagged",
                        "countType": "sinceImagePushed",
                        "countUnit": "days",
                        "countNumber": 1
                    },
                    "action": {
                        "type": "expire"
                    }
                }
            ]
        })

        # Create ECR repository with lifecycle policy
        self.repository = awsx.ecr.Repository(
            f"{name}-repository",
            name=repo_name,
            image_tag_mutability=tag_mutability,
            force_delete=force_delete,
            lifecycle_policy=lifecycle_rules,
            tags={
                **tags,
                "Component": "tcluster-cloud-ecr",
                "ManagedBy": "Pulumi",
            },
            opts=ResourceOptions(parent=self),
        )

        # Enable image scanning on push at the registry level
        self._scanning = aws.ecr.RegistryScanningConfiguration(
            f"{name}-scanning",
            rules=[aws.ecr.RegistryScanningConfigurationRuleArgs(
                scan_frequency="SCAN_ON_PUSH",
                repository_filters=[aws.ecr.RegistryScanningConfigurationRuleRepositoryFilterArgs(
                    filter="*",
                    filter_type="WILDCARD",
                )],
            )],
            scan_type="BASIC",
            opts=ResourceOptions(parent=self),
        )

        self.register_outputs({
            "repository_url": self.repository_url,
            "repository_name": self.repository_name,
            "repository_arn": self.repository_arn,
        })

    @property
    def repository_url(self) -> Output[str]:
        """Full ECR repository URL for pushing/pulling images."""
        return self.repository.url

    @property
    def repository_name(self) -> Output[str]:
        """ECR repository name."""
        return self.repository.repository.name

    @property
    def repository_arn(self) -> Output[str]:
        """ECR repository ARN."""
        return self.repository.repository.arn
