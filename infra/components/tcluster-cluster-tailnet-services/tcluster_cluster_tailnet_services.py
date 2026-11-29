#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster Tailnet Services Component

Exposes foundational platform services to the Tailscale network for secure access.
This is NOT an auto-discovery operator - it's an explicit list of known-safe internal
tools that platform engineers need access to.

No risk of accidentally exposing production services since everything is hardcoded.
"""

import pulumi
import pulumi_kubernetes as k8s
from typing import Optional, Dict, Any, List
from dataclasses import dataclass

@dataclass
class ServiceConfig:
    """Configuration for a service to expose via Tailscale"""
    name: str                # Original service name
    namespace: str          # Service namespace
    port: int              # Service port
    tailnet_name: str      # Name for Tailscale (e.g., "alloy-metrics")
    description: str       # Human-readable description

class TclusterClusterTailnetServices(pulumi.ComponentResource):
    """
    Exposes foundational platform services to Tailscale network.
    
    This component creates Tailscale-exposed LoadBalancer services for
    pre-defined platform services that have web UIs or APIs useful for
    platform engineers and operators.
    """
    
    # Hardcoded list of foundational services - NO AUTO-DISCOVERY
    FOUNDATIONAL_SERVICES = [
        # Monitoring dashboards (using actual service names from deployment)
        ServiceConfig(
            name="example-monitoring-alloy-metrics",
            namespace="grafana",
            port=12345,
            tailnet_name="alloy-metrics",
            description="Alloy metrics pipeline UI"
        ),
        ServiceConfig(
            name="example-monitoring-alloy-logs",
            namespace="grafana", 
            port=12345,
            tailnet_name="alloy-logs",
            description="Alloy logs pipeline UI"
        ),
        ServiceConfig(
            name="example-monitoring-alloy-receiver",
            namespace="grafana",
            port=12345,
            tailnet_name="alloy-receiver",
            description="Alloy OTLP receiver UI"
        ),
        ServiceConfig(
            name="example-monitoring-alloy-singleton",
            namespace="grafana",
            port=12345,
            tailnet_name="alloy-singleton",
            description="Alloy singleton jobs UI"
        ),
        
        # Admin interfaces
        ServiceConfig(
            name="envoy-gateway",
            namespace="envoy-gateway-system",
            port=19000,
            tailnet_name="envoy-admin",
            description="Envoy Gateway admin console"
        ),
        
        # Note: Removed metrics endpoints (gpu-operator:8080, kai-*:8080)
        # These are Prometheus metrics endpoints, not web UIs, so no need for Tailscale exposure
        
        # Metrics endpoints
        ServiceConfig(
            name="example-monitoring-kube-state-metrics",
            namespace="grafana",
            port=8080,
            tailnet_name="kube-state-metrics",
            description="Kubernetes state metrics"
        ),
    ]
    
    def __init__(self, name: str, args: Optional[Dict[str, Any]] = None, opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("jamandtea:tcluster:ClusterTailnetServices", name, None, opts)
        
        args = args or {}
        
        # Required dependencies
        self.k8s_provider = args.get("k8s_provider")
        self.environment = args.get("environment", "dev")
        self.cluster_name = args.get("cluster_name", "tcluster")
        self.tailnet_domain = args.get("tailnet_domain", "example.ts.net")
        
        # Track created services for outputs
        self._exposed_services = {}
        
        # Create Tailscale-exposed services
        self._create_tailscale_services()
        
        # Register outputs
        self.register_outputs({
            "exposed_services": self._exposed_services,
            "service_urls": self._build_service_urls()
        })
    
    @property
    def service_urls(self):
        """Property to access service URLs"""
        return self._build_service_urls()
    
    @property 
    def exposed_services(self):
        """Property to access exposed services info"""
        return self._exposed_services
    
    def _create_tailscale_services(self):
        """Create Tailscale LoadBalancer services for all foundational services"""
        
        for svc_config in self.FOUNDATIONAL_SERVICES:
            actual_service_name = self._resolve_service_name(svc_config)
            if not actual_service_name:
                continue
            
            # Create hostname for this service (avoiding Output concatenation)
            # Pattern: [service]-[env]-tcluster (e.g., "alloy-metrics-dev-tcluster")
            if isinstance(self.cluster_name, str):
                hostname = f"{svc_config.tailnet_name}-{self.environment}-tcluster"
            else:
                # Handle Output[str] case by using apply  
                hostname = pulumi.Output.concat(
                    svc_config.tailnet_name, "-", self.environment, "-tcluster"
                )
            
            # Create Tailscale-exposed service with manual selector
            # We'll hardcode selectors for known services to avoid circular dependencies
            selector = self._get_service_selector(svc_config)
            
            ts_service = k8s.core.v1.Service(
                f"ts-{svc_config.tailnet_name}",
                metadata={
                    "name": f"ts-{svc_config.tailnet_name}",
                    "namespace": svc_config.namespace,
                    "annotations": {
                        # Tailscale annotations
                        "tailscale.com/hostname": hostname,
                        "tailscale.com/tags": "tag:k8s",  # Use the k8s tag owned by k8s-operator
                        
                        # Documentation annotations
                        "tcluster.jamandtea.net/description": svc_config.description,
                        "tcluster.jamandtea.net/original-service": actual_service_name,
                        "tcluster.jamandtea.net/exposed-by": "tcluster-cluster-tailnet-services"
                    },
                    "labels": {
                        "app.kubernetes.io/name": "tailscale-exposed-service",
                        "app.kubernetes.io/component": "platform",
                        "tailscale.com/expose": "true"  # For easy discovery
                    }
                },
                spec={
                    "type": "LoadBalancer",
                    "loadBalancerClass": "tailscale",  # Use Tailscale as LB provider
                    "selector": selector,
                    "ports": [{
                        "name": "http",
                        "port": svc_config.port,
                        "targetPort": svc_config.port,
                        "protocol": "TCP"
                    }]
                },
                opts=pulumi.ResourceOptions(parent=self, provider=self.k8s_provider)
            )
            
            # Track the exposed service
            self._exposed_services[svc_config.tailnet_name] = {
                "namespace": svc_config.namespace,
                "original_service": actual_service_name,
                "tailnet_hostname": hostname,
                "port": svc_config.port,
                "description": svc_config.description
            }
    
    def _get_service_selector(self, svc_config: ServiceConfig) -> Dict[str, str]:
        """Get selector for known services to avoid querying existing services"""
        service_selectors = {
            # Alloy services use consistent labeling
            "alloy-metrics": {
                "app.kubernetes.io/instance": "example-monitoring-alloy-metrics",
                "app.kubernetes.io/name": "alloy-metrics"
            },
            "alloy-logs": {
                "app.kubernetes.io/instance": "example-monitoring-alloy-logs",
                "app.kubernetes.io/name": "alloy-logs"
            },
            "alloy-receiver": {
                "app.kubernetes.io/instance": "example-monitoring-alloy-receiver",
                "app.kubernetes.io/name": "alloy-receiver"
            },
            "alloy-singleton": {
                "app.kubernetes.io/instance": "example-monitoring-alloy-singleton",
                "app.kubernetes.io/name": "alloy-singleton"
            },
            "kube-state-metrics": {
                "app.kubernetes.io/instance": "grafana-k8s-monitoring-f138bca5",
                "app.kubernetes.io/name": "kube-state-metrics"
            },
            "envoy-admin": {
                "app.kubernetes.io/component": "proxy",
                "app.kubernetes.io/name": "envoy",
                "gateway.envoyproxy.io/owning-gateway-name": "tcluster-gateway",
                "gateway.envoyproxy.io/owning-gateway-namespace": "envoy-gateway-system"
            },
            # Note: Removed selectors for metrics endpoints that were removed above
        }
        
        return service_selectors.get(svc_config.tailnet_name, {"app": svc_config.tailnet_name})
    
    def _resolve_service_name(self, svc_config: ServiceConfig) -> Optional[str]:
        """
        Resolve service name, handling wildcards for dynamically named services.
        Returns the actual service name if found, None otherwise.
        """
        if "*" not in svc_config.name:
            # No wildcard, return as-is
            return svc_config.name
        
        # For wildcard names, we need to find the actual service
        # Since we can't query K8s at component definition time, we'll handle this differently
        # We'll pass the pattern and let the caller deal with it
        # For now, return None to skip these in the initial implementation
        pulumi.log.info(f"Service with wildcard pattern {svc_config.name} will be handled in v2")
        return None
    
    def _build_service_urls(self):
        """Build a dictionary of service URLs for easy reference (MagicDNS format)"""
        urls = {}
        for name, info in self._exposed_services.items():
            # Use MagicDNS format: http://hostname:port/ (no .tailnet.ts.net suffix needed)
            hostname = info['tailnet_hostname']
            if isinstance(hostname, str):
                urls[name] = f"http://{hostname}:{info['port']}/"
            else:
                # For Output values, use Output.concat
                urls[name] = pulumi.Output.concat(
                    "http://", hostname, ":", str(info['port']), "/"
                )
        return urls