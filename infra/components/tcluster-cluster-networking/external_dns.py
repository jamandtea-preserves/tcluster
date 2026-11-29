# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
External DNS Management for TCLUSTER Networking

This module manages automatic DNS record creation and deletion for Kubernetes services.
It deploys External DNS and configures it to work with Route 53 hosted zones.
"""

from typing import Dict, Any, Optional, List
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs

from dns import DNSManager

class ExternalDNSManagerArgs:
    """Arguments for External DNS Manager configuration."""
    
    def __init__(self,
                 k8s_provider: k8s.Provider,
                 dns_manager: DNSManager,
                 cluster: ComponentResource,
                 config: Optional[Dict[str, Any]] = None):
        self.k8s_provider = k8s_provider
        self.dns_manager = dns_manager
        self.cluster = cluster
        self.config = config or {}

class ExternalDNSManager(ComponentResource):
    """
    External DNS Manager Component
    
    Manages automatic DNS record creation for Kubernetes services and ingresses.
    Integrates with Route 53 hosted zones created by the DNS manager.
    """
    
    def __init__(self, 
                 name: str, 
                 args: Dict[str, Any],
                 opts: Optional[ResourceOptions] = None):
        
        super().__init__("tcluster-networking:external-dns:ExternalDNSManager", name, None, opts)
        
        # Parse arguments
        self.k8s_provider = args["k8s_provider"]
        self.dns_manager = args["dns_manager"]
        self.cluster = args["cluster"]
        self.config = args.get("config", {})
        
        # Configuration with defaults
        self.namespace = self.config.get("namespace", "kube-system")
        self.service_account = self.config.get("service_account", "external-dns")
        self.interval = self.config.get("interval", "5m")
        self.policy = self.config.get("policy", "sync")  # sync or upsert-only
        self.registry = self.config.get("registry", "txt")
        self.log_level = self.config.get("log_level", "info")
        
        # Create IAM role and service account
        self._create_iam_integration()
        self._deploy_external_dns()
        
        # Register outputs
        self.register_outputs({
            "service_account_name": Output.from_input(self.service_account),
            "namespace": Output.from_input(self.namespace),
        })
    
    def _create_iam_integration(self) -> None:
        """
        Create IAM role and service account for External DNS.
        """
        
        # Get cluster OIDC provider ARN
        if hasattr(self.cluster, 'oidc_provider_arn'):
            cluster_oidc_arn = self.cluster.oidc_provider_arn
        elif hasattr(self.cluster, 'oidc_provider') and hasattr(self.cluster.oidc_provider, 'arn'):
            cluster_oidc_arn = self.cluster.oidc_provider.arn
        else:
            # Fallback - try to get from cluster outputs
            cluster_oidc_arn = getattr(self.cluster, 'cluster_oidc_provider_arn', None)
        
        if cluster_oidc_arn:
            # Create IAM role using DNS manager
            self.iam_role = self.dns_manager.create_external_dns_role(
                cluster_oidc_arn, 
                self.namespace
            )
        else:
            raise ValueError("Could not determine cluster OIDC provider ARN for External DNS IAM role")
    
    def _deploy_external_dns(self) -> None:
        """
        Deploy External DNS via Helm chart.
        """
        
        # Get domain configurations from DNS manager
        domain_filters = []
        if hasattr(self.dns_manager, 'domain'):
            domain_filters.append(self.dns_manager.domain)
        if hasattr(self.dns_manager, 'env_domain'):
            domain_filters.append(self.dns_manager.env_domain)
        
        if not domain_filters:
            domain_filters = ["example.com"]  # Fallback
        
        # Generate owner ID for TXT records
        environment = getattr(self.dns_manager, 'environment', 'dev')
        owner_id = f"tcluster-{environment}-external-dns"
        
        # Deploy External DNS via Helm
        self.external_dns_release = Release(
            f"external-dns-{environment}",
            chart="external-dns",
            version="1.20.0",  # Pinned 2026-03-06
            namespace=self.namespace,
            repository_opts=RepositoryOptsArgs(
                repo="https://kubernetes-sigs.github.io/external-dns/"
            ),
            values={
                # AWS Route 53 provider configuration
                "provider": "aws",
                "aws": {
                    "region": "us-east-1",  # Default region, can be overridden
                    "zonesCacheDuration": "1h",
                    "batchChangeSize": 1000,
                    "batchChangeInterval": "1s",
                    "preferCNAME": False,
                    "evaluateTargetHealth": True,
                    "zoneTags": []  # Can be used to filter zones
                },
                
                # Domain filtering
                "domainFilters": domain_filters,
                
                # External DNS behavior
                "interval": self.interval,
                "triggerLoopOnEvent": True,  # React to events faster
                "policy": self.policy,
                "registry": self.registry,
                "txtOwnerId": owner_id,
                "txtPrefix": environment,
                
                # Sources to watch for DNS records
                "sources": [
                    "service",
                    "ingress",
                    "gateway-httproute"  # Gateway API HTTPRoute resources (compatible with v1 API)
                    # Note: gateway-grpcroute removed due to version compatibility issues (External DNS expects v1alpha2, we have v1)
                ],
                
                # Service account configuration
                "serviceAccount": {
                    "create": True,
                    "name": self.service_account,
                    "annotations": {
                        "eks.amazonaws.com/role-arn": self.iam_role.arn if hasattr(self, 'iam_role') else ""
                    }
                },
                
                # Pod configuration
                "resources": {
                    "requests": {
                        "cpu": "10m",
                        "memory": "50Mi"
                    },
                    "limits": {
                        "cpu": "100m",
                        "memory": "300Mi"
                    }
                },
                
                # Logging and monitoring
                "logLevel": self.log_level,
                "logFormat": "json",
                "metrics": {
                    "enabled": True,
                    "port": 7979
                },
                
                # Security context
                "securityContext": {
                    "fsGroup": 65534,  # nobody
                    "runAsNonRoot": True,
                    "runAsUser": 65534
                },
                
                # Additional arguments for fine-tuning
                "extraArgs": [
                    f"--txt-cache-interval={self.interval}",
                    "--txt-wildcard-replacement=wildcard",
                    # Note: We want to use hostname annotations, so no --ignore-hostname-annotation
                ],
                
                # Deployment strategy
                "deploymentStrategy": {
                    "type": "Recreate"  # Avoid multiple instances managing same records
                },
                
                # Pod disruption budget
                "podDisruptionBudget": {
                    "enabled": False  # Single replica, so PDB not needed
                },
                
                # Node selection - prefer ARM64 for cost optimization
                "nodeSelector": {},
                "tolerations": [],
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
            opts=ResourceOptions(
                parent=self, 
                provider=self.k8s_provider,
                depends_on=[self.iam_role] if hasattr(self, 'iam_role') else []
            )
        )
    
    def create_dns_endpoint_example(self, hostname: str, target: str) -> k8s.apiextensions.CustomResource:
        """
        Create an example DNSEndpoint custom resource for manual DNS record management.
        
        This is useful for records that don't come from services or ingresses.
        
        Args:
            hostname: The hostname to create (e.g., "api.dev.example.com")
            target: The target for the DNS record (e.g., ALB DNS name)
            
        Returns:
            DNSEndpoint custom resource
        """
        
        return k8s.apiextensions.CustomResource(
            f"{self._name}-dns-endpoint-{hostname.replace('.', '-')}",
            api_version="externaldns.k8s.io/v1alpha1",
            kind="DNSEndpoint",
            metadata={
                "name": hostname.replace('.', '-'),
                "namespace": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "external-dns",
                    "app.kubernetes.io/component": "dns-endpoint"
                }
            },
            spec={
                "endpoints": [
                    {
                        "dnsName": hostname,
                        "recordTTL": 300,
                        "recordType": "CNAME",
                        "targets": [target]
                    }
                ]
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.external_dns_release]
            )
        )
    
    def get_supported_annotations(self) -> Dict[str, str]:
        """
        Get the supported annotations for External DNS integration.
        
        Returns:
            Dictionary of annotation keys and their descriptions
        """
        
        return {
            "external-dns.alpha.kubernetes.io/hostname": "Specify custom hostname for DNS record",
            "external-dns.alpha.kubernetes.io/target": "Override target for DNS record",
            "external-dns.alpha.kubernetes.io/ttl": "Set TTL for DNS record (default: 300)",
            "external-dns.alpha.kubernetes.io/alias": "Use AWS alias records (for ALB)",
            "external-dns.alpha.kubernetes.io/set-identifier": "Set identifier for weighted/latency routing",
            "external-dns.alpha.kubernetes.io/aws-weight": "Set weight for weighted routing", 
            "external-dns.alpha.kubernetes.io/exclude": "Exclude from External DNS management",
        }
    
    @property
    def domain_filters(self) -> List[str]:
        """List of domain filters configured for External DNS."""
        filters = []
        if hasattr(self.dns_manager, 'domain'):
            filters.append(self.dns_manager.domain)
        if hasattr(self.dns_manager, 'env_domain'):
            filters.append(self.dns_manager.env_domain)
        return filters or ["example.com"]