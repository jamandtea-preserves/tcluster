# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cloud Core - Shared Cloud Infrastructure

This project creates and manages shared cloud infrastructure that multiple
clusters and environments can reference, including:

- Root domain management (example.com)
- DNS delegation infrastructure
- VPC with public/private subnets
- ECR container registry
- Organization-level resources (future)
"""

import pulumi
import pulumi_aws as aws
import sys
import os

# Add component paths for direct import
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cloud-networking'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cloud-ecr'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cloud-efs'))

from tcluster_cloud_networking import TclusterCloudNetworking
from tcluster_cloud_ecr import TclusterCloudEcr
from tcluster_cloud_efs import TclusterCloudEfs


def main():
    # Get configuration
    config = pulumi.Config()
    domain = config.get("domain", "example.com")
    environment = config.get("environment", "dev")
    vpc_cidr = config.get("vpc_cidr", "10.2.0.0/16")


    # Create cloud networking infrastructure (DNS + VPC)
    cloud_networking = TclusterCloudNetworking(
        "tcluster-cloud-networking",
        {
            "domain": domain,
            "vpc_config": {
                "cidr_block": vpc_cidr,
                "az_count": 3,
                "enable_dns_hostnames": True,
                "enable_dns_support": True,
                "enable_nat_gateways": True
            },
            "tags": {
                "Environment": environment,
                "Project": "tcluster-cloud-core",
                "Component": "cloud-networking",
                "ManagedBy": "Pulumi"
            }
        }
    )

    # Create ECR repositories from config list
    ecr_repo_names = config.get_object("ecr_repositories") or ["tcluster-repository"]
    ecr_repos = {}
    for repo_name in ecr_repo_names:
        ecr = TclusterCloudEcr(
            f"ecr-{repo_name}",
            {
                "repository_name": repo_name,
                "force_delete": True,  # Dev environment — OK to force delete
                "max_tagged_images": 50,
                "tags": {
                    "Environment": environment,
                    "Project": "tcluster-cloud-core",
                    "Component": "ecr",
                    "ManagedBy": "Pulumi"
                }
            }
        )
        ecr_repos[repo_name] = ecr

    # Export ECR registry root (account.dkr.ecr.region.amazonaws.com)
    # Derived from the first repo URL — stable across all repos
    first_repo = next(iter(ecr_repos.values()))
    pulumi.export("ecr_registry", first_repo.repository_url.apply(
        lambda url: url.rsplit("/", 1)[0]
    ))

    # Export ECR outputs as maps keyed by repo name
    pulumi.export("ecr_repositories", {
        name: {
            "url": repo.repository_url,
            "name": repo.repository_name,
            "arn": repo.repository_arn,
        }
        for name, repo in ecr_repos.items()
    })

    # Create additional private subnet in us-east-1f for capacity block reservations.
    # The awsx VPC auto-creates subnets in 3 AZs (a, b, c). Capacity blocks may land
    # in other AZs, so we create standalone subnets and route through an existing NAT GW.
    #
    # NAT GW selection: pin to the public subnet in us-east-1a so preview/up is
    # deterministic across runs (DescribeNatGateways doesn't support an AZ filter
    # directly, but it does support subnet-id). us-east-1f has no NAT GW of its
    # own — awsx only creates NAT GWs in the AZs where it auto-provisioned public
    # subnets (a/b/c). This means cb_subnet_1f egress traffic crosses AZs
    # (1f → 1a) at ~$0.01/GB data transfer, which is unavoidable without
    # creating a 4th NAT GW. Accepted tradeoff for capacity-block workloads.
    #
    # NOTE: This block is intentionally defined BEFORE TclusterCloudEfs so that
    # all_private_subnet_ids (4 AZs) can be passed to EFS, which needs a mount
    # target per AZ to avoid cross-AZ data transfer fees when p5 workloads in
    # us-east-1f mount the model-cache PVC.
    cb_nat_gw_id = cloud_networking.vpc_id.apply(lambda vid:
        aws.ec2.get_nat_gateways(filters=[
            aws.ec2.GetNatGatewaysFilterArgs(name="vpc-id", values=[vid]),
            aws.ec2.GetNatGatewaysFilterArgs(name="state", values=["available"]),
            aws.ec2.GetNatGatewaysFilterArgs(
                name="subnet-id",
                values=aws.ec2.get_subnets(filters=[
                    aws.ec2.GetSubnetsFilterArgs(name="vpc-id", values=[vid]),
                    aws.ec2.GetSubnetsFilterArgs(name="availability-zone", values=["us-east-1a"]),
                    aws.ec2.GetSubnetsFilterArgs(name="map-public-ip-on-launch", values=["true"]),
                ]).ids,
            ),
        ]).ids[0]
    )

    cb_subnet_1f = aws.ec2.Subnet(
        "capacity-block-subnet-1f",
        vpc_id=cloud_networking.vpc_id,
        cidr_block="10.2.240.0/24",
        availability_zone="us-east-1f",
        map_public_ip_on_launch=False,
        tags={
            "Name": "tcluster-cloud-networking-vpc-private-1f",
            "Environment": environment,
            "Project": "tcluster-cloud-core",
            "Component": "cloud-networking",
            "ManagedBy": "Pulumi",
            "Purpose": "capacity-block-subnet",
        }
    )

    cb_rt_1f = aws.ec2.RouteTable(
        "capacity-block-rt-1f",
        vpc_id=cloud_networking.vpc_id,
        tags={
            "Name": "tcluster-cloud-networking-private-rt-1f",
            "Environment": environment,
            "Project": "tcluster-cloud-core",
            "ManagedBy": "Pulumi",
        }
    )

    aws.ec2.Route(
        "capacity-block-route-1f",
        route_table_id=cb_rt_1f.id,
        destination_cidr_block="0.0.0.0/0",
        nat_gateway_id=cb_nat_gw_id,
    )

    aws.ec2.RouteTableAssociation(
        "capacity-block-rta-1f",
        subnet_id=cb_subnet_1f.id,
        route_table_id=cb_rt_1f.id,
    )

    # Combine VPC auto-subnets with capacity block subnet for unified export.
    all_private_subnet_ids = pulumi.Output.all(
        cloud_networking.private_subnet_ids, cb_subnet_1f.id
    ).apply(lambda args: list(args[0]) + [args[1]])

    # Per-slot Output[str] list for resources that need independent dependency
    # tracking per subnet (e.g., EFS mount targets). Using Output.all on the
    # composite list would cause Pulumi to mark ALL indices as [unknown] at
    # preview whenever ANY slot depends on a new/unresolved resource, which
    # would propose to replace existing mount targets. Splitting the slots
    # keeps the 3 known mount targets stable across the cb_subnet_1f rollout.
    efs_subnet_ids = [
        cloud_networking.private_subnet_ids.apply(lambda ids: ids[0]),
        cloud_networking.private_subnet_ids.apply(lambda ids: ids[1]),
        cloud_networking.private_subnet_ids.apply(lambda ids: ids[2]),
        cb_subnet_1f.id,
    ]

    # Create EFS filesystem for model cache.
    # Uses the 4-subnet list (a, b, c, f) so p5 workloads in us-east-1f mount
    # locally instead of crossing AZs — ~$0.80 per 40 GiB cold load saved.
    efs = TclusterCloudEfs(
        "tcluster-cloud-efs",
        {
            "vpc_id": cloud_networking.vpc_id,
            "subnet_ids": efs_subnet_ids,
            "az_count": 4,
            "allowed_cidr": vpc_cidr,
            "environment": environment,
            "tags": {
                "Environment": environment,
                "Project": "tcluster-cloud-core",
                "Component": "efs",
                "ManagedBy": "Pulumi"
            }
        }
    )

    # Export EFS outputs for cluster projects to reference
    pulumi.export("efs_filesystem_id", efs.filesystem_id)
    pulumi.export("efs_security_group_id", efs.security_group_id)

    # Create S3 events bucket for telemetry data
    events_bucket = aws.s3.BucketV2(
        "tcluster-events-bucket",
        bucket=f"example-tcluster-events-{environment}",
        tags={
            "Environment": environment,
            "Project": "tcluster-cloud-core",
            "Component": "events",
            "ManagedBy": "Pulumi"
        }
    )

    aws.s3.BucketServerSideEncryptionConfigurationV2(
        "tcluster-events-bucket-encryption",
        bucket=events_bucket.id,
        rules=[
            aws.s3.BucketServerSideEncryptionConfigurationV2RuleArgs(
                apply_server_side_encryption_by_default=aws.s3.BucketServerSideEncryptionConfigurationV2RuleApplyServerSideEncryptionByDefaultArgs(
                    sse_algorithm="AES256",
                ),
            )
        ]
    )

    aws.s3.BucketLifecycleConfigurationV2(
        "tcluster-events-bucket-lifecycle",
        bucket=events_bucket.id,
        rules=[
            aws.s3.BucketLifecycleConfigurationV2RuleArgs(
                id="events-tiering",
                status="Enabled",
                transitions=[
                    aws.s3.BucketLifecycleConfigurationV2RuleTransitionArgs(
                        days=30,
                        storage_class="STANDARD_IA",
                    ),
                    aws.s3.BucketLifecycleConfigurationV2RuleTransitionArgs(
                        days=90,
                        storage_class="GLACIER",
                    ),
                ],
            )
        ]
    )

    # Export S3 events bucket outputs
    pulumi.export("events_bucket_name", events_bucket.bucket)
    pulumi.export("events_bucket_arn", events_bucket.arn)

    # Create S3 bucket for Argo Workflows artifacts
    artifacts_bucket = aws.s3.BucketV2(
        "tcluster-artifacts-bucket",
        bucket=f"example-tcluster-artifacts-{environment}",
        tags={
            "Environment": environment,
            "Project": "tcluster-cloud-core",
            "Component": "artifacts",
            "ManagedBy": "Pulumi"
        }
    )

    aws.s3.BucketServerSideEncryptionConfigurationV2(
        "tcluster-artifacts-bucket-encryption",
        bucket=artifacts_bucket.id,
        rules=[
            aws.s3.BucketServerSideEncryptionConfigurationV2RuleArgs(
                apply_server_side_encryption_by_default=aws.s3.BucketServerSideEncryptionConfigurationV2RuleApplyServerSideEncryptionByDefaultArgs(
                    sse_algorithm="AES256",
                ),
            )
        ]
    )

    aws.s3.BucketLifecycleConfigurationV2(
        "tcluster-artifacts-bucket-lifecycle",
        bucket=artifacts_bucket.id,
        rules=[
            aws.s3.BucketLifecycleConfigurationV2RuleArgs(
                id="artifacts-cleanup",
                status="Enabled",
                expiration=aws.s3.BucketLifecycleConfigurationV2RuleExpirationArgs(
                    days=30,
                ),
            )
        ]
    )

    # Export S3 artifacts bucket outputs
    pulumi.export("artifacts_bucket_name", artifacts_bucket.bucket)
    pulumi.export("artifacts_bucket_arn", artifacts_bucket.arn)

    # Export VPC outputs for cluster projects to reference
    # These are the key outputs clusters and persistence services need.
    #
    # IMPORTANT: private_subnet_ids exports ONLY the 3 original subnets
    # (us-east-1a, 1b, 1c) that the EKS cluster control plane was created
    # with. AWS EKS does NOT allow adding new AZs to an existing cluster's
    # VPC config — attempting to update the cluster with a 4-subnet list
    # (including us-east-1f) returns:
    #
    #   InvalidParameterException: Provided subnets belong to the AZs
    #   '1a,1b,1c,1f'. But they should belong to the exact set of AZs
    #   '1a,1b,1c' in which subnets were provided during cluster creation.
    #
    # Capacity-block node groups (gpu-h100 in 1f, gpu-a100 in 1c) do NOT
    # consume this export. They look up their own subnets via
    # tcluster_cluster_eks._get_subnets_for_node_group(), which calls
    # aws.ec2.get_subnets() filtered by the node group's availability_zone.
    # That API call sees ALL VPC subnets including cb_subnet_1f.
    #
    # The 4-subnet combined list (all_private_subnet_ids) is also exported
    # below as `all_private_subnet_ids` for any future consumer that
    # genuinely needs every AZ's subnet (e.g., a multi-AZ load balancer).
    # The in-process EFS filesystem above already uses the 4-subnet list
    # directly via efs_subnet_ids, no stack reference needed.
    pulumi.export("vpc_id", cloud_networking.vpc_id)
    pulumi.export("vpc_cidr", vpc_cidr)
    pulumi.export("private_subnet_ids", cloud_networking.private_subnet_ids)
    pulumi.export("all_private_subnet_ids", all_private_subnet_ids)
    pulumi.export("public_subnet_ids", cloud_networking.public_subnet_ids)

    # Export networking outputs for cluster projects to reference
    pulumi.export("domain", domain)
    pulumi.export("domain_zone_id", cloud_networking.domain_zone_id)
    pulumi.export("domain_zone_arn", cloud_networking.domain_zone_arn)

    # CRITICAL: Export nameservers for NameCheap DNS configuration
    pulumi.export("domain_nameservers", cloud_networking.domain_nameservers)

    # Additional metadata exports
    pulumi.export("environment", environment)
    pulumi.export("component_version", "1.0.0")

    # Print deployment status
    print("TCLUSTER cloud core infrastructure configured!")
    print(f"Domain: {domain}")
    print(f"VPC CIDR: {vpc_cidr}")
    print(f"Environment: {environment}")
    print("Next steps:")
    print("  1. Run 'pulumi up' to deploy")
    print("  2. Get nameservers: pulumi stack output domain_nameservers")
    print("  3. Get VPC info: pulumi stack output vpc_id")
    print("  4. Configure NameCheap DNS to point example.com to Route 53 nameservers")
    print("  5. Deploy cluster and persistence infrastructure with references to this stack")


if __name__ == "__main__":
    main()
