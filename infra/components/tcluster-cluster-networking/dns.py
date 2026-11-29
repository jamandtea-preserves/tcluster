# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
DNS Management for TCLUSTER Networking

This module manages Route 53 hosted zones and DNS infrastructure for the TCLUSTER cluster.
It creates the DNS foundation that other networking components depend on.

DNS Hierarchy:
- the parent zone (managed outside this stack; delegate a subdomain here)
- {domain}, e.g. example.com (hosted zone managed by this component)
- {env}.example.com (e.g., dev.example.com)
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_aws as aws

class DNSManagerArgs:
    """Arguments for DNS manager configuration."""
    
    def __init__(self,
                 domain: str = "example.com",
                 environment: str = "dev", 
                 tags: Optional[Dict[str, str]] = None):
        self.domain = domain
        self.environment = environment
        self.tags = tags or {}

class DNSManager(ComponentResource):
    """
    DNS Manager Component
    
    Manages Route 53 hosted zones for the TCLUSTER networking infrastructure.
    Creates both the main domain zone and environment-specific subdomains.
    """
    
    def __init__(self, 
                 name: str, 
                 args: Dict[str, Any],
                 opts: Optional[ResourceOptions] = None):
        
        super().__init__("tcluster-networking:dns:DNSManager", name, None, opts)
        
        # Parse arguments  
        self.cluster_domain = args.get("cluster_domain", "dev.example.com")
        self.parent_domain_zone_id = args.get("parent_domain_zone_id")  # Required for delegation
        self.environment = args.get("environment", "dev")
        self.tags = args.get("tags", {})
        
        # For backward compatibility, support old domain + environment pattern
        if "domain" in args and "cluster_domain" not in args:
            self.cluster_domain = f"{self.environment}.{args['domain']}"
        
        # The cluster domain is what we manage (e.g., "dev.example.com")
        self.env_domain = self.cluster_domain
        
        # Create DNS infrastructure
        self._create_hosted_zones()
        self._create_iam_roles()
        
        # Register outputs
        self.register_outputs({
            "cluster_zone_id": self.cluster_zone_id,
            "cluster_domain": self.cluster_domain,
            "env_zone_id": self.env_zone_id,  # Keep for backward compatibility
            "cluster_zone_nameservers": self.cluster_zone_nameservers,
            "env_zone_nameservers": self.env_zone_nameservers,  # Keep for backward compatibility
            "external_dns_role_arn": self.external_dns_role_arn,
        })
    
    def _create_hosted_zones(self) -> None:
        """
        Create Route 53 hosted zone for cluster DNS management.
        
        NEW ARCHITECTURE:
        - Creates ONLY the cluster subdomain zone (e.g., dev.example.com) 
        - Creates NS delegation record in parent zone (managed by tcluster-cloud-core)
        - Parent domain zone is expected to exist and be provided via parent_domain_zone_id
        """
        
        # Validate required parameters
        if not self.parent_domain_zone_id:
            raise ValueError(
                "parent_domain_zone_id is required for DNS delegation. "
                "This should reference the domain zone ID from tcluster-cloud-core stack."
            )
        
        # Create ONLY the cluster subdomain hosted zone (no root domain zone)
        self.env_zone = aws.route53.Zone(
            f"{self._name}-cluster-zone", 
            name=self.cluster_domain,  # e.g., "dev.example.com"
            comment=Output.from_input(self.cluster_domain).apply(lambda d: f"TCLUSTER cluster domain: {d}"),
            tags={
                **self.tags,
                "Component": "tcluster-cluster-networking",
                "Type": "cluster-zone", 
                "Domain": Output.from_input(self.cluster_domain),
                "Environment": self.environment,
                "ManagedBy": "tcluster-cluster-networking"
            },
            opts=ResourceOptions(parent=self)
        )
        
        # Create NS delegation record in parent zone (from tcluster-cloud-core)
        # This tells DNS queries for cluster_domain to use this zone's nameservers
        self.cluster_delegation = aws.route53.Record(
            f"{self._name}-cluster-delegation",
            zone_id=self.parent_domain_zone_id,  # Parent zone managed by cloud-core
            name=self.cluster_domain,  # Full cluster domain name
            type="NS",
            ttl=300,
            records=self.env_zone.name_servers,
            opts=ResourceOptions(parent=self, depends_on=[self.env_zone])
        )
    
    def _create_iam_roles(self) -> None:
        """
        Create IAM roles and policies for DNS management.
        
        Creates roles for:
        1. External DNS controller (Route 53 record management)
        2. cert-manager (DNS01 challenge for SSL certificates)
        """
        
        # External DNS IAM policy for Route 53 management
        # Use Output.all to handle Pulumi Output values properly
        external_dns_policy_doc = Output.all(
            env_zone_id=self.env_zone.zone_id
        ).apply(lambda args: {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": [
                        "route53:ChangeResourceRecordSets"
                    ],
                    "Resource": [
                        "arn:aws:route53:::hostedzone/" + str(args['env_zone_id'])
                    ]
                },
                {
                    "Effect": "Allow", 
                    "Action": [
                        "route53:ListHostedZones",
                        "route53:ListResourceRecordSets",
                        "route53:ListTagsForResource"
                    ],
                    "Resource": ["*"]
                }
            ]
        })
        
        # Create IAM policy for External DNS
        self.external_dns_policy = aws.iam.Policy(
            f"{self._name}-external-dns-policy",
            name=f"tcluster-{self.environment}-external-dns-policy",
            description="Policy for External DNS to manage Route 53 records",
            policy=pulumi.Output.json_dumps(external_dns_policy_doc),
            tags={
                **self.tags,
                "Component": "tcluster-networking",
                "Purpose": "external-dns",
            },
            opts=ResourceOptions(parent=self)
        )
    
    @property 
    def cluster_zone_id(self) -> Output[str]:
        """Route 53 zone ID for the cluster domain."""
        return self.env_zone.zone_id
    
    @property
    def env_zone_id(self) -> Output[str]:
        """Route 53 zone ID for the environment subdomain."""
        return self.env_zone.zone_id
    
    @property
    def cluster_zone_nameservers(self) -> Output[list]:
        """Nameservers for the cluster domain zone."""
        return self.env_zone.name_servers
    
    @property 
    def env_zone_nameservers(self) -> Output[list]:
        """Nameservers for the environment zone."""
        return self.env_zone.name_servers
    
    @property
    def external_dns_role_arn(self) -> Output[str]:
        """IAM role ARN for External DNS service account."""
        # This will be created by the External DNS manager
        # For now, return the policy ARN as a placeholder
        return self.external_dns_policy.arn
    
    def create_external_dns_role(self, cluster_oidc_provider_arn: Output[str], namespace: str = "kube-system") -> aws.iam.Role:
        """
        Create IAM role for External DNS with OIDC trust relationship.
        
        Args:
            cluster_oidc_provider_arn: EKS cluster OIDC provider ARN
            namespace: Kubernetes namespace for External DNS service account
            
        Returns:
            IAM role for External DNS service account
        """
        
        # Create IAM role with OIDC trust relationship
        assume_role_policy = pulumi.Output.all(
            oidc_arn=cluster_oidc_provider_arn
        ).apply(lambda args: {
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Principal": {
                    "Federated": args["oidc_arn"]
                },
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {
                    "StringEquals": {
                        f"{args['oidc_arn'].split('oidc-provider/')[-1]}:sub": f"system:serviceaccount:{namespace}:external-dns",
                        f"{args['oidc_arn'].split('oidc-provider/')[-1]}:aud": "sts.amazonaws.com"
                    }
                }
            }]
        })
        
        external_dns_role = aws.iam.Role(
            f"{self._name}-external-dns-role",
            name=f"tcluster-{self.environment}-external-dns-role",
            assume_role_policy=pulumi.Output.json_dumps(assume_role_policy),
            tags={
                **self.tags,
                "Component": "tcluster-networking",
                "Purpose": "external-dns",
            },
            opts=ResourceOptions(parent=self)
        )
        
        # Attach the policy to the role
        aws.iam.RolePolicyAttachment(
            f"{self._name}-external-dns-role-attachment",
            role=external_dns_role.name,
            policy_arn=self.external_dns_policy.arn,
            opts=ResourceOptions(parent=external_dns_role)
        )
        
        return external_dns_role
    
    def create_cert_manager_role(self, cluster_oidc_provider_arn: Output[str], namespace: str = "cert-manager") -> aws.iam.Role:
        """
        Create IAM role for cert-manager with Route 53 permissions for DNS01 challenges.
        
        Args:
            cluster_oidc_provider_arn: EKS cluster OIDC provider ARN
            namespace: Kubernetes namespace for cert-manager service account
            
        Returns:
            IAM role for cert-manager service account
        """
        
        # cert-manager needs similar Route 53 permissions for DNS01 challenges
        # Use Output.all to handle Pulumi Output values properly
        cert_manager_policy_doc = Output.all(
            env_zone_id=self.env_zone.zone_id
        ).apply(lambda args: {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": [
                        "route53:GetChange"
                    ],
                    "Resource": "arn:aws:route53:::change/*"
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "route53:ChangeResourceRecordSets",
                        "route53:ListResourceRecordSets"
                    ],
                    "Resource": [
                        "arn:aws:route53:::hostedzone/" + str(args['env_zone_id'])
                    ]
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "route53:ListHostedZonesByName"
                    ],
                    "Resource": "*"
                }
            ]
        })
        
        # Create policy for cert-manager
        cert_manager_policy = aws.iam.Policy(
            f"{self._name}-cert-manager-policy",
            name=f"tcluster-{self.environment}-cert-manager-policy", 
            description="Policy for cert-manager DNS01 challenges via Route 53",
            policy=pulumi.Output.json_dumps(cert_manager_policy_doc),
            tags={
                **self.tags,
                "Component": "tcluster-networking",
                "Purpose": "cert-manager",
            },
            opts=ResourceOptions(parent=self)
        )
        
        # Create trust policy for OIDC
        assume_role_policy = pulumi.Output.all(
            oidc_arn=cluster_oidc_provider_arn
        ).apply(lambda args: {
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Principal": {
                    "Federated": args["oidc_arn"] 
                },
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {
                    "StringEquals": {
                        f"{args['oidc_arn'].split('oidc-provider/')[-1]}:sub": f"system:serviceaccount:{namespace}:cert-manager",
                        f"{args['oidc_arn'].split('oidc-provider/')[-1]}:aud": "sts.amazonaws.com"
                    }
                }
            }]
        })
        
        # Create IAM role
        cert_manager_role = aws.iam.Role(
            f"{self._name}-cert-manager-role",
            name=f"tcluster-{self.environment}-cert-manager-role",
            assume_role_policy=pulumi.Output.json_dumps(assume_role_policy),
            tags={
                **self.tags,
                "Component": "tcluster-networking", 
                "Purpose": "cert-manager",
            },
            opts=ResourceOptions(parent=self)
        )
        
        # Attach policy to role
        aws.iam.RolePolicyAttachment(
            f"{self._name}-cert-manager-role-attachment",
            role=cert_manager_role.name,
            policy_arn=cert_manager_policy.arn,
            opts=ResourceOptions(parent=cert_manager_role)
        )
        
        return cert_manager_role