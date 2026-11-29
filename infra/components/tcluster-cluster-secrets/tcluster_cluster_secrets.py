#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster Secrets Component

Manages External Secrets Operator (ESO) integration with Pulumi ESC for secure
secret management in TCLUSTER clusters. This component enables GitOps-managed
applications to consume secrets from Pulumi ESC without storing them in Git.

Architecture:
- External Secrets Operator for Kubernetes secret synchronization
- Pulumi ESC as the centralized secret store
- ClusterSecretStore resources for ESC environment access
- Support for multiple environments (dev, na, etc.)
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs
from pulumi_kubernetes.core.v1 import Namespace, Secret
from pulumi_kubernetes.apiextensions import CustomResource

class TclusterClusterSecrets(ComponentResource):
    """
    TCLUSTER Cluster Secrets Component
    
    Deploys and configures External Secrets Operator (ESO) to integrate with
    Pulumi ESC for centralized secret management. This enables applications
    deployed via GitOps to consume secrets securely without storing them in Git.
    
    Features:
    - External Secrets Operator deployment via Helm
    - ClusterSecretStore configuration for Pulumi ESC
    - Support for multiple ESC environments
    - Automatic secret synchronization
    - PushSecret support for bidirectional sync
    """
    
    def __init__(self, 
                 name: str, 
                 args: Optional[Dict[str, Any]] = None, 
                 opts: Optional[ResourceOptions] = None):
        """
        Initialize the TCLUSTER Cluster Secrets component.
        
        Args:
            name: The name of this component instance
            args: Component configuration arguments
                - k8s_provider: Kubernetes provider for the cluster
                - pulumi_organization: Pulumi organization name
                - pulumi_access_token: Pulumi access token (secret)
                - environment: Environment name (dev, na, etc.)
                - chart_version: ESO Helm chart version
                - namespace: Namespace for ESO deployment
                - secret_stores: List of secret store configurations
            opts: Pulumi resource options
        """
        
        super().__init__("tcluster-cluster:secrets:TclusterClusterSecrets", name, None, opts)
        
        args = args or {}
        
        # Component configuration
        self.k8s_provider = args.get("k8s_provider")
        self.pulumi_organization = args.get("pulumi_organization") or pulumi.get_organization()
        self.pulumi_access_token = args.get("pulumi_access_token")
        self.environment = args.get("environment", "dev")
        self.chart_version = args.get("chart_version", "0.19.2")
        self.namespace_name = args.get("namespace", "external-secrets")
        
        # Secret store configurations
        self.secret_stores = args.get("secret_stores", [
            {
                "name": "esc-default-secrets",
                "project": "secrets",
                "environment": "default",
                "description": "Default secret store for shared secrets"
            },
            {
                "name": f"esc-{self.environment}-secrets",
                "project": "secrets", 
                "environment": f"tcluster-{self.environment}",
                "description": f"Environment-specific secrets for {self.environment}"
            }
        ])
        
        # Create namespace for External Secrets Operator
        self.namespace = Namespace(
            f"{name}-namespace",
            metadata={
                "name": self.namespace_name,
                "labels": {
                    "name": self.namespace_name,
                    "app.kubernetes.io/name": "external-secrets",
                    "app.kubernetes.io/part-of": "tcluster-cluster-secrets",
                    "tcluster.jamandtea.net/component": "secrets"
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider
            )
        )
        
        # Create Kubernetes secret with Pulumi access token
        self.pulumi_token_secret = Secret(
            f"{name}-pulumi-token",
            metadata={
                "name": "pulumi-esc-token",
                "namespace": self.namespace_name,
                "labels": {
                    "app.kubernetes.io/name": "external-secrets",
                    "app.kubernetes.io/component": "authentication"
                }
            },
            string_data={
                "token": self.pulumi_access_token
            },
            type="Opaque",
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.namespace]
            )
        )
        
        # Deploy External Secrets Operator via Helm
        self.eso_release = self._deploy_external_secrets_operator()
        
        # Create ClusterSecretStore resources for each configured store
        self.secret_stores_resources = []
        for store_config in self.secret_stores:
            secret_store = self._create_cluster_secret_store(store_config)
            self.secret_stores_resources.append(secret_store)
        
        # Export component outputs
        self.register_outputs({
            "namespace": self.namespace_name,
            "eso_version": self.chart_version,
            "secret_stores": [store["name"] for store in self.secret_stores],
            "pulumi_organization": self.pulumi_organization,
            "environment": self.environment
        })
    
    def _deploy_external_secrets_operator(self) -> Release:
        """
        Deploy External Secrets Operator using Helm.
        
        Returns:
            Helm release for External Secrets Operator
        """
        
        return Release(
            "external-secrets",
            k8s.helm.v3.ReleaseArgs(
                chart="external-secrets",
                version=self.chart_version,
                namespace=self.namespace_name,
                repository_opts=RepositoryOptsArgs(
                    repo="https://charts.external-secrets.io"
                ),
                values={
                    "installCRDs": True,  # Install CRDs with the chart
                    "replicaCount": 2,  # HA deployment
                    "leaderElect": True,
                    "webhook": {
                        "replicaCount": 2,  # HA webhook
                    },
                    "certController": {
                        "replicaCount": 1,
                    },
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
                        }
                    },
                    "certController": {
                        "resources": {
                            "requests": {
                                "cpu": "10m",
                                "memory": "32Mi"
                            },
                            "limits": {
                                "cpu": "100m",
                                "memory": "128Mi"
                            }
                        }
                    },
                    "serviceMonitor": {
                        "enabled": False,  # Disable Prometheus monitoring to avoid service conflicts
                        "interval": "30s"
                    },
                    "metrics": {
                        "service": {
                            "enabled": False  # Disable metrics service to avoid conflicts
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
                wait_for_jobs=True,
                timeout=300,
                create_namespace=False,  # We already created it
                cleanup_on_fail=True,
                atomic=True
            ),
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.namespace, self.pulumi_token_secret]
            )
        )
    
    def _create_cluster_secret_store(self, store_config: Dict[str, Any]) -> CustomResource:
        """
        Create a ClusterSecretStore resource for accessing Pulumi ESC.
        
        Args:
            store_config: Configuration for the secret store
                - name: Name of the ClusterSecretStore
                - project: Pulumi ESC project name
                - environment: Pulumi ESC environment name
                - description: Human-readable description
        
        Returns:
            ClusterSecretStore CustomResource
        """
        
        return CustomResource(
            store_config["name"],
            api_version="external-secrets.io/v1",
            kind="ClusterSecretStore",
            metadata={
                "name": store_config["name"],
                "labels": {
                    "app.kubernetes.io/name": "external-secrets",
                    "app.kubernetes.io/component": "cluster-secret-store",
                    "tcluster.jamandtea.net/environment": self.environment,
                    "tcluster.jamandtea.net/project": store_config["project"]
                },
                "annotations": {
                    "description": store_config.get("description", f"Secret store for {store_config['environment']}")
                }
            },
            spec={
                "provider": {
                    "pulumi": {
                        "organization": self.pulumi_organization,
                        "project": store_config["project"],
                        "environment": store_config["environment"],
                        "accessToken": {
                            "secretRef": {
                                "name": "pulumi-esc-token",
                                "namespace": self.namespace_name,
                                "key": "token"
                            }
                        }
                    }
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.eso_release]
            )
        )