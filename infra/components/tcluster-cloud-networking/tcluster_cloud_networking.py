# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cloud Networking Component

Manages shared cloud networking infrastructure including:
- Root domain hosted zones
- VPC with public/private subnets and NAT gateways
- Cross-account DNS permissions (future)
- Shared SSL certificates (future)
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_aws as aws
import pulumi_awsx as awsx


class TclusterCloudNetworking(ComponentResource):
    """
    TCLUSTER Cloud Networking Component

    Creates and manages shared networking infrastructure that multiple
    clusters can reference, including root domain zones and delegation
    infrastructure.

    This component is designed to be deployed once per organization
    and referenced by multiple cluster deployments.
    """

    def __init__(self,
                 name: str,
                 args: Dict[str, Any],
                 opts: Optional[ResourceOptions] = None):

        super().__init__("tcluster-cloud:networking:TclusterCloudNetworking", name, None, opts)

        # Parse arguments
        self.domain = args.get("domain", "tc.example.com")
        self.tags = args.get("tags", {})
        self.vpc_config = args.get("vpc_config", {})

        # Set up component naming
        self._name = name

        # Create cloud networking infrastructure
        self._create_domain_infrastructure()
        self._create_vpc_infrastructure()

        # Register outputs
        self.register_outputs({
            "domain": self.domain,
            "domain_zone_id": self.domain_zone_id,
            "domain_zone_arn": self.domain_zone_arn,
            "domain_nameservers": self.domain_nameservers,
            "vpc_id": self.vpc_id,
            "public_subnet_ids": self.public_subnet_ids,
            "private_subnet_ids": self.private_subnet_ids,
        })

    def _create_domain_infrastructure(self) -> None:
        """Create the root domain hosted zone and associated infrastructure."""

        # Create the root domain hosted zone
        self.domain_zone = aws.route53.Zone(
            f"{self._name}-domain-zone",
            name=self.domain,
            comment=f"TCLUSTER cloud root domain: {self.domain}",
            tags={
                **self.tags,
                "Component": "tcluster-cloud-networking",
                "Domain": self.domain,
                "ManagedBy": "Pulumi",
                "Purpose": "cloud-networking"
            },
            opts=ResourceOptions(parent=self)
        )

        # Future: Add IAM roles for cross-account access if needed
        # Future: Add shared SSL certificates if needed
        # Future: Add monitoring for DNS health

    def _create_vpc_infrastructure(self) -> None:
        """Create the VPC with public/private subnets and NAT gateways."""

        # Parse VPC configuration
        cidr_block = self.vpc_config.get("cidr_block", "10.2.0.0/16")
        az_count = self.vpc_config.get("az_count", 3)
        enable_dns_hostnames = self.vpc_config.get("enable_dns_hostnames", True)
        enable_dns_support = self.vpc_config.get("enable_dns_support", True)
        enable_nat_gateways = self.vpc_config.get("enable_nat_gateways", True)

        # Default tags
        default_tags = {
            "ManagedBy": "Pulumi",
            "Component": "tcluster-cloud-networking",
        }
        combined_tags = {**default_tags, **self.tags}

        # Create VPC with generic configuration (no EKS-specific tags)
        self.vpc = awsx.ec2.Vpc(
            f"{self._name}-vpc",
            cidr_block=cidr_block,
            enable_dns_hostnames=enable_dns_hostnames,
            enable_dns_support=enable_dns_support,
            tags={"Name": f"{self._name}-vpc", **combined_tags},
            subnet_specs=[
                # Public subnets (generic, no EKS tags)
                awsx.ec2.SubnetSpecArgs(
                    type=awsx.ec2.SubnetType.PUBLIC,
                    tags={**combined_tags}
                ),
                # Private subnets (generic, no EKS tags)
                awsx.ec2.SubnetSpecArgs(
                    type=awsx.ec2.SubnetType.PRIVATE,
                    tags={**combined_tags}
                ) if enable_nat_gateways else None,
            ],
            subnet_strategy="Auto",
            number_of_availability_zones=az_count,
            opts=ResourceOptions(parent=self)
        )

    # =====================================
    # Properties (Outputs)
    # =====================================

    @property
    def domain_zone_id(self) -> Output[str]:
        """Route 53 hosted zone ID for the root domain."""
        return self.domain_zone.zone_id

    @property
    def domain_zone_arn(self) -> Output[str]:
        """Route 53 hosted zone ARN for the root domain."""
        return self.domain_zone.arn

    @property
    def domain_nameservers(self) -> Output[list]:
        """Route 53 nameservers for the root domain (for DNS provider setup)."""
        return self.domain_zone.name_servers

    @property
    def vpc_id(self) -> Output[str]:
        """VPC ID for the shared networking infrastructure."""
        return self.vpc.vpc_id

    @property
    def public_subnet_ids(self) -> Output[list]:
        """Public subnet IDs from the shared VPC."""
        return self.vpc.public_subnet_ids

    @property
    def private_subnet_ids(self) -> Output[list]:
        """Private subnet IDs from the shared VPC."""
        return self.vpc.private_subnet_ids

    # =====================================
    # Helper Methods
    # =====================================

    def get_domain_info(self) -> Dict[str, Any]:
        """
        Get domain configuration information for documentation/debugging.

        Returns:
            Dictionary with domain configuration details
        """
        return {
            "domain": self.domain,
            "component": "tcluster-cloud-networking",
            "version": "1.0.0",
            "purpose": "Root domain management for TCLUSTER infrastructure"
        }
