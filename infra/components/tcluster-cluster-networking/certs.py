# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
Certificate Management for TCLUSTER Networking

This module manages SSL certificate automation via cert-manager.
It deploys cert-manager and creates ClusterIssuers for automatic certificate provisioning.
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs

from dns import DNSManager

class CertificateManagerArgs:
    """Arguments for Certificate Manager configuration."""
    
    def __init__(self,
                 k8s_provider: k8s.Provider,
                 dns_manager: Optional[DNSManager],
                 ssl_email: str = "admin@example.com",
                 config: Optional[Dict[str, Any]] = None):
        self.k8s_provider = k8s_provider
        self.dns_manager = dns_manager
        self.ssl_email = ssl_email
        self.config = config or {}

class CertificateManager(ComponentResource):
    """
    Certificate Manager Component
    
    Manages SSL certificate automation using cert-manager with Let's Encrypt.
    Supports DNS01 challenges via Route 53 for wildcard certificates.
    """
    
    def __init__(self, 
                 name: str, 
                 args: Dict[str, Any],
                 opts: Optional[ResourceOptions] = None):
        
        super().__init__("tcluster-networking:certs:CertificateManager", name, None, opts)
        
        # Parse arguments
        self.k8s_provider = args["k8s_provider"]
        self.dns_manager = args.get("dns_manager")
        self.cluster = args.get("cluster")
        self.ssl_email = args.get("ssl_email", "admin@example.com")
        self.config = args.get("config", {})
        
        # Configuration with defaults
        self.namespace = self.config.get("namespace", "cert-manager")
        self.issuer_name = self.config.get("issuer_name", "letsencrypt-prod")
        self.staging = self.config.get("staging", False)
        
        # Create IAM role for cert-manager if DNS manager is available
        self._create_iam_role()
        
        # Deploy cert-manager
        self._deploy_cert_manager()
        self._create_cluster_issuer()
        
        # Register outputs
        self.register_outputs({
            "cluster_issuer_name": self.cluster_issuer_name,
            "namespace": Output.from_input(self.namespace),
        })
    
    def _create_iam_role(self) -> None:
        """
        Create IAM role for cert-manager to access Route 53 for DNS01 challenges.
        """
        self.cert_manager_role = None
        
        if self.dns_manager and self.cluster:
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
                self.cert_manager_role = self.dns_manager.create_cert_manager_role(
                    cluster_oidc_arn, 
                    self.namespace
                )
    
    def _deploy_cert_manager(self) -> None:
        """
        Deploy cert-manager via Helm chart.
        
        Installs cert-manager with CRDs and creates the necessary namespace.
        """
        
        # Create namespace for cert-manager
        self.cert_manager_namespace = k8s.core.v1.Namespace(
            f"{self._name}-namespace",
            metadata={
                "name": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "cert-manager",
                    "app.kubernetes.io/component": "controller"
                }
            },
            opts=ResourceOptions(parent=self, provider=self.k8s_provider)
        )
        
        # Deploy cert-manager via Helm
        self.cert_manager_release = Release(
            "cert-manager",
            chart="cert-manager",
            version="v1.19.4",  # Pinned 2026-03-06, includes CVE patches
            namespace=self.namespace,
            repository_opts=RepositoryOptsArgs(
                repo="https://charts.jetstack.io"
            ),
            # Cleanup configuration
            cleanup_on_fail=True,
            atomic=True,  # Rollback on failure
            wait_for_jobs=True,  # Wait for jobs to complete
            timeout=300,  # 5 minute timeout
            values={
                # Install CRDs automatically
                "installCRDs": True,
                
                # Configure service account
                "serviceAccount": {
                    "create": True,
                    "name": "cert-manager",
                    "annotations": {
                        "eks.amazonaws.com/role-arn": self.cert_manager_role.arn if self.cert_manager_role else ""
                    }
                },
                
                # Enable additional logging for debugging
                "extraArgs": [
                    "--v=2",
                    "--cluster-resource-namespace=$(POD_NAMESPACE)",
                ],
                
                # Resource requests/limits
                "resources": {
                    "requests": {
                        "cpu": "10m",
                        "memory": "32Mi"
                    },
                    "limits": {
                        "cpu": "100m", 
                        "memory": "128Mi"
                    }
                },
                
                # Webhook configuration
                "webhook": {
                    "resources": {
                        "requests": {
                            "cpu": "10m",
                            "memory": "32Mi"
                        },
                        "limits": {
                            "cpu": "100m",
                            "memory": "128Mi"
                        }
                    },
                    # Prefer ARM64 nodes for cost optimization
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
                
                # CA Injector configuration
                "cainjector": {
                    "resources": {
                        "requests": {
                            "cpu": "10m",
                            "memory": "32Mi"
                        },
                        "limits": {
                            "cpu": "100m",
                            "memory": "128Mi"
                        }
                    },
                    # Prefer ARM64 nodes for cost optimization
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

                # Prefer ARM64 nodes for cost optimization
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
                },

                # Pod security context
                "securityContext": {
                    "fsGroup": 1001
                },
                
                # Global settings
                "global": {
                    "leaderElection": {
                        "namespace": self.namespace
                    }
                }
            },
            opts=ResourceOptions(
                parent=self, 
                provider=self.k8s_provider,
                depends_on=[self.cert_manager_namespace] + ([self.cert_manager_role] if self.cert_manager_role else [])
            )
        )
    
    def _create_cluster_issuer(self) -> None:
        """
        Create ClusterIssuer for Let's Encrypt certificate issuance.
        
        Configures DNS01 challenges via Route 53 for wildcard certificate support.
        """
        
        if not self.dns_manager:
            # If no DNS manager, create a basic HTTP01 issuer
            self._create_http01_issuer()
            return
            
        # Determine Let's Encrypt server
        acme_server = "https://acme-v02.api.letsencrypt.org/directory"  # Production
        if self.staging:
            acme_server = "https://acme-staging-v02.api.letsencrypt.org/directory"
        
        # Create ClusterIssuer with DNS01 challenge
        self.cluster_issuer = k8s.apiextensions.CustomResource(
            f"{self._name}-cluster-issuer",
            api_version="cert-manager.io/v1",
            kind="ClusterIssuer",
            metadata={
                "name": self.issuer_name,
                "labels": {
                    "app.kubernetes.io/name": "cert-manager",
                    "app.kubernetes.io/component": "cluster-issuer"
                }
            },
            spec={
                "acme": {
                    "server": acme_server,
                    "email": self.ssl_email,
                    "privateKeySecretRef": {
                        "name": f"{self.issuer_name}-private-key"
                    },
                    "solvers": [
                        {
                            "dns01": {
                                "route53": {
                                    "region": "us-east-1",  # Default AWS region
                                    # IAM role will be configured via service account annotation
                                }
                            },
                            "selector": {
                                "dnsZones": [
                                    # Will be populated by DNS manager
                                    self.dns_manager.cluster_domain if hasattr(self.dns_manager, 'cluster_domain') else "example.com"
                                ]
                            }
                        }
                    ]
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cert_manager_release]
            )
        )
    
    def _create_http01_issuer(self) -> None:
        """
        Create a basic HTTP01 ClusterIssuer as fallback when DNS manager is not available.
        """
        
        acme_server = "https://acme-v02.api.letsencrypt.org/directory"
        if self.staging:
            acme_server = "https://acme-staging-v02.api.letsencrypt.org/directory"
        
        self.cluster_issuer = k8s.apiextensions.CustomResource(
            f"{self._name}-cluster-issuer",
            api_version="cert-manager.io/v1", 
            kind="ClusterIssuer",
            metadata={
                "name": self.issuer_name,
                "labels": {
                    "app.kubernetes.io/name": "cert-manager",
                    "app.kubernetes.io/component": "cluster-issuer"
                }
            },
            spec={
                "acme": {
                    "server": acme_server,
                    "email": self.ssl_email,
                    "privateKeySecretRef": {
                        "name": f"{self.issuer_name}-private-key"
                    },
                    "solvers": [
                        {
                            "http01": {
                                "ingress": {
                                    "class": "nginx"  # Default ingress class for HTTP01
                                }
                            }
                        }
                    ]
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cert_manager_release]
            )
        )
    
    def configure_service_account_iam(self, role_arn: Output[str]) -> None:
        """
        Configure cert-manager service account with IAM role annotation.
        
        Args:
            role_arn: IAM role ARN for Route 53 permissions
        """
        
        # Update service account with IAM role annotation
        self.service_account_patch = k8s.core.v1.ServiceAccount(
            f"{self._name}-service-account",
            metadata={
                "name": "cert-manager",
                "namespace": self.namespace,
                "annotations": {
                    "eks.amazonaws.com/role-arn": role_arn
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cert_manager_release]
            )
        )
    
    def create_wildcard_certificate(self, domain: str, environment: str) -> k8s.apiextensions.CustomResource:
        """
        Create a wildcard certificate for an environment domain.
        
        Args:
            domain: Base domain (e.g., "example.com")
            environment: Environment name (e.g., "dev")
            
        Returns:
            Certificate custom resource
        """
        
        env_domain = f"{environment}.{domain}"
        cert_name = f"{environment}-wildcard-cert"
        
        return k8s.apiextensions.CustomResource(
            f"{self._name}-{cert_name}",
            api_version="cert-manager.io/v1",
            kind="Certificate",
            metadata={
                "name": cert_name,
                "namespace": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "cert-manager",
                    "app.kubernetes.io/component": "certificate",
                    "environment": environment
                }
            },
            spec={
                "secretName": f"{cert_name}-tls",
                "issuerRef": {
                    "name": self.issuer_name,
                    "kind": "ClusterIssuer"
                },
                "commonName": f"*.{env_domain}",
                "dnsNames": [
                    f"*.{env_domain}",
                    env_domain  # Include apex domain
                ]
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cluster_issuer]
            )
        )
    
    @property
    def cluster_issuer_name(self) -> Output[str]:
        """Name of the ClusterIssuer for certificate requests."""
        return Output.from_input(self.issuer_name)