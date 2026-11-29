# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cloud RDS Component - Aurora PostgreSQL Serverless v2

Creates Aurora PostgreSQL Serverless v2 cluster for tcluster workloads.
Simplified implementation for dev environments with cost-effective auto-scaling.

Pattern:
  - Pulumi creates RDS cluster with security group
  - Applications access via exported endpoints
  - Master password generated and exported as secret Output
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_aws as aws
import pulumi_random as random


class TclusterCloudRDS(ComponentResource):
    """
    Creates Aurora PostgreSQL Serverless v2 cluster.

    Example usage:
        rds = TclusterCloudRDS(
            "my-db",
            {
                "cluster_name": "tcluster-dev-db",
                "environment": "dev",
                "vpc_id": vpc_id,
                "subnet_ids": private_subnet_ids,
                "vpc_cidr": "10.0.0.0/16",
            }
        )
    """

    def __init__(
        self,
        name: str,
        args: Dict[str, Any],
        opts: Optional[ResourceOptions] = None
    ):
        super().__init__("tcluster:cloud-rds:TclusterCloudRDS", name, None, opts)

        # Required arguments
        cluster_name = args["cluster_name"]
        environment = args["environment"]
        vpc_id = args["vpc_id"]
        subnet_ids = args["subnet_ids"]
        vpc_cidr = args["vpc_cidr"]

        # Optional arguments with defaults
        engine_version = args.get("engine_version", "17.7")
        serverless_min_acu = args.get("serverless_min_acu", 0.5)
        serverless_max_acu = args.get("serverless_max_acu", 2.0)
        backup_retention_days = args.get("backup_retention_days", 7)
        deletion_protection = args.get("deletion_protection", False)
        skip_final_snapshot = args.get("skip_final_snapshot", True)
        database_name = args.get("database_name", "postgres")
        master_username = args.get("master_username", "postgres")
        tags = args.get("tags", {})

        # Default tags
        default_tags = {
            "ManagedBy": "Pulumi",
            "Component": "tcluster-cloud-rds",
            "Environment": environment,
        }
        combined_tags = {**default_tags, **tags}

        # Create random password for master user
        self._master_password = random.RandomPassword(
            f"{name}-master-password",
            length=32,
            special=True,
            override_special="!#$%&*()-_=+[]{}<>:?",
            opts=ResourceOptions(parent=self)
        )

        # Create DB subnet group
        self._subnet_group = aws.rds.SubnetGroup(
            f"{name}-subnet-group",
            name=f"{cluster_name}-subnet-group",
            subnet_ids=subnet_ids,
            description=f"Subnet group for {cluster_name}",
            tags={**combined_tags, "Name": f"{cluster_name}-subnet-group"},
            opts=ResourceOptions(parent=self)
        )

        # Create security group
        self._security_group = aws.ec2.SecurityGroup(
            f"{name}-sg",
            name=f"{cluster_name}-sg",
            description=f"Security group for {cluster_name} RDS cluster",
            vpc_id=vpc_id,
            # Ingress: allow PostgreSQL from VPC CIDR
            ingress=[
                aws.ec2.SecurityGroupIngressArgs(
                    description="PostgreSQL from VPC",
                    from_port=5432,
                    to_port=5432,
                    protocol="tcp",
                    cidr_blocks=[vpc_cidr],
                )
            ],
            # Egress: allow all outbound (standard for RDS)
            egress=[
                aws.ec2.SecurityGroupEgressArgs(
                    description="Allow all outbound",
                    from_port=0,
                    to_port=0,
                    protocol="-1",
                    cidr_blocks=["0.0.0.0/0"],
                )
            ],
            tags={**combined_tags, "Name": f"{cluster_name}-sg"},
            opts=ResourceOptions(parent=self)
        )

        # Create Aurora cluster
        self._cluster = aws.rds.Cluster(
            f"{name}-cluster",
            cluster_identifier=cluster_name,
            engine="aurora-postgresql",
            engine_mode="provisioned",  # Required for Serverless v2
            engine_version=engine_version,
            database_name=database_name,
            master_username=master_username,
            master_password=self._master_password.result,
            db_subnet_group_name=self._subnet_group.name,
            vpc_security_group_ids=[self._security_group.id],
            # Serverless v2 scaling configuration
            serverlessv2_scaling_configuration=aws.rds.ClusterServerlessv2ScalingConfigurationArgs(
                min_capacity=serverless_min_acu,
                max_capacity=serverless_max_acu,
            ),
            # Backup configuration
            backup_retention_period=backup_retention_days,
            preferred_backup_window="03:00-04:00",
            preferred_maintenance_window="Mon:04:00-Mon:05:00",
            # Storage encryption (default KMS key)
            storage_encrypted=True,
            # Dev-friendly settings
            deletion_protection=deletion_protection,
            skip_final_snapshot=skip_final_snapshot,
            final_snapshot_identifier=f"{cluster_name}-final-snapshot" if not skip_final_snapshot else None,
            # Allow major version upgrades (e.g., 15.x → 17.x)
            allow_major_version_upgrade=True,
            # Apply immediately for dev
            apply_immediately=True,
            tags=combined_tags,
            opts=ResourceOptions(parent=self)
        )

        # Create cluster instance (Serverless v2 requires at least one instance)
        self._instance = aws.rds.ClusterInstance(
            f"{name}-instance",
            identifier=f"{cluster_name}-instance-1",
            cluster_identifier=self._cluster.id,
            instance_class="db.serverless",  # Serverless v2 instance class
            engine="aurora-postgresql",
            engine_version=engine_version,
            db_subnet_group_name=self._subnet_group.name,
            publicly_accessible=False,
            # Performance Insights (free tier for 7 days retention)
            performance_insights_enabled=True,
            performance_insights_retention_period=7,
            # Apply immediately for dev
            apply_immediately=True,
            tags={**combined_tags, "Name": f"{cluster_name}-instance-1"},
            opts=ResourceOptions(parent=self, depends_on=[self._cluster])
        )

        # Export properties
        self.cluster_id = self._cluster.id
        self.endpoint = self._cluster.endpoint
        self.reader_endpoint = self._cluster.reader_endpoint
        self.port = Output.from_input(5432)
        self.security_group_id = self._security_group.id
        self.master_username = Output.from_input(master_username)
        self.master_password = self._master_password.result
        self.database_name = Output.from_input(database_name)

        # Register outputs
        self.register_outputs({
            "cluster_id": self.cluster_id,
            "endpoint": self.endpoint,
            "reader_endpoint": self.reader_endpoint,
            "port": self.port,
            "security_group_id": self.security_group_id,
            "master_username": self.master_username,
            "master_password": self.master_password,
            "database_name": self.database_name,
        })
