# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Envoy Gateway Management for TCLUSTER Networking

This module manages Envoy Gateway deployment and configuration for the default HTTPS path.
It provides advanced routing, traffic management, and observability features.
"""

from typing import Dict, Any, Optional, List
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs

from certs import CertificateManager

class EnvoyGatewayManagerArgs:
    """Arguments for Envoy Gateway Manager configuration."""
    
    def __init__(self,
                 k8s_provider: k8s.Provider,
                 cluster: ComponentResource,
                 cert_manager: Optional[CertificateManager],
                 environment: str = "dev",
                 domain: str = "example.com",
                 config: Optional[Dict[str, Any]] = None):
        self.k8s_provider = k8s_provider
        self.cluster = cluster
        self.cert_manager = cert_manager
        self.environment = environment
        self.domain = domain
        self.config = config or {}

class EnvoyGatewayManager(ComponentResource):
    """
    Envoy Gateway Manager Component
    
    Manages Envoy Gateway for the default HTTPS routing path.
    Provides advanced features like traffic splitting, rate limiting, and observability.
    """
    
    def __init__(self, 
                 name: str, 
                 args: Dict[str, Any],
                 opts: Optional[ResourceOptions] = None):
        
        super().__init__("tcluster-networking:gateway:EnvoyGatewayManager", name, None, opts)
        
        # Parse arguments
        self.k8s_provider = args["k8s_provider"]
        self.cluster = args["cluster"]
        self.cert_manager = args.get("cert_manager")
        self.environment = args.get("environment", "dev")
        
        # Support new cluster_domain parameter (preferred) or fallback to legacy domain + environment
        self.cluster_domain = args.get("cluster_domain")
        if not self.cluster_domain:
            # Backward compatibility: construct from domain + environment
            self.domain = args.get("domain", "example.com")
            self.cluster_domain = f"{self.environment}.{self.domain}"
        
        # Convert cluster_domain to Output[str] if it's not already
        from pulumi import Output
        if isinstance(self.cluster_domain, Output):
            self.env_domain = self.cluster_domain
        else:
            self.env_domain = Output.from_input(self.cluster_domain)
        
        self.config = args.get("config", {})
        
        # Configuration with defaults
        self.namespace = self.config.get("namespace", "envoy-gateway-system")
        self.gateway_name = self.config.get("gateway_name", "tcluster-gateway")
        self.gateway_class_name = self.config.get("gateway_class_name", "envoy-gateway")
        self.replicas = self.config.get("replicas", 2)
        
        # Deploy Envoy Gateway
        self._deploy_envoy_gateway()
        self._create_gateway_resources()
        
        # Register outputs
        self.register_outputs({
            "gateway_name": Output.from_input(self.gateway_name),
            "gateway_class_name": Output.from_input(self.gateway_class_name),
            "namespace": Output.from_input(self.namespace),
            "gateway_endpoint": self.gateway_endpoint,
        })
    
    def _deploy_envoy_gateway(self) -> None:
        """
        Deploy Envoy Gateway via Helm chart.
        
        TODO: Consider switching to YAML installation method for simpler configuration:
        https://gateway.envoyproxy.io/docs/install/install-yaml/
        This would eliminate Helm chart complexity and provide more predictable deployments.
        
        TODO: Design advanced routing pattern for multi-tenant architecture:
        [namespace].gateway.dev.example.com/[service-name]/...
        - Examples: game-1.gateway.dev.example.com/api/, customer-2.gateway.dev.example.com/assets/
        - Benefits: JWT auth works across services within namespace, clean isolation between tenants
        - Implementation: HTTPRoutes with hostname patterns + path-based routing
        
        TODO: Research and decide ALB vs NLB usage:
        - Current: Both Gateway and Direct services use NLB (network load balancers)
        - ALB: HTTP/HTTPS termination, advanced routing, AWS ACM integration, WAF support
        - NLB: TLS passthrough, lower latency, IP preservation, cert-manager compatibility
        - Decision needed: When to use each pattern, SSL strategy consistency
        
        TODO: Refactor post-cluster test cases:
        - Update HTTPRoute path patterns (currently captures all "/" traffic)
        - Separate test cases for different routing patterns
        - Add HTTPS test validation
        - Test multi-service routing scenarios
        
        TODO: Audit all manual changes and reflect in Pulumi:
        - LoadBalancer service annotations (internet-facing)
        - Certificate configurations and references
        - Service listening ports and SSL settings
        - Any kubectl patches or manual fixes
        
        TODO: Test infrastructure reproducibility:
        - Attempt full pulumi destroy + pulumi up cycle
        - Verify all resources recreate correctly
        - Test certificate regeneration and DNS propagation
        - Validate end-to-end connectivity after recreation
        """
        
        # Create namespace for Envoy Gateway
        self.envoy_gateway_namespace = k8s.core.v1.Namespace(
            f"{self._name}-namespace",
            metadata={
                "name": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "system"
                }
            },
            opts=ResourceOptions(parent=self, provider=self.k8s_provider)
        )
        
        # Deploy Envoy Gateway via Helm
        self.envoy_gateway_release = Release(
            "envoy-gateway",
            chart="oci://docker.io/envoyproxy/gateway-helm",
            version="v1.7.0",  # Pinned 2026-03-06
            namespace=self.namespace,
            values={
                # Global configuration
                "global": {
                    "images": {
                        "envoyGateway": {
                            "repository": "docker.io/envoyproxy/gateway",
                            "tag": "v1.5.0"
                        }
                    }
                },
                
                # Controller configuration
                "envoyGateway": {
                    "image": {
                        "repository": "docker.io/envoyproxy/gateway",
                        "tag": "v1.5.0"
                    },
                    "resources": {
                        "requests": {
                            "cpu": "100m",
                            "memory": "256Mi"
                        },
                        "limits": {
                            "cpu": "500m",
                            "memory": "512Mi"
                        }
                    },
                    "replicaCount": 1,  # Controller only needs 1 replica
                    
                },
                
                # EnvoyGateway configuration (directly under values)
                "config": {
                    "envoyGateway": {
                        "gateway": {
                            "controllerName": "gateway.envoyproxy.io/gatewayclass-controller"
                        },
                        "provider": {
                            "type": "Kubernetes"
                        },
                        "logging": {
                            "level": {
                                "default": "info"
                            }
                        },
                        # Enable external admin console access
                        "admin": {
                            "address": {
                                # Enable external access for development (use 127.0.0.1 for production)
                                "host": "0.0.0.0" if self.environment == "dev" else "127.0.0.1",
                                "port": 19000
                            },
                            # Enable performance profiling for development
                            "enablePprof": True if self.environment == "dev" else False
                        },
                        # Enable Backend API for routing to external FQDN endpoints
                        # Required for external API gateway pattern (e.g., Bedrock)
                        "extensionApis": {
                            "enableBackend": True
                        }
                    }
                },
                
                # Service account configuration
                "serviceAccount": {
                    "create": True,
                    "name": "envoy-gateway"
                },
                
                # RBAC configuration
                "rbac": {
                    "create": True
                },
                
                # Pod security context
                "podSecurityContext": {
                    "runAsNonRoot": True,
                    "runAsUser": 65532,
                    "runAsGroup": 65532,
                    "fsGroup": 65532
                },
                
                # Security context
                "securityContext": {
                    "allowPrivilegeEscalation": False,
                    "readOnlyRootFilesystem": True,
                    "runAsNonRoot": True,
                    "runAsUser": 65532,
                    "capabilities": {
                        "drop": ["ALL"]
                    }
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
                depends_on=[self.envoy_gateway_namespace]
            )
        )
    
    def _create_gateway_resources(self) -> None:
        """
        Create Gateway API resources for the environment.
        """
        
        # Wait for Envoy Gateway controller to be ready
        # Create GatewayClass
        self.gateway_class = k8s.apiextensions.CustomResource(
            f"{self._name}-gateway-class",
            api_version="gateway.networking.k8s.io/v1",
            kind="GatewayClass",
            metadata={
                "name": self.gateway_class_name,
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "gateway-class"
                }
            },
            spec={
                "controllerName": "gateway.envoyproxy.io/gatewayclass-controller",
                "parametersRef": None  # Use default parameters
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.envoy_gateway_release]
            )
        )
        
        # Create EnvoyProxy configuration for LoadBalancer service
        self._create_envoy_proxy_config()
        
        # Create ReferenceGrant for cross-namespace certificate access
        self._create_reference_grant()
        
        # Create wildcard certificate for the environment
        self._create_wildcard_certificate()
        
        # Create main Gateway for the environment
        self._create_main_gateway()
    
    def _create_envoy_proxy_config(self) -> None:
        """
        Create EnvoyProxy custom resource to configure LoadBalancer service annotations.
        
        This is the correct way to configure service annotations according to Envoy Gateway docs:
        https://gateway.envoyproxy.io/v1.5/tasks/operations/customize-envoyproxy/
        """
        
        self.envoy_proxy_config = k8s.apiextensions.CustomResource(
            f"{self._name}-envoy-proxy-config",
            api_version="gateway.envoyproxy.io/v1alpha1",
            kind="EnvoyProxy",
            metadata={
                "name": f"{self.gateway_name}-proxy-config",
                "namespace": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "envoy-proxy-config"
                }
            },
            spec={
                "provider": {
                    "type": "Kubernetes",
                    "kubernetes": {
                        "envoyService": {
                            "type": "LoadBalancer",
                            "annotations": {
                                "service.beta.kubernetes.io/aws-load-balancer-scheme": "internet-facing",
                                "service.beta.kubernetes.io/aws-load-balancer-type": "external"
                            }
                        }
                    }
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.gateway_class]
            )
        )
    
    def _create_main_gateway(self) -> None:
        """
        Create the main Gateway resource for the environment.
        """
        
        # Certificate reference (if cert-manager is available)
        certificate_refs = []
        if self.cert_manager:
            certificate_refs = [
                {
                    "name": f"{self.environment}-wildcard-cert-tls",
                    "namespace": self.cert_manager.namespace if hasattr(self.cert_manager, 'namespace') else "cert-manager"
                }
            ]
        
        # Create the main Gateway
        self.main_gateway = k8s.apiextensions.CustomResource(
            f"{self._name}-main-gateway",
            api_version="gateway.networking.k8s.io/v1",
            kind="Gateway",
            metadata={
                "name": self.gateway_name,
                "namespace": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "gateway",
                    "environment": self.environment
                },
                "annotations": {
                    "external-dns.alpha.kubernetes.io/hostname": self.env_domain.apply(lambda d: f"gateway.{d}"),
                }
            },
            spec={
                "gatewayClassName": self.gateway_class_name,
                "infrastructure": {
                    "parametersRef": {
                        "group": "gateway.envoyproxy.io",
                        "kind": "EnvoyProxy",
                        "name": f"{self.gateway_name}-proxy-config"
                    }
                },
                "listeners": [
                    {
                        "name": "http",
                        "protocol": "HTTP",
                        "port": 80,
                        "allowedRoutes": {
                            "namespaces": {
                                "from": "All"  # Allow routes from any namespace
                            }
                        }
                    },
                    {
                        "name": "https",
                        "protocol": "HTTPS", 
                        "port": 443,
                        "tls": {
                            "mode": "Terminate",
                            "certificateRefs": certificate_refs if certificate_refs else []
                        },
                        "allowedRoutes": {
                            "namespaces": {
                                "from": "All"
                            }
                        }
                    }
                ]
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.gateway_class, self.envoy_proxy_config]
            )
        )
    
    def _create_reference_grant(self) -> None:
        """
        Create ReferenceGrant to allow Gateway to access certificates in cert-manager namespace.
        
        This is required by Gateway API for cross-namespace secret references.
        """
        
        if not self.cert_manager:
            return
        
        self.reference_grant = k8s.apiextensions.CustomResource(
            f"{self._name}-reference-grant",
            api_version="gateway.networking.k8s.io/v1beta1",
            kind="ReferenceGrant",
            metadata={
                "name": "cert-manager-to-envoy-gateway",
                "namespace": self.cert_manager.namespace if hasattr(self.cert_manager, 'namespace') else "cert-manager",
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "reference-grant",
                    "environment": self.environment
                }
            },
            spec={
                "from": [{
                    "group": "gateway.networking.k8s.io",
                    "kind": "Gateway",
                    "namespace": self.namespace
                }],
                "to": [{
                    "group": "",
                    "kind": "Secret",
                    "name": f"{self.environment}-wildcard-cert-tls"
                }]
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cert_manager] if self.cert_manager else []
            )
        )
    
    def _create_wildcard_certificate(self) -> None:
        """
        Create wildcard certificate for the environment domain.
        
        Creates a Certificate resource for *.{environment}.{domain} that the Gateway
        configuration expects to find as {environment}-wildcard-cert-tls.
        """
        
        if not self.cert_manager:
            return
        
        cert_name = f"{self.environment}-wildcard-cert"
        secret_name = f"{self.environment}-wildcard-cert-tls"
        
        # Create spec with proper Output handling
        cert_spec = self.env_domain.apply(lambda d: {
            "secretName": secret_name,
            "issuerRef": {
                "name": self.cert_manager.cluster_issuer_name if hasattr(self.cert_manager, 'cluster_issuer_name') else f"letsencrypt-{self.environment}",
                "kind": "ClusterIssuer"
            },
            "dnsNames": [f"*.{d}", d],  # Include both wildcard and apex domain
            "secretTemplate": {
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "wildcard-certificate",
                    "environment": self.environment
                }
            }
        })
        
        self.wildcard_certificate = k8s.apiextensions.CustomResource(
            f"{self._name}-wildcard-cert",
            api_version="cert-manager.io/v1",
            kind="Certificate",
            metadata={
                "name": cert_name,
                "namespace": self.cert_manager.namespace if hasattr(self.cert_manager, 'namespace') else "cert-manager",
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "wildcard-certificate",
                    "environment": self.environment
                }
            },
            spec=cert_spec,
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cert_manager] if self.cert_manager else []
            )
        )
    
    
    def create_http_route(self, 
                         name: str, 
                         hostname: str, 
                         service_name: str, 
                         service_port: int = 80,
                         namespace: str = "default",
                         path: str = "/") -> k8s.apiextensions.CustomResource:
        """
        Create an HTTPRoute for a service.
        
        Args:
            name: Name of the HTTPRoute
            hostname: Hostname for the route (e.g., "api.dev.example.com")
            service_name: Name of the target service
            service_port: Port of the target service
            namespace: Namespace of the service
            path: Path prefix for routing
            
        Returns:
            HTTPRoute custom resource
        """
        
        return k8s.apiextensions.CustomResource(
            f"{self._name}-route-{name}",
            api_version="gateway.networking.k8s.io/v1",
            kind="HTTPRoute",
            metadata={
                "name": name,
                "namespace": namespace,
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "http-route"
                },
                "annotations": {
                    "external-dns.alpha.kubernetes.io/hostname": hostname,
                }
            },
            spec={
                "parentRefs": [
                    {
                        "name": self.gateway_name,
                        "namespace": self.namespace
                    }
                ],
                "hostnames": [hostname],
                "rules": [
                    {
                        "matches": [
                            {
                                "path": {
                                    "type": "PathPrefix",
                                    "value": path
                                }
                            }
                        ],
                        "backendRefs": [
                            {
                                "name": service_name,
                                "port": service_port
                            }
                        ]
                    }
                ]
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.main_gateway]
            )
        )
    
    def create_canary_http_route(self,
                                name: str,
                                hostname: str,
                                stable_service: str,
                                canary_service: str,
                                canary_weight: int = 10,
                                service_port: int = 80,
                                namespace: str = "default") -> k8s.apiextensions.CustomResource:
        """
        Create an HTTPRoute with traffic splitting for canary deployments.
        
        Args:
            name: Name of the HTTPRoute
            hostname: Hostname for the route
            stable_service: Name of the stable service
            canary_service: Name of the canary service
            canary_weight: Percentage of traffic to canary (0-100)
            service_port: Port of the target services
            namespace: Namespace of the services
            
        Returns:
            HTTPRoute with traffic splitting
        """
        
        stable_weight = 100 - canary_weight
        
        return k8s.apiextensions.CustomResource(
            f"{self._name}-canary-route-{name}",
            api_version="gateway.networking.k8s.io/v1",
            kind="HTTPRoute",
            metadata={
                "name": f"{name}-canary",
                "namespace": namespace,
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "canary-route"
                },
                "annotations": {
                    "external-dns.alpha.kubernetes.io/hostname": hostname,
                }
            },
            spec={
                "parentRefs": [
                    {
                        "name": self.gateway_name,
                        "namespace": self.namespace
                    }
                ],
                "hostnames": [hostname],
                "rules": [
                    {
                        "matches": [
                            {
                                "path": {
                                    "type": "PathPrefix",
                                    "value": "/"
                                }
                            }
                        ],
                        "backendRefs": [
                            {
                                "name": stable_service,
                                "port": service_port,
                                "weight": stable_weight
                            },
                            {
                                "name": canary_service,
                                "port": service_port,
                                "weight": canary_weight
                            }
                        ]
                    }
                ]
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.main_gateway]
            )
        )
    
    def create_rate_limit_policy(self, 
                                target_ref: Dict[str, str],
                                rate_limit_rules: List[Dict[str, Any]]) -> k8s.apiextensions.CustomResource:
        """
        Create a RateLimitPolicy for traffic management.
        
        Args:
            target_ref: Reference to the target resource (Gateway or HTTPRoute)
            rate_limit_rules: List of rate limit rules
            
        Returns:
            RateLimitPolicy custom resource
        """
        
        return k8s.apiextensions.CustomResource(
            f"{self._name}-rate-limit-policy",
            api_version="gateway.envoyproxy.io/v1alpha1",
            kind="RateLimitPolicy",
            metadata={
                "name": "rate-limit-policy",
                "namespace": target_ref.get("namespace", self.namespace),
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway",
                    "app.kubernetes.io/component": "rate-limit-policy"
                }
            },
            spec={
                "targetRef": target_ref,
                "rateLimits": rate_limit_rules
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.main_gateway]
            )
        )
    
    def get_example_http_route_yaml(self, service_name: str, hostname: str) -> str:
        """
        Generate example HTTPRoute YAML for documentation.
        
        Args:
            service_name: Name of the target service
            hostname: Hostname for the route
            
        Returns:
            YAML string for the HTTPRoute
        """
        
        return f"""apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: {service_name}-route
  annotations:
    external-dns.alpha.kubernetes.io/hostname: "{hostname}"
