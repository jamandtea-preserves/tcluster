#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster ArgoCD Component

Installs ArgoCD with HA configuration for GitOps management.
Includes integration points for Tailscale access and Grafana Cloud monitoring.

Key Features:
- HA ArgoCD deployment with Redis HA
- Node affinity to avoid GPU nodes  
- HTTPRoute integration with Envoy Gateway
- ServiceMonitor for Grafana Cloud metrics
- Initial repository configuration
"""

import pulumi
import pulumi_kubernetes as k8s
from typing import Optional, Dict, Any, List

class TclusterClusterArgo(pulumi.ComponentResource):
    """
    ArgoCD GitOps platform component for TCLUSTER cluster.
    
    Deploys ArgoCD in HA mode with:
    - Redis HA for state management
    - Multi-replica deployment for resilience
    - Node affinity to avoid GPU nodes
    - Integration with existing platform services
    """
    
    def __init__(self, name: str, args: Optional[Dict[str, Any]] = None, opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("jamandtea:tcluster:ClusterArgo", name, None, opts)
        
        args = args or {}
        
        # Required dependencies
        self.k8s_provider = args.get("k8s_provider")
        self.environment = args.get("environment", "dev")
        self.cluster_name = args.get("cluster_name", "tcluster")
        self.domain = args.get("domain", "example.com")
        
        # ArgoCD configuration
        self.namespace = args.get("namespace", "argocd")
        self.admin_password = args.get("admin_password")  # From ESC
        self.github_token = args.get("github_token")      # From ESC
        self.repo_url = args.get("repo_url", "https://github.com/example/your-gitops-repo")
        self.repo_path = args.get("repo_path", "gitops")
        self.repo_branch = args.get("repo_branch", "main")
        # Credential template: every repo under this URL prefix uses the same token
        self.github_org_url = args.get("github_org_url", "https://github.com/example")
        self.github_user = args.get("github_user", "example-bot")
        
        # Create namespace
        self.argocd_namespace = self._create_namespace()
        
        # Install ArgoCD via Helm
        self.argocd_release = self._install_argocd()
        
        # ArgoCD is reached over the tailnet by default (see the gitops stack).
        # A public HTTPS route is opt-in; if you enable it, put auth (SSO) in front.
        self.argocd_route = self._create_httproute() if args.get("public_route", False) else None
        
        # Create ServiceMonitor for monitoring
        self.service_monitor = self._create_service_monitor()
        
        # Initial repository configuration (post-install)
        self.initial_repo = self._configure_initial_repository()
        
        # Create bootstrap applications for GitOps self-management
        self.bootstrap_apps = self._create_bootstrap_applications()
        
        # Register outputs
        self.register_outputs({
            "namespace": self.namespace,
            "admin_url": f"https://argocd.{self.environment}.{self.domain}",
            "argocd_server_service": self.argocd_release.status.apply(
                lambda status: f"{self.namespace}/argocd-server"
            ),
            "repository_config": {
                "url": self.repo_url,
                "path": self.repo_path,
                "branch": self.repo_branch
            },
            "bootstrap_application": self.bootstrap_apps["bootstrap"].metadata.apply(lambda m: m["name"])
        })
    
    @property
    def admin_url(self):
        """Property to access ArgoCD admin URL"""
        return f"https://argocd.{self.environment}.{self.domain}"
    
    @property
    def server_service(self):
        """Property to access server service reference"""
        return f"{self.namespace}/argocd-server"
        
    def _create_namespace(self):
        """Create ArgoCD namespace"""
        return k8s.core.v1.Namespace(
            "argocd-namespace",
            metadata={
                "name": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "argocd",
                    "app.kubernetes.io/component": "gitops",
                    "tcluster.jamandtea.net/component": "cluster-argo"
                }
            },
            opts=pulumi.ResourceOptions(parent=self, provider=self.k8s_provider)
        )
    
    def _install_argocd(self):
        """Install ArgoCD using Helm chart with HA configuration"""
        
        # Build Helm values for HA configuration
        values = self._build_helm_values()
        
        return k8s.helm.v3.Release(
            "argocd",
            k8s.helm.v3.ReleaseArgs(
                chart="argo-cd",
                repository_opts=k8s.helm.v3.RepositoryOptsArgs(
                    repo="https://argoproj.github.io/argo-helm"
                ),
                version="9.4.7",
                namespace=self.namespace,
                values=values,
                create_namespace=False,  # We create it explicitly
                wait_for_jobs=True,
                timeout=300,  # 5 minutes for HA deployment
            ),
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.argocd_namespace]
            )
        )
    
    def _build_helm_values(self) -> Dict[str, Any]:
        """Build Helm values for ArgoCD configuration

        For dev environment: lightweight non-HA configuration
        For prod environment: HA configuration with Redis HA
        """

        # Base domain for ArgoCD
        argocd_domain = f"argocd.{self.environment}.{self.domain}"

        # Determine if this is a lightweight deployment (dev, test, etc.)
        lightweight = self.environment in ["dev", "devops", "test", "staging"]

        values = {
            # Global configuration
            "global": {
                "domain": argocd_domain,
                "image": {
                    "tag": "v3.3.2",
                },
                "logging": {
                    "format": "json",
                    "level": "info"
                }
            },

            # Redis configuration - standalone for lightweight, HA for prod
            "redis-ha": {
                "enabled": not lightweight
            },
            "redis": {
                "enabled": lightweight,  # Use standalone redis for dev
            },

            # Controller configuration
            "controller": {
                "replicas": 1,
                "resources": {
                    "limits": {
                        "cpu": "500m" if lightweight else "1000m",
                        "memory": "1536Mi" if lightweight else "2Gi"
                    },
                    "requests": {
                        "cpu": "100m" if lightweight else "500m",
                        "memory": "512Mi" if lightweight else "1Gi"
                    }
                },
                "pdb": {
                    "enabled": not lightweight,
                    "minAvailable": 1
                }
            },

            # Server configuration
            "server": {
                "replicas": 1 if lightweight else 2,
                "resources": {
                    "limits": {
                        "cpu": "250m" if lightweight else "500m",
                        "memory": "256Mi" if lightweight else "1Gi"
                    },
                    "requests": {
                        "cpu": "50m" if lightweight else "250m",
                        "memory": "128Mi" if lightweight else "512Mi"
                    }
                },
                "pdb": {
                    "enabled": not lightweight,
                    "minAvailable": 1
                },
                # Disable default ingress (we use HTTPRoute)
                "ingress": {
                    "enabled": False
                },
                "service": {
                    "type": "ClusterIP",
                    "annotations": {
                        "tcluster.jamandtea.net/exposed-via": "envoy-gateway-httproute"
                    }
                },
                # Enable metrics for monitoring
                "metrics": {
                    "enabled": True,
                    "service": {
                        "annotations": {
                            "prometheus.io/scrape": "true",
                            "prometheus.io/port": "8083",
                            "prometheus.io/path": "/metrics"
                        }
                    }
                },
                # Initial admin password (from ESC)
                "argocdServerAdminPassword": self.admin_password,
                "argocdServerAdminPasswordMtime": "2024-01-01T00:00:00Z"
            },

            # Repo server configuration
            "repoServer": {
                "replicas": 1 if lightweight else 2,
                "resources": {
                    "limits": {
                        "cpu": "250m" if lightweight else "1000m",
                        "memory": "256Mi" if lightweight else "2Gi"
                    },
                    "requests": {
                        "cpu": "50m" if lightweight else "500m",
                        "memory": "128Mi" if lightweight else "1Gi"
                    }
                },
                "pdb": {
                    "enabled": not lightweight,
                    "minAvailable": 1
                },
                # Enable metrics
                "metrics": {
                    "enabled": True,
                    "service": {
                        "annotations": {
                            "prometheus.io/scrape": "true",
                            "prometheus.io/port": "8084",
                            "prometheus.io/path": "/metrics"
                        }
                    }
                }
            },

            # ApplicationSet controller
            "applicationSet": {
                "replicas": 1,
                "resources": {
                    "limits": {
                        "cpu": "100m" if lightweight else "250m",
                        "memory": "128Mi" if lightweight else "512Mi"
                    },
                    "requests": {
                        "cpu": "25m" if lightweight else "100m",
                        "memory": "64Mi" if lightweight else "256Mi"
                    }
                }
            },

            # Notifications controller
            "notifications": {
                "enabled": True,
                "resources": {
                    "limits": {
                        "cpu": "100m" if lightweight else "250m",
                        "memory": "128Mi" if lightweight else "256Mi"
                    },
                    "requests": {
                        "cpu": "25m" if lightweight else "100m",
                        "memory": "64Mi" if lightweight else "128Mi"
                    }
                }
            },

            # Disable Dex (we'll use built-in auth for now)
            "dex": {
                "enabled": False
            },

            # Config management plugins (disabled for now)
            "configs": {
                "cmp": {
                    "create": False
                },
                # ArgoCD parameters (argocd-cmd-params-cm)
                "params": {
                    # Enable insecure mode for HTTPRoute (SSL terminated at gateway)
                    "server.insecure": True,
                    # Repository server timeout
                    "server.repo.server.timeout.seconds": 120
                }
            }
        }

        return values
    
    def _create_httproute(self):
        """Create HTTPRoute for ArgoCD HTTPS access via Envoy Gateway"""
        
        argocd_domain = f"argocd.{self.environment}.{self.domain}"
        
        return k8s.apiextensions.CustomResource(
            "argocd-httproute",
            api_version="gateway.networking.k8s.io/v1",
            kind="HTTPRoute",
            metadata={
                "name": "argocd-httproute",
                "namespace": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "argocd-httproute",
                    "app.kubernetes.io/component": "routing",
                    "tcluster.jamandtea.net/component": "cluster-argo"
                }
            },
            spec={
                "parentRefs": [
                    {
                        "name": "tcluster-gateway",
                        "namespace": "envoy-gateway-system",
                        "sectionName": "https"
                    }
                ],
                "hostnames": [argocd_domain],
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
                                "name": self.argocd_release.name.apply(lambda name: f"{name}-server"),
                                "port": 80,
                                "weight": 100
                            }
                        ]
                    }
                ]
            },
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.argocd_release]
            )
        )
    
    def _create_service_monitor(self):
        """Create ServiceMonitor for Grafana Cloud integration"""
        
        return k8s.apiextensions.CustomResource(
            "argocd-servicemonitor",
            api_version="monitoring.coreos.com/v1",
            kind="ServiceMonitor",
            metadata={
                "name": "argocd-metrics",
                "namespace": self.namespace,
                "labels": {
                    "app.kubernetes.io/name": "argocd",
                    "app.kubernetes.io/component": "monitoring",
                    "tcluster.jamandtea.net/component": "cluster-argo"
                }
            },
            spec={
                "endpoints": [
                    # ArgoCD Server metrics
                    {
                        "port": "metrics",
                        "path": "/metrics",
                        "interval": "30s"
                    },
                    # ArgoCD Repo Server metrics
                    {
                        "port": "metrics",
                        "path": "/metrics",
                        "interval": "30s"
                    },
                    # ArgoCD Controller metrics
                    {
                        "port": "metrics", 
                        "path": "/metrics",
                        "interval": "30s"
                    }
                ],
                "selector": {
                    "matchLabels": {
                        "app.kubernetes.io/name": "argocd-metrics"
                    }
                },
                "namespaceSelector": {
                    "matchNames": [self.namespace]
                }
            },
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.argocd_release]
            )
        )
    
    def _configure_initial_repository(self):
        """Create credential template for GitHub org and repo-specific secret.

        The credential template matches every repo under github_org_url,
        so ArgoCD can sync from any repo in the org without per-repo secrets.
        The repo-specific secret is kept for the primary gitops repo to ensure
        it's always explicitly configured.
        """

        # Credential template for all repos in the GitHub org
        self.github_cred_template = k8s.core.v1.Secret(
            "github-cred-template",
            metadata={
                "name": "github-cred-template",
                "namespace": self.namespace,
                "labels": {
                    "argocd.argoproj.io/secret-type": "repo-creds",
                    "app.kubernetes.io/name": "argocd-repo-creds",
                    "app.kubernetes.io/component": "repository",
                    "tcluster.jamandtea.net/component": "cluster-argo"
                }
            },
            string_data={
                "type": "git",
                "url": self.github_org_url,
                "username": self.github_user,
                "password": self.github_token
            },
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.argocd_release]
            )
        )

        return k8s.core.v1.Secret(
            "gitops-repo",
            metadata={
                "name": "gitops-repo",
                "namespace": self.namespace,
                "labels": {
                    "argocd.argoproj.io/secret-type": "repository",
                    "app.kubernetes.io/name": "argocd-repo-secret",
                    "app.kubernetes.io/component": "repository",
                    "tcluster.jamandtea.net/component": "cluster-argo"
                }
            },
            string_data={
                "type": "git",
                "url": self.repo_url,
                "username": self.github_user,
                "password": self.github_token
            },
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.argocd_release]
            )
        )
    
    def _create_bootstrap_applications(self):
        """Create bootstrap ArgoCD application for GitOps self-management.

        This creates a single bootstrap Application that watches the cluster-specific
        directory (e.g., gitops/clusters/dev/). That directory contains an ApplicationSet
        which auto-discovers and deploys services from gitops/services/*/overlays/{env}/.

        Directory structure:
            gitops/
            ├── clusters/
            │   └── {env}/
            │       └── applicationset.yaml   # Auto-discovers services
            └── services/
                └── {service}/
                    ├── base/                 # Common manifests
                    └── overlays/
                        └── {env}/            # Env-specific config
        """

        # Bootstrap Application - applies the ApplicationSet for this cluster
        bootstrap_app = k8s.apiextensions.CustomResource(
            "bootstrap-cluster",
            api_version="argoproj.io/v1alpha1",
            kind="Application",
            metadata={
                "name": f"bootstrap-{self.environment}",
                "namespace": self.namespace,
                "annotations": {
                    "argocd.argoproj.io/manifest-generate-paths": f"/{self.repo_path}/clusters/{self.environment}"
                },
                "labels": {
                    "app.kubernetes.io/name": f"bootstrap-{self.environment}",
                    "app.kubernetes.io/component": "gitops-bootstrap",
                    "tcluster.jamandtea.net/component": "cluster-argo",
                    "tcluster.jamandtea.net/cluster": self.environment
                }
            },
            spec={
                "project": "default",
                "source": {
                    "repoURL": self.repo_url,
                    "targetRevision": self.repo_branch,
                    "path": f"{self.repo_path}/clusters/{self.environment}"
                },
                "destination": {
                    "server": "https://kubernetes.default.svc",
                    "namespace": self.namespace
                },
                "syncPolicy": {
                    "automated": {
                        "prune": True,
                        "selfHeal": True
                    },
                    "syncOptions": [
                        "CreateNamespace=true"
                    ],
                    "retry": {
                        "limit": 5,
                        "backoff": {
                            "duration": "5s",
                            "factor": 2,
                            "maxDuration": "3m"
                        }
                    }
                }
            },
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.argocd_release, self.initial_repo]
            )
        )

        return {
            "bootstrap": bootstrap_app
        }