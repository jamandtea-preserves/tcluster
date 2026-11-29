# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cloud EFS Component - Elastic File System for Model Cache

Creates an EFS filesystem with mount targets for shared model storage across
GPU inference pods. Uses Elastic throughput and General Purpose performance mode
for cost-effective, burst-capable access patterns.

Pattern:
  - Pulumi creates EFS filesystem, mount targets, and security group
  - Cluster-core attaches security group to GPU nodes
  - Kubernetes CSI driver mounts via PersistentVolume
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions
import pulumi_aws as aws


class TclusterCloudEfs(ComponentResource):
    """
    Creates an EFS filesystem with mount targets and security group.

    Example usage:
        efs = TclusterCloudEfs(
            "model-cache",
            {
                "vpc_id": vpc_id,
                "subnet_ids": private_subnet_ids,
                "allowed_cidr": "10.2.0.0/16",
                "environment": "dev",
            }
        )
    """

    def __init__(
        self,
        name: str,
        args: Dict[str, Any],
        opts: Optional[ResourceOptions] = None
    ):
        super().__init__("tcluster:cloud-efs:TclusterCloudEfs", name, None, opts)

        # Required arguments
        vpc_id = args["vpc_id"]
        subnet_ids = args["subnet_ids"]
        allowed_cidr = args["allowed_cidr"]
        environment = args["environment"]

        # Optional arguments
        tags = args.get("tags", {})

        # Default tags
        default_tags = {
            "ManagedBy": "Pulumi",
            "Component": "tcluster-cloud-efs",
            "Environment": environment,
        }
        combined_tags = {**default_tags, **tags}

        # Create security group for NFS access
        self._security_group = aws.ec2.SecurityGroup(
            f"{name}-sg",
            name=f"tcluster-efs-{environment}-sg",
            description=f"Security group for tcluster EFS model cache ({environment})",
            vpc_id=vpc_id,
            ingress=[
                aws.ec2.SecurityGroupIngressArgs(
                    description="NFS from VPC",
                    from_port=2049,
                    to_port=2049,
                    protocol="tcp",
                    cidr_blocks=[allowed_cidr],
                )
            ],
            egress=[
                aws.ec2.SecurityGroupEgressArgs(
                    description="Allow all outbound",
                    from_port=0,
                    to_port=0,
                    protocol="-1",
                    cidr_blocks=["0.0.0.0/0"],
                )
            ],
            tags={**combined_tags, "Name": f"tcluster-efs-{environment}-sg"},
            opts=ResourceOptions(parent=self)
        )

        # Create EFS filesystem
        self._filesystem = aws.efs.FileSystem(
            f"{name}-fs",
            encrypted=True,
            performance_mode="generalPurpose",
            throughput_mode="elastic",
            lifecycle_policies=[
                aws.efs.FileSystemLifecyclePolicyArgs(
                    transition_to_ia="AFTER_7_DAYS",
                )
            ],
            tags={**combined_tags, "Name": f"tcluster-efs-{environment}"},
            opts=ResourceOptions(parent=self)
        )

        # Create filesystem policy to enforce encryption in transit
        # NOTE: When ANY file system policy exists, EFS switches from
        # "default allow all" to "explicit allow required". A Deny-only
        # policy causes implicit denial of all mounts. We must include
        # an explicit Allow for client mount operations over TLS.
        self._filesystem_policy = aws.efs.FileSystemPolicy(
            f"{name}-policy",
            file_system_id=self._filesystem.id,
            policy=pulumi.Output.json_dumps({
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Sid": "EnforceEncryptionInTransit",
                        "Effect": "Deny",
                        "Principal": {"AWS": "*"},
                        "Action": "*",
                        "Resource": self._filesystem.arn,
                        "Condition": {
                            "Bool": {
                                "aws:SecureTransport": "false"
                            }
                        }
                    },
                    {
                        "Sid": "AllowTLSClientAccess",
                        "Effect": "Allow",
                        "Principal": {"AWS": "*"},
                        "Action": [
                            "elasticfilesystem:ClientMount",
                            "elasticfilesystem:ClientWrite",
                            "elasticfilesystem:ClientRootAccess",
                        ],
                        "Resource": self._filesystem.arn,
                        "Condition": {
                            "Bool": {
                                "aws:SecureTransport": "true"
                            }
                        }
                    },
                ]
            }),
            opts=ResourceOptions(parent=self)
        )

        # Create mount targets - one per subnet.
        #
        # subnet_ids can be provided two ways:
        #   1) An Output[list] (e.g., cloud_networking.private_subnet_ids) — all
        #      indices share the same Output dependency, so if any subnet is a
        #      new/unresolved resource, ALL mount targets appear "unknown" at
        #      preview time and Pulumi will propose to replace existing ones.
        #   2) A plain Python list where each element is its own Output[str]
        #      (e.g., [subnet_a.id, subnet_b.id, ...]) — each mount target has
        #      an independent dependency, so known subnets stay concrete even
        #      if new ones are unresolved. Prefer this form when mixing
        #      pre-existing subnets with newly-created ones.
        az_count = args.get("az_count", 3)
        self._mount_targets = []

        if isinstance(subnet_ids, list):
            # Treat each element as an independent Output[str] to preserve
            # per-mount-target dependency tracking.
            subnet_id_list = subnet_ids
            if len(subnet_id_list) < az_count:
                raise ValueError(
                    f"subnet_ids list has {len(subnet_id_list)} entries but "
                    f"az_count={az_count}"
                )
        else:
            # Output[list]: fall back to the indexing apply pattern.
            subnet_id_list = [
                pulumi.Output.from_input(subnet_ids).apply(lambda ids, idx=i: ids[idx])
                for i in range(az_count)
            ]

        for i in range(az_count):
            mt = aws.efs.MountTarget(
                f"{name}-mt-{i}",
                file_system_id=self._filesystem.id,
                subnet_id=subnet_id_list[i],
                security_groups=[self._security_group.id],
                opts=ResourceOptions(parent=self)
            )
            self._mount_targets.append(mt)

        # Export properties
        self.filesystem_id = self._filesystem.id
        self.security_group_id = self._security_group.id

        # Register outputs
        self.register_outputs({
            "filesystem_id": self.filesystem_id,
            "security_group_id": self.security_group_id,
        })