spec:
  parentRefs:
    - name: {self.gateway_name}
      namespace: {self.namespace}
  hostnames:
    - {hostname}
  rules:
    - matches:
        - path:
            type: PathPrefix
            value: "/"
      backendRefs:
        - name: {service_name}
          port: 80"""
    
    @property
    def gateway_endpoint(self) -> Output[str]:
        """Gateway endpoint URL (will be populated after deployment)."""
        return self.env_domain.apply(lambda d: f"gateway.{d}")
    
    def get_supported_features(self) -> Dict[str, str]:
        """
        Get supported Envoy Gateway features.
        
        Returns:
            Dictionary of feature names and descriptions
        """
        
        return {
            "HTTPRoute": "Basic HTTP routing with path and header matching",
            "Traffic Splitting": "Weighted traffic distribution for canary deployments", 
            "Rate Limiting": "Request rate limiting and throttling",
            "Request/Response Modification": "Header and body modification",
            "Fault Injection": "Chaos engineering with artificial delays and errors",
            "Circuit Breaking": "Automatic failure detection and recovery",
            "Retry Policies": "Automatic retry configuration",
            "Timeout Policies": "Request and connection timeout management",
            "CORS Policies": "Cross-Origin Resource Sharing configuration",
            "Authentication": "JWT validation and OIDC integration",
            "Authorization": "Role-based access control",
            "Observability": "Metrics, tracing, and access logging",
            "TLS Termination": "SSL certificate management and termination",
            "TCP/UDP Proxying": "Layer 4 protocol support",
        }