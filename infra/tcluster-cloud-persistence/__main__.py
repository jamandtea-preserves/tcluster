# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cloud Persistence - Data Layer Infrastructure

This project creates and manages persistence layer infrastructure including:
- ElastiCache Redis clusters for caching and session storage
- RDS Aurora PostgreSQL Serverless v2 clusters for database storage

Depends on: tcluster-cloud-core for shared infrastructure references
"""

import pulumi
import pulumi_aws as aws
import sys
import os

# Add component paths for direct import
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cloud-elasticache'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cloud-rds'))

from tcluster_cloud_elasticache import TclusterCloudElastiCache
from tcluster_cloud_rds import TclusterCloudRDS


def main():
    # Get configuration
    config = pulumi.Config()
    environment = config.get("environment", "dev")

    # Reference cloud stack for VPC information
    # All infrastructure should reference the shared VPC from tcluster-cloud-core
    cloud_stack_name = config.get("cloud_stack", f"your-org/tcluster-cloud-core/dev")
    cloud_stack = pulumi.StackReference(cloud_stack_name)

    # Get VPC information from cloud stack
    vpc_id = cloud_stack.get_output("vpc_id")
    private_subnet_ids = cloud_stack.get_output("private_subnet_ids")
    vpc_cidr = cloud_stack.get_output("vpc_cidr")

    # Get cache configuration
    cache_config = config.get_object("cache") or {"enabled": True}

    # Get RDS configuration
    rds_config = config.get_object("rds") or {"enabled": True}

    # Base tags for all resources
    base_tags = {
        "Environment": environment,
        "Project": "tcluster-cloud-persistence",
        "ManagedBy": "Pulumi"
    }

    # Create ElastiCache cluster if enabled
    cache = None
    if cache_config.get("enabled", True):
        cache = TclusterCloudElastiCache(
            "tcluster-cache",
            {
                "cluster_name": cache_config.get("cluster_name", f"tcluster-{environment}-cache"),
                "environment": environment,
                "vpc_id": vpc_id,
                "subnet_ids": private_subnet_ids,
                "vpc_cidr": vpc_cidr,
                "node_type": cache_config.get("node_type", "cache.t3.micro"),
                "num_nodes": cache_config.get("num_nodes", 1),
                "engine_version": cache_config.get("engine_version", "7.1"),
                "tags": {**base_tags, **cache_config.get("tags", {})}
            }
        )

    # Create RDS cluster if enabled
    rds = None
    if rds_config.get("enabled", True):
        rds = TclusterCloudRDS(
            "tcluster-rds",
            {
                "cluster_name": rds_config.get("cluster_name", f"tcluster-{environment}-db"),
                "environment": environment,
                "vpc_id": vpc_id,
                "subnet_ids": private_subnet_ids,
                "vpc_cidr": vpc_cidr,
                "serverless_min_acu": rds_config.get("serverless_min_acu", 0.5),
                "serverless_max_acu": rds_config.get("serverless_max_acu", 2.0),
                "engine_version": rds_config.get("engine_version", "17.7"),
                "database_name": rds_config.get("database_name", "postgres"),
                "master_username": rds_config.get("master_username", "postgres"),
                "backup_retention_days": rds_config.get("backup_retention_days", 7),
                "deletion_protection": rds_config.get("deletion_protection", False),
                "skip_final_snapshot": rds_config.get("skip_final_snapshot", True),
                "tags": {**base_tags, **rds_config.get("tags", {})}
            }
        )

    # S3 bucket for MLflow artifact storage
    mlflow_bucket = aws.s3.BucketV2(
        "tcluster-mlflow-artifacts",
        bucket="example-tcluster-mlflow-artifacts",
        tags=base_tags,
    )

    # Encryption at rest
    mlflow_bucket_sse = aws.s3.BucketServerSideEncryptionConfigurationV2(
        "tcluster-mlflow-artifacts-sse",
        bucket=mlflow_bucket.id,
        rules=[{
            "apply_server_side_encryption_by_default": {
                "sse_algorithm": "AES256",
            },
        }],
    )

    # Lifecycle rules: Standard → IA 30d → Glacier 90d
    mlflow_bucket_lifecycle = aws.s3.BucketLifecycleConfigurationV2(
        "tcluster-mlflow-artifacts-lifecycle",
        bucket=mlflow_bucket.id,
        rules=[{
            "id": "artifact-tiering",
            "status": "Enabled",
            "transitions": [
                {
                    "days": 30,
                    "storage_class": "STANDARD_IA",
                },
                {
                    "days": 90,
                    "storage_class": "GLACIER",
                },
            ],
        }],
    )

    # Export persistence layer outputs - ElastiCache
    if cache:
        pulumi.export("cache_enabled", True)
        pulumi.export("cache_endpoint", cache.endpoint)
        pulumi.export("cache_port", cache.port)
        pulumi.export("cache_security_group_id", cache.security_group_id)
    else:
        pulumi.export("cache_enabled", False)

    # Export persistence layer outputs - RDS
    if rds:
        pulumi.export("rds_enabled", True)
        pulumi.export("rds_endpoint", rds.endpoint)
        pulumi.export("rds_reader_endpoint", rds.reader_endpoint)
        pulumi.export("rds_port", rds.port)
        pulumi.export("rds_security_group_id", rds.security_group_id)
        pulumi.export("rds_database_name", rds.database_name)
        pulumi.export("rds_master_username", rds.master_username)
        pulumi.export("rds_master_password", pulumi.Output.secret(rds.master_password))
    else:
        pulumi.export("rds_enabled", False)

    # Export MLflow S3 outputs
    pulumi.export("mlflow_artifacts_bucket_name", mlflow_bucket.bucket)
    pulumi.export("mlflow_artifacts_bucket_arn", mlflow_bucket.arn)

    # Additional metadata exports
    pulumi.export("environment", environment)
    pulumi.export("persistence_version", "1.0.0")


if __name__ == "__main__":
    main()
