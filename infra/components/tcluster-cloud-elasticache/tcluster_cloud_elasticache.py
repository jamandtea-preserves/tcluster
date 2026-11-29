# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cloud ElastiCache Component

Provides managed Redis cache clusters for the TCLUSTER platform with:
- VPC integration and security groups
- Subnet group management
- Configurable node types and engine versions
- Proper tagging for cost allocation
- Environment-specific configuration
"""

import pulumi
import pulumi_aws as aws
from typing import Dict, Any, Optional


class TclusterCloudElastiCache(pulumi.ComponentResource):
    """
    Component for creating ElastiCache Redis clusters in VPC environment.

    This component creates:
    - Security group for cache access
    - Subnet group for VPC placement
    - ElastiCache Redis cluster
    - Proper exports for connection information
    """

    def __init__(self, name: str, args: Dict[str, Any], opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("tcluster:cloud:ElastiCache", name, {}, opts)

        # Parse arguments with defaults
        cluster_name = args.get("cluster_name", f"tcluster-{args.get('environment', 'dev')}-cache")
        environment = args.get("environment", "dev")
        vpc_id = args.get("vpc_id")
        subnet_ids = args.get("subnet_ids", [])  # Should be private subnets
        vpc_cidr = args.get("vpc_cidr", "10.1.0.0/16")

        # Cache configuration
        node_type = args.get("node_type", "cache.t3.medium")
        num_nodes = args.get("num_nodes", 1)
        engine_version = args.get("engine_version", "7.1")  # Redis 7.1
        parameter_group = args.get("parameter_group", f"default.redis{engine_version.split('.')[0]}")
        port = args.get("port", 6379)

        # Security and networking
        allowed_cidr_blocks = args.get("allowed_cidr_blocks", [vpc_cidr])
        allowed_security_group_ids = args.get("allowed_security_group_ids", [])

        # Tags
        base_tags = {
            "Environment": environment,
            "Project": "tcluster-cloud-persistence",
            "Component": "elasticache",
            "ManagedBy": "Pulumi"
        }
        tags = {**base_tags, **args.get("tags", {})}

        # Validate required arguments
        if not vpc_id:
            raise ValueError("vpc_id is required for ElastiCache component")
        if not subnet_ids:
            raise ValueError("subnet_ids is required for ElastiCache component")

        # Create security group for ElastiCache
        cache_security_group = aws.ec2.SecurityGroup(
            f"{name}-sg",
            name=f"{cluster_name}-sg",
            vpc_id=vpc_id,
            description=f"Security group for {cluster_name} ElastiCache cluster",
            ingress=[
                aws.ec2.SecurityGroupIngressArgs(
                    from_port=port,
                    to_port=port,
                    protocol="tcp",
                    cidr_blocks=allowed_cidr_blocks,
                    description="Redis access from VPC"
                ),
                # Allow access from specific security groups if provided
                *[aws.ec2.SecurityGroupIngressArgs(
                    from_port=port,
                    to_port=port,
                    protocol="tcp",
                    security_groups=[sg_id],
                    description=f"Redis access from security group {sg_id}"
                ) for sg_id in allowed_security_group_ids]
            ],
            egress=[
                aws.ec2.SecurityGroupEgressArgs(
                    from_port=0,
                    to_port=0,
                    protocol="-1",
                    cidr_blocks=["0.0.0.0/0"],
                    description="All outbound traffic"
                )
            ],
            tags={**tags, "Name": f"{cluster_name}-sg"},
            opts=pulumi.ResourceOptions(parent=self)
        )

        # Create subnet group using provided private subnets
        cache_subnet_group = aws.elasticache.SubnetGroup(
            f"{name}-subnet-group",
            name=f"{cluster_name}-subnet-group",
            subnet_ids=subnet_ids,
            description=f"Subnet group for {cluster_name} ElastiCache cluster",
            tags={**tags, "Name": f"{cluster_name}-subnet-group"},
            opts=pulumi.ResourceOptions(parent=self)
        )

        # Create the ElastiCache cluster
        cache_cluster = aws.elasticache.Cluster(
            f"{name}-cluster",
            cluster_id=cluster_name,
            engine="redis",
            engine_version=engine_version,
            node_type=node_type,
            num_cache_nodes=num_nodes,
            parameter_group_name=parameter_group,
            port=port,
            subnet_group_name=cache_subnet_group.name,
            security_group_ids=[cache_security_group.id],
            tags={**tags, "Name": cluster_name},
            opts=pulumi.ResourceOptions(parent=self)
        )

        # Store outputs for export
        self.cluster = cache_cluster
        self.security_group = cache_security_group
        self.subnet_group = cache_subnet_group

        # Export key information
        self.cluster_id = cache_cluster.cluster_id
        self.endpoint = cache_cluster.cache_nodes[0].address
        self.port = cache_cluster.cache_nodes[0].port
        self.security_group_id = cache_security_group.id
        self.arn = cache_cluster.arn

        # Register outputs
        self.register_outputs({
            "cluster_id": self.cluster_id,
            "endpoint": self.endpoint,
            "port": self.port,
            "security_group_id": self.security_group_id,
            "arn": self.arn
        })
