# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Networking Component

Provides comprehensive L7 networking for the TCLUSTER cluster using Envoy Gateway
as the single edge proxy for all HTTP/HTTPS traffic:

- DNS management via Route 53  
- SSL certificate automation via cert-manager with wildcard certificates
- Envoy Gateway as THE L7 edge proxy (handles ALL HTTP/HTTPS traffic)
- External DNS for automatic DNS record management
- Support for both path-based and subdomain-based routing patterns
- Optional Tailscale integration for private services
"""

from typing import Dict, Any, Optional, List, Union
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output, Input
import pulumi_kubernetes as k8s

from dns import DNSManager
from alb import ALBControllerManager
from certs import CertificateManager  
from external_dns import ExternalDNSManager
from gateway import EnvoyGatewayManager
from tailscale import TailscaleManager

class TclusterClusterNetworkingArgs:
    """
    Arguments for the TclusterNetworking component.
    
    This class defines all the configuration options available for the 
    networking component, with sensible defaults for most options.
    """
    
    def __init__(self,
                 # Required arguments
                 k8s_provider: k8s.Provider,
                 
                 # Cluster information (for platform-only deployment)
                 cluster_name: Optional[str] = None,
                 oidc_provider_arn: Optional[str] = None,
                 vpc_id: Optional[str] = None,
                 
                 # Optional: For monolithic deployment, can still pass cluster object
                 cluster: Optional[ComponentResource] = None,
                 
                 # DNS configuration  
                 cluster_domain: str = "dev.example.com",  # NEW: Full cluster domain
                 parent_domain_zone_id: Optional[str] = None,     # NEW: Required for delegation
                 environment: str = "dev",
                 ssl_email: str = "admin@example.com",
                 
                 # Backward compatibility (deprecated)
                 domain: Optional[str] = None,  # DEPRECATED: Use cluster_domain instead
                 
                 # Component feature flags
                 dns_enabled: bool = True,
                 envoy_gateway_enabled: bool = True,
                 alb_controller_enabled: bool = True,  # Required for multi-port NLB support
                 cert_manager_enabled: bool = True,
                 external_dns_enabled: bool = True,
                 tailscale_enabled: bool = False,  # Optional for private services
                 
                 # Envoy Gateway configuration
                 envoy_gateway_config: Optional[Dict[str, Any]] = None,
                 
                 # AWS Load Balancer Controller configuration
                 alb_controller_config: Optional[Dict[str, Any]] = None,
                 
                 # cert-manager configuration
                 cert_manager_config: Optional[Dict[str, Any]] = None,
                 
                 # External DNS configuration
                 external_dns_config: Optional[Dict[str, Any]] = None,
                 
                 # Tailscale configuration
                 tailscale_oauth_client_id: Optional[str] = None,
                 tailscale_oauth_client_secret: Optional[Input[str]] = None,
                 tailscale_config: Optional[Dict[str, Any]] = None,
                 
                 # Observability configuration
                 observability_enabled: bool = True,
                 metrics_scrape_interval: str = "30s",
                 
                 # Additional tags
                 tags: Optional[Dict[str, str]] = None):
        
        self.cluster = cluster
        self.k8s_provider = k8s_provider
        
        # New individual cluster parameters for platform deployment
        self.cluster_name = cluster_name
        self.oidc_provider_arn = oidc_provider_arn
        self.vpc_id = vpc_id
        self.cluster_domain = cluster_domain
        self.parent_domain_zone_id = parent_domain_zone_id
        self.environment = environment  
        self.ssl_email = ssl_email
        
        # Backward compatibility handling
        if domain and not cluster_domain:
            # Old pattern: domain + environment
            self.cluster_domain = f"{environment}.{domain}"
        self.domain = domain  # Keep for backward compatibility
        
        # Tailscale configuration
        self.tailscale_oauth_client_id = tailscale_oauth_client_id
        self.tailscale_oauth_client_secret = tailscale_oauth_client_secret
        
        # Feature flags
        self.dns_enabled = dns_enabled
        self.envoy_gateway_enabled = envoy_gateway_enabled
        self.alb_controller_enabled = alb_controller_enabled
        self.cert_manager_enabled = cert_manager_enabled
        self.external_dns_enabled = external_dns_enabled
        self.tailscale_enabled = tailscale_enabled
        
        # Component configurations with defaults
        self.envoy_gateway_config = envoy_gateway_config or {
            "replicas": 2,
            "namespace": "envoy-gateway-system"
        }
        
        self.alb_controller_config = alb_controller_config or {
            "namespace": "kube-system",
            "service_account": "aws-load-balancer-controller",
            "chart_version": "1.8.1"
        }
        
        self.cert_manager_config = cert_manager_config or {
            "namespace": "cert-manager",
            "issuer_name": f"letsencrypt-{environment}"
        }
        
        self.external_dns_config = external_dns_config or {
            "namespace": "kube-system", 
            "service_account": "external-dns",
            "interval": "5m"
        }
        
        self.tailscale_config = tailscale_config or {
            "namespace": "tailscale",
            "chart_version": "1.94.2"
        }
        
        # Observability configuration
        self.observability_enabled = observability_enabled
        self.metrics_scrape_interval = metrics_scrape_interval
        
        self.tags = tags or {}


class TclusterClusterNetworking(ComponentResource):
    """
    TCLUSTER Networking Component
    
    This component provides a complete L7 networking solution for the TCLUSTER cluster
    using Envoy Gateway as the single edge proxy for ALL HTTP/HTTPS traffic.
    
    Architecture:
    - Single Envoy Gateway NLB handles all ingress traffic
    - Wildcard SSL certificate for *.dev.example.com
    - Services register via HTTPRoutes with two patterns:
      1. Path-based: gateway.dev.example.com/service-name
      2. Subdomain: service-name.dev.example.com
    - Optional Tailscale for private/admin services
    """
    
    def __init__(self, 
                 name: str, 
                 args: Union[TclusterClusterNetworkingArgs, Dict[str, Any]], 
                 opts: Optional[ResourceOptions] = None):
        """
        Initialize the TCLUSTER Networking component.
        
        Args:
            name: The name of this component instance
            args: Component configuration arguments
            opts: Pulumi resource options
        """
        
        super().__init__("tcluster-cluster-networking:index:TclusterClusterNetworking", name, None, opts)
        
        # Handle both dict and typed args for flexibility
        if isinstance(args, dict):
            # Convert dict to typed args for internal use
            self.args = TclusterClusterNetworkingArgs(**args)
        else:
            self.args = args
            
        # Store component dependencies
        self.k8s_provider = self.args.k8s_provider
        
        # Handle cluster object - either use provided cluster or create internal wrapper
        if self.args.cluster:
            # Monolithic deployment - use provided cluster
            self.cluster = self.args.cluster
        elif self.args.cluster_name and self.args.oidc_provider_arn and self.args.vpc_id:
            # Platform deployment - create internal cluster wrapper from individual values
            class ClusterInfo:
                def __init__(self, cluster_name, oidc_provider_arn, vpc_id):
                    self.cluster_name = cluster_name
                    self.oidc_provider_arn = oidc_provider_arn
                    self.vpc_id = vpc_id
                    self.name = cluster_name  # For backward compatibility
            
            self.cluster = ClusterInfo(
                self.args.cluster_name,
                self.args.oidc_provider_arn, 
                self.args.vpc_id
            )
        else:
            raise ValueError("Must provide either 'cluster' object OR individual cluster parameters (cluster_name, oidc_provider_arn, vpc_id)")
        
        # Initialize component managers
        self.dns_manager: Optional[DNSManager] = None
        self.alb_controller_manager: Optional[ALBControllerManager] = None
        self.cert_manager: Optional[CertificateManager] = None  
        self.external_dns_manager: Optional[ExternalDNSManager] = None
        self.envoy_gateway_manager: Optional[EnvoyGatewayManager] = None
        self.tailscale_manager: Optional[TailscaleManager] = None
        
        # Observability resources
        self.servicemonitors: Dict[str, Any] = {}
        
        # Deploy networking components in order
        self._deploy_components()
        
        # Register outputs
        self.register_outputs({
            "env_zone_id": self.env_zone_id,
            "gateway_endpoint": self.gateway_endpoint,
            "cluster_issuer_name": self.cluster_issuer_name,
            "tailscale_enabled": Output.from_input(self.args.tailscale_enabled),
        })
    
    def _deploy_components(self) -> None:
        """
        Deploy all networking components in the correct dependency order.
        
        Order is important:
        1. DNS infrastructure (Route 53 zones)
        2. AWS Load Balancer Controller (required for multi-port NLB support)
        3. cert-manager (SSL certificate management with wildcard cert)
        4. External DNS (automatic DNS record creation)
        5. Envoy Gateway (THE L7 edge proxy for all HTTP/HTTPS traffic)
        6. Tailscale (optional private services)
        """
        
        # Phase 1: DNS Infrastructure
        if self.args.dns_enabled:
            self.dns_manager = DNSManager(
                f"{self._name}-dns",
                {
                    "cluster_domain": self.args.cluster_domain,
                    "parent_domain_zone_id": self.args.parent_domain_zone_id,
                    "environment": self.args.environment,
                    "tags": self.args.tags,
                    
                    # Backward compatibility
                    "domain": self.args.domain,
                },
                ResourceOptions(parent=self)
            )
        
        # Phase 2: AWS Load Balancer Controller (for multi-port NLB support)
        if self.args.alb_controller_enabled:
            alb_config = self.args.alb_controller_config.copy()
            if self.cluster and hasattr(self.cluster, 'vpc_id'):
                alb_config['vpc_id'] = self.cluster.vpc_id
            
            self.alb_controller_manager = ALBControllerManager(
                f"{self._name}-alb-controller",
                {
                    "k8s_provider": self.k8s_provider,
                    "cluster": self.cluster,
                    "config": alb_config,
                },
                ResourceOptions(parent=self, depends_on=[self.cluster] if self.args.cluster else None)
            )
        
        # Phase 3: SSL Certificate Management
        if self.args.cert_manager_enabled:
            # Build dependency list - cert-manager needs ALB Controller webhook to be ready
            cert_depends_on = []
            if self.args.cluster:
                cert_depends_on.append(self.cluster)
            if self.alb_controller_manager:
                # Depend on the actual Helm release, not just the manager object
                cert_depends_on.append(self.alb_controller_manager.alb_controller_release)
                
            self.cert_manager = CertificateManager(
                f"{self._name}-certs",
                {
                    "k8s_provider": self.k8s_provider,
                    "dns_manager": self.dns_manager,
                    "cluster": self.cluster,
                    "ssl_email": self.args.ssl_email,
                    "config": self.args.cert_manager_config,
                },
                ResourceOptions(parent=self, depends_on=cert_depends_on if cert_depends_on else None)
            )
        
        # Phase 4: External DNS (depends on DNS zones)
        if self.args.external_dns_enabled and self.dns_manager:
            self.external_dns_manager = ExternalDNSManager(
                f"{self._name}-external-dns", 
                {
                    "k8s_provider": self.k8s_provider,
                    "dns_manager": self.dns_manager,
                    "cluster": self.cluster,
                    "config": self.args.external_dns_config,
                },
                ResourceOptions(parent=self, depends_on=([self.cluster] if self.args.cluster else []) + [self.dns_manager] if self.dns_manager else [])
            )
        
        # Phase 5: Envoy Gateway (THE L7 edge proxy for all HTTP/HTTPS traffic)  
        if self.args.envoy_gateway_enabled:
            dependencies = [self.cluster] if self.args.cluster else []
            if self.cert_manager:
                dependencies.append(self.cert_manager)
                
            self.envoy_gateway_manager = EnvoyGatewayManager(
                f"{self._name}-envoy-gateway",
                {
                    "k8s_provider": self.k8s_provider,
                    "cluster": self.cluster,
                    "cert_manager": self.cert_manager,
                    "environment": self.args.environment,
                    "cluster_domain": self.args.cluster_domain,  # FIX: Use cluster_domain instead of deprecated domain
                    "config": self.args.envoy_gateway_config,
                },
                ResourceOptions(parent=self, depends_on=dependencies)
            )
        
        # Phase 6: Tailscale (private services and dev containers)
        if self.args.tailscale_enabled and self.args.tailscale_oauth_client_id and self.args.tailscale_oauth_client_secret:
            self.tailscale_manager = TailscaleManager(
                f"{self._name}-tailscale",
                {
                    "k8s_provider": self.k8s_provider,
                    "cluster": self.cluster,
                    "oauth_client_id": self.args.tailscale_oauth_client_id,
                    "oauth_client_secret": self.args.tailscale_oauth_client_secret,
                    "config": self.args.tailscale_config,
                },
                ResourceOptions(parent=self, depends_on=[self.cluster] if self.args.cluster else None)
            )
        
        # Phase 7: Observability (ServiceMonitors for networking metrics)
        if self.args.observability_enabled:
            self._deploy_observability()
    
    def _deploy_observability(self) -> None:
        """
        Deploy ServiceMonitor resources for networking component metrics collection.
        
        Creates ServiceMonitors for:
        - cert-manager: Certificate management metrics
        - external-dns: DNS record management metrics  
        - envoy-gateway: L7 gateway traffic metrics
        - aws-load-balancer-controller: Load balancer metrics
        """
        
        # cert-manager ServiceMonitor
        if self.cert_manager:
            self.servicemonitors["cert-manager"] = k8s.apiextensions.CustomResource(
                f"{self._name}-cert-manager-metrics",
                api_version="monitoring.coreos.com/v1",
                kind="ServiceMonitor",
                metadata={
                    "name": "cert-manager-metrics", 
                    "namespace": "cert-manager",
                    "labels": {
                        "app": "cert-manager",
                        "app.kubernetes.io/name": "cert-manager",
                        "app.kubernetes.io/component": "controller",
                        "tcluster.jamandtea.net/monitoring": "enabled"
                    }
                },
                spec={
                    "selector": {
                        "matchLabels": {
                            "app": "cert-manager",
                            "app.kubernetes.io/component": "controller"
                        }
                    },
                    "endpoints": [{
                        "port": "metrics",
                        "interval": self.args.metrics_scrape_interval,
                        "path": "/metrics"
                    }]
                },
                opts=ResourceOptions(parent=self, provider=self.k8s_provider, depends_on=[self.cert_manager])
            )
        
        # External DNS ServiceMonitor  
        if self.external_dns_manager:
            self.servicemonitors["external-dns"] = k8s.apiextensions.CustomResource(
                f"{self._name}-external-dns-metrics",
                api_version="monitoring.coreos.com/v1", 
                kind="ServiceMonitor",
                metadata={
                    "name": "external-dns-metrics",
                    "namespace": "kube-system", 
                    "labels": {
                        "app.kubernetes.io/name": "external-dns",
                        "tcluster.jamandtea.net/monitoring": "enabled"
                    }
                },
                spec={
                    "selector": {
                        "matchLabels": {
                            "app.kubernetes.io/name": "external-dns"
                        }
                    },
                    "endpoints": [{
                        "port": "http",
                        "interval": self.args.metrics_scrape_interval,
                        "path": "/metrics"
                    }]
                },
                opts=ResourceOptions(parent=self, provider=self.k8s_provider, depends_on=[self.external_dns_manager])
            )
        
        # Envoy Gateway ServiceMonitor
        if self.envoy_gateway_manager:
            self.servicemonitors["envoy-gateway"] = k8s.apiextensions.CustomResource(
                f"{self._name}-envoy-gateway-metrics",
                api_version="monitoring.coreos.com/v1",
                kind="ServiceMonitor", 
                metadata={
                    "name": "envoy-gateway-metrics",
                    "namespace": "envoy-gateway-system",
                    "labels": {
                        "app.kubernetes.io/name": "gateway-helm",
                        "control-plane": "envoy-gateway",
                        "tcluster.jamandtea.net/monitoring": "enabled"
                    }
                },
                spec={
                    "selector": {
                        "matchLabels": {
                            "control-plane": "envoy-gateway"
                        }
                    },
                    "endpoints": [{
                        "port": "metrics",
                        "interval": self.args.metrics_scrape_interval,
                        "path": "/metrics" 
                    }]
                },
                opts=ResourceOptions(parent=self, provider=self.k8s_provider, depends_on=[self.envoy_gateway_manager])
            )
        
        # AWS Load Balancer Controller ServiceMonitor
        if self.alb_controller_manager:
            self.servicemonitors["aws-load-balancer-controller"] = k8s.apiextensions.CustomResource(
                f"{self._name}-aws-load-balancer-controller-metrics",
                api_version="monitoring.coreos.com/v1",
                kind="ServiceMonitor",
                metadata={
                    "name": "aws-load-balancer-controller-metrics",
                    "namespace": "kube-system",
                    "labels": {
                        "app.kubernetes.io/name": "aws-load-balancer-controller",
                        "app.kubernetes.io/component": "controller",
                        "tcluster.jamandtea.net/monitoring": "enabled"
                    }
                },
                spec={
                    "selector": {
                        "matchLabels": {
                            "app.kubernetes.io/name": "aws-load-balancer-controller",
                            "app.kubernetes.io/component": "controller"
                        }
                    },
                    "endpoints": [{
                        "port": "metrics",
                        "interval": self.args.metrics_scrape_interval,
                        "path": "/metrics"
                    }]
                },
                opts=ResourceOptions(parent=self, provider=self.k8s_provider, depends_on=[self.alb_controller_manager])
            )
    
    @property  
    def env_zone_id(self) -> Output[str]:
        """Route 53 hosted zone ID for the environment subdomain."""
        if self.dns_manager:
            return self.dns_manager.env_zone_id
        return Output.from_input("")
    
    @property
    def gateway_endpoint(self) -> Output[str]:
        """Envoy Gateway endpoint for default HTTPS services."""
        if self.envoy_gateway_manager:
            return self.envoy_gateway_manager.gateway_endpoint
        return Output.from_input("")
    
    
    @property
    def cluster_issuer_name(self) -> Output[str]:
        """cert-manager ClusterIssuer name for SSL certificates."""
        if self.cert_manager:
            return self.cert_manager.cluster_issuer_name
        return Output.from_input("")