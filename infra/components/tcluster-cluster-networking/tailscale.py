# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Tailscale Management for TCLUSTER Networking

This module provides simplified Tailscale integration focused on two specific use cases:
1. Private application access via Tailscale Magic DNS
2. SSH access to dev containers via Tailscale network

This implementation is simplified compared to our previous cluster,
focusing only on the Tailscale operator deployment without complex subnet routing.
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs

class TailscaleManagerArgs:
    """Arguments for Tailscale Manager configuration."""
    
    def __init__(self,
                 k8s_provider: k8s.Provider,
                 cluster: ComponentResource,
                 oauth_client_id: str,
                 oauth_client_secret: Output[str],
                 config: Optional[Dict[str, Any]] = None):
        self.k8s_provider = k8s_provider
        self.cluster = cluster
        self.oauth_client_id = oauth_client_id
        self.oauth_client_secret = oauth_client_secret
        self.config = config or {}

class TailscaleManager(ComponentResource):
    """
    Tailscale Manager Component
    
    Simplified Tailscale integration that deploys only the Tailscale operator.
    Enables two key use cases:
    1. Services with loadBalancerClass: "tailscale" for private access
    2. Dev containers with Tailscale sidecar for SSH access
    
    This approach avoids the complexity of subnet routers and node-level installation
    that caused issues in our previous implementation.
    """
    
    def __init__(self, 
                 name: str, 
                 args: Dict[str, Any],
                 opts: Optional[ResourceOptions] = None):
        
        super().__init__("tcluster-networking:tailscale:TailscaleManager", name, None, opts)
        
        # Parse arguments
        self.k8s_provider = args["k8s_provider"]
        self.cluster = args["cluster"]
        self.oauth_client_id = args["oauth_client_id"]
        self.oauth_client_secret = args["oauth_client_secret"]
        self.config = args.get("config", {})
        
        # Configuration with defaults
        self.namespace = self.config.get("namespace", "tailscale")
        self.chart_version = self.config.get("chart_version", "1.94.2")
        # Match the snapshot chart and both images; no floating proxy tag.
        self.image_tag = self.config.get("image_tag", f"v{self.chart_version}")
        self.operator_tags = self.config.get("operator_tags", ["tag:k8s-operator"])
        self.proxy_tags = self.config.get("proxy_tags", "tag:k8s")
        
        # Deploy Tailscale operator
        self._deploy_tailscale_operator()
        
        # Register outputs
        self.register_outputs({
            "namespace": Output.from_input(self.namespace),
            "operator_release_name": self.operator_release.name,
        })
    
    def _deploy_tailscale_operator(self) -> None:
        """
        Deploy Tailscale operator via Helm chart.
        
        This is the core of the simplified approach - just deploy the operator
        and let it handle LoadBalancer services with the tailscale class.
        """
        
        # Create namespace for Tailscale operator
        self.tailscale_namespace = k8s.core.v1.Namespace(
            f"{self._name}-namespace",
            metadata={
                "name": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "tailscale",
                    "app.kubernetes.io/component": "operator"
                }
            },
            opts=ResourceOptions(parent=self, provider=self.k8s_provider)
        )
        
        # Deploy Tailscale operator via Helm
        self.operator_release = Release(
            "tailscale-operator",
            chart="tailscale-operator", 
            version=self.chart_version,
            namespace=self.namespace,
            repository_opts=RepositoryOptsArgs(
                repo="https://pkgs.tailscale.com/helmcharts"
            ),
            values={
                "oauth": {
                    "clientId": self.oauth_client_id,
                    "clientSecret": self.oauth_client_secret,
                },
                "operatorConfig": {
                    "defaultTags": self.operator_tags,
                    "image": {"repository": "tailscale/k8s-operator", "tag": self.image_tag},
                    "hostname": self.config.get("operator_hostname", "tailscale-operator"),
                    "resources": {
                        "requests": {"cpu": "100m", "memory": "100Mi"},
                        "limits": {"cpu": "500m", "memory": "500Mi"},
                    },
                    # This is an operatorConfig setting in the pinned chart.
                    "affinity": {"nodeAffinity": {
                        "preferredDuringSchedulingIgnoredDuringExecution": [{
                            "weight": 100,
                            "preference": {"matchExpressions": [{
                                "key": "kubernetes.io/arch", "operator": "In", "values": ["arm64"],
                            }]},
                        }],
                    }},
                },
                "proxyConfig": {
                    "image": {"repository": "tailscale/tailscale", "tag": self.image_tag},
                    "defaultTags": self.proxy_tags,
                },
                "apiServerProxyConfig": {
                    "mode": self.config.get("api_server_proxy_mode", "true"),
                },
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.tailscale_namespace]
            )
        )
    
    def create_private_service_example(self, service_name: str, hostname: str, port: int = 80) -> k8s.core.v1.Service:
        """
        Create an example private service accessible only via Tailscale.
        
        Args:
            service_name: Name of the service
            hostname: Tailscale hostname (will become hostname.tailnet)
            port: Service port
            
        Returns:
            LoadBalancer service configured for Tailscale
        """
        
        return k8s.core.v1.Service(
            f"{self._name}-example-{service_name}",
            metadata={
                "name": service_name,
                "namespace": "default",  # Can be overridden
                "annotations": {
                    "tailscale.com/hostname": hostname,
                    # Use tag:k8s which is owned by tag:k8s-operator in ACLs
                    "tailscale.com/tags": "tag:k8s",
                },
                "labels": {
                    "app.kubernetes.io/name": service_name,
                    "app.kubernetes.io/component": "private-service"
                }
            },
            spec={
                "type": "LoadBalancer",
                "loadBalancerClass": "tailscale",  # This is the key - use Tailscale operator
                "ports": [
                    {
                        "name": "http",
                        "port": port,
                        "targetPort": port,
                        "protocol": "TCP"
                    }
                ],
                "selector": {
                    "app": service_name
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.operator_release]
            )
        )
    
    def create_dev_container_with_ssh(self, 
                                     container_name: str, 
                                     hostname: str,
                                     dev_image: str = "ubuntu:22.04",
                                     namespace: str = "default") -> k8s.apps.v1.Deployment:
        """
        Create a development container with Tailscale SSH access.
        
        Args:
            container_name: Name of the dev container
            hostname: Tailscale hostname for SSH access
            dev_image: Container image to use for development
            namespace: Kubernetes namespace
            
        Returns:
            Deployment with dev container and Tailscale sidecar
        """
        
        return k8s.apps.v1.Deployment(
            f"{self._name}-dev-{container_name}",
            metadata={
                "name": f"dev-{container_name}",
                "namespace": namespace,
                "labels": {
                    "app.kubernetes.io/name": f"dev-{container_name}",
                    "app.kubernetes.io/component": "dev-container"
                }
            },
            spec={
                "replicas": 1,  # Dev containers are typically single-instance
                "selector": {
                    "matchLabels": {
                        "app": f"dev-{container_name}"
                    }
                },
                "template": {
                    "metadata": {
                        "labels": {
                            "app": f"dev-{container_name}"
                        },
                        "annotations": {
                            "tailscale.com/hostname": hostname,
                            "tailscale.com/tags": "tag:k8s,tag:dev"
                        }
                    },
                    "spec": {
                        "containers": [
                            {
                                # Main dev container
                                "name": "dev-environment", 
                                "image": dev_image,
                                "command": ["/bin/bash", "-c", "sleep infinity"],  # Keep container running
                                "resources": {
                                    "requests": {
                                        "cpu": "500m",
                                        "memory": "1Gi"
                                    },
                                    "limits": {
                                        "cpu": "2000m",
                                        "memory": "4Gi"
                                    }
                                },
                                "securityContext": {
                                    "runAsUser": 1000,
                                    "runAsGroup": 1000,
                                    "allowPrivilegeEscalation": False
                                },
                                # Mount shared volume for SSH access
                                "volumeMounts": [
                                    {
                                        "name": "shared-tmp",
                                        "mountPath": "/tmp/shared"
                                    }
                                ]
                            },
                            {
                                # Tailscale sidecar for SSH access
                                "name": "tailscale",
                                "image": f"tailscale/tailscale:{self.image_tag}",
                                "env": [
                                    {
                                        "name": "TS_KUBE_SECRET",
                                        "value": f"dev-{container_name}-tailscale"
                                    },
                                    {
                                        "name": "TS_USERSPACE",
                                        "value": "false"  # Use kernel networking for better SSH performance
                                    },
                                    {
                                        "name": "TS_AUTH_ONCE",  
                                        "value": "true"
                                    }
                                ],
                                "securityContext": {
                                    "capabilities": {
                                        "add": ["NET_ADMIN"]  # Required for Tailscale networking
                                    }
                                },
                                "resources": {
                                    "requests": {
                                        "cpu": "100m",
                                        "memory": "100Mi"
                                    },
                                    "limits": {
                                        "cpu": "500m",
                                        "memory": "500Mi"
                                    }
                                },
                                "volumeMounts": [
                                    {
                                        "name": "shared-tmp",
                                        "mountPath": "/tmp/shared"
                                    }
                                ]
                            }
                        ],
                        "volumes": [
                            {
                                "name": "shared-tmp",
                                "emptyDir": {}
                            }
                        ],
                        "serviceAccountName": "tailscale-operator"  # Use operator's service account
                    }
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.operator_release]
            )
        )
    
    def get_supported_annotations(self) -> Dict[str, str]:
        """
        Get supported Tailscale annotations for services and pods.
        
        Returns:
            Dictionary of annotation keys and descriptions
        """
        
        return {
            "tailscale.com/hostname": "Set custom hostname (becomes hostname.tailnet-name.ts.net)",
            "tailscale.com/tags": "Comma-separated list of ACL tags (e.g., 'tag:admin,tag:dev')",
            "tailscale.com/expose": "Expose service to Tailscale network ('true' or 'false')",
            "tailscale.com/funnel": "Enable Tailscale Funnel for public internet access",
            "tailscale.com/tailnet-fqdn": "Use fully-qualified domain name instead of MagicDNS",
        }
    
    def get_usage_patterns(self) -> Dict[str, str]:
        """
        Get usage patterns and examples.
        
        Returns:
            Dictionary of pattern names and descriptions
        """
        
        return {
            "Private Admin Portal": "Service with loadBalancerClass: tailscale for internal access",
            "Dev Container SSH": "Pod with Tailscale sidecar enabling SSH access",
            "Private API": "Internal API accessible only via Tailscale network",
            "Developer Tools": "CI/CD, monitoring, or debugging tools on private network",
            "Secure Databases": "Database services with Tailscale-only access",
        }
    
    @property
    def operator_ready(self) -> Output[bool]:
        """Check if Tailscale operator is ready."""
        return Output.from_input(True)  # Simplified - actual implementation would check operator status