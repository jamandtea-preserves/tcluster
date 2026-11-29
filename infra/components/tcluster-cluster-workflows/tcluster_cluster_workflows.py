#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster Workflows Component

Manages Argo Workflows for GitOps-compliant GPU lifecycle management in TCLUSTER
clusters. Workflows enable git-based scaling operations by committing changes to
the repository rather than directly modifying cluster state.

Primary use case: gpu-watchdog and justfile commands trigger workflows that:
1. Clone the repo
2. Modify manifests (minReplicas: 0/1)
3. Commit and push
4. Trigger ArgoCD sync
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs
from pulumi_kubernetes.core.v1 import Namespace


class TclusterClusterWorkflows(ComponentResource):
    """
    TCLUSTER Cluster Workflows Component

    Deploys Argo Workflows for GitOps-compliant automation, primarily used for:
    - GPU workload lifecycle management (scale up/down via git commits)
    - Audit trail of all scaling operations in git history
    - Integration with gpu-watchdog for automatic idle timeout

    Features:
    - Argo Workflows controller via Helm
    - ARM64 node affinity for cost optimization
    - Minimal resource footprint
    - Server/UI enabled with ARM64 affinity and minimal resources
    """

    def __init__(self,
                 name: str,
                 args: Optional[Dict[str, Any]] = None,
                 opts: Optional[ResourceOptions] = None):
        """
        Initialize the TCLUSTER Cluster Workflows component.

        Args:
            name: The name of this component instance
            args: Component configuration arguments
                - k8s_provider: Kubernetes provider for the cluster
                - chart_version: Argo Workflows Helm chart version
                - namespace: Namespace for Argo Workflows deployment
            opts: Pulumi resource options
        """

        super().__init__("tcluster-cluster:workflows:TclusterClusterWorkflows", name, None, opts)

        args = args or {}

        # Component configuration
        self.k8s_provider = args.get("k8s_provider")
        self.chart_version = args.get("chart_version", "0.47.4")
        self.namespace_name = args.get("namespace", "argo-workflows")
        self.artifacts_bucket = args.get("artifacts_bucket")
        self.artifacts_region = args.get("artifacts_region", "us-east-1")
        self.service_account_role_arn = args.get("service_account_role_arn")

        # Create namespace for Argo Workflows
        self.namespace = Namespace(
            f"{name}-namespace",
            metadata={
                "name": self.namespace_name,
                "labels": {
                    "name": self.namespace_name,
                    "app.kubernetes.io/name": "argo-workflows",
                    "app.kubernetes.io/part-of": "tcluster-cluster-workflows",
                    "tcluster.jamandtea.net/component": "workflows"
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider
            )
        )

        # Deploy Argo Workflows via Helm
        self.helm_release = self._deploy_argo_workflows()

        # Export component outputs
        self.register_outputs({
            "namespace": self.namespace_name,
            "chart_version": self.chart_version
        })

    def _build_artifact_config(self) -> dict:
        """Build artifact repository config for Helm values."""
        if self.artifacts_bucket is None:
            return {}
        return {
            "artifactRepository": {
                "s3": {
                    "bucket": self.artifacts_bucket,
                    "region": self.artifacts_region,
                    "endpoint": f"s3.{self.artifacts_region}.amazonaws.com",
                    "useSDKCreds": True,
                    "insecure": False,
                    # accessKeySecret/secretKeySecret are required by the chart
                    # template even when useSDKCreds=True (chart bug). Provide
                    # empty refs so the template renders; they are not used at
                    # runtime because useSDKCreds takes precedence.
                    "accessKeySecret": {
                        "name": "unused",
                        "key": "accesskey",
                    },
                    "secretKeySecret": {
                        "name": "unused",
                        "key": "secretkey",
                    },
                }
            }
        }

    def _deploy_argo_workflows(self) -> Release:
        """
        Deploy Argo Workflows using Helm.

        Returns:
            Helm release for Argo Workflows
        """

        return Release(
            "argo-workflows",
            k8s.helm.v3.ReleaseArgs(
                chart="argo-workflows",
                version=self.chart_version,
                namespace=self.namespace_name,
                repository_opts=RepositoryOptsArgs(
                    repo="https://argoproj.github.io/argo-helm"
                ),
                values={
                    # Controller configuration
                    "controller": {
                        "resources": {
                            "requests": {
                                "cpu": "25m",
                                "memory": "64Mi"
                            },
                            "limits": {
                                "cpu": "500m",
                                "memory": "256Mi"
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
                        # Workflow defaults
                        "workflowDefaults": {
                            "spec": {
                                "serviceAccountName": "argo-workflow",
                                "ttlStrategy": {
                                    "secondsAfterCompletion": 3600,  # Clean up after 1 hour
                                    "secondsAfterSuccess": 1800,     # 30 min for successful
                                    "secondsAfterFailure": 7200      # 2 hours for failed (debugging)
                                }
                            }
                        }
                    },
                    # Server/UI enabled for workflow visibility
                    "server": {
                        "enabled": True,
                        "secure": False,  # Tailscale handles encryption
                        "authMode": "server",  # Server validates tokens with its own SA
                        "resources": {
                            "requests": {
                                "cpu": "25m",
                                "memory": "64Mi"
                            },
                            "limits": {
                                "cpu": "500m",
                                "memory": "256Mi"
                            }
                        },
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
                    # Use emissary executor (no docker socket required)
                    "executor": {
                        "name": "emissary"
                    },
                    # Workflow archive disabled (no database needed for our use case)
                    "workflow": {
                        "serviceAccount": {
                            "create": True,
                            "name": "argo-workflow",
                            **({"annotations": {
                                "eks.amazonaws.com/role-arn": self.service_account_role_arn
                            }} if self.service_account_role_arn is not None else {})
                        }
                    },
                    # Artifact repository configuration (S3)
                    **self._build_artifact_config(),
                    # CRDs - install via Helm (single cluster)
                    "crds": {
                        "install": True,
                        "keep": True
                    }
                },
                wait_for_jobs=True,
                timeout=600,  # 10 minutes for slower clusters
                create_namespace=False,  # We already created it
                cleanup_on_fail=True,
                atomic=True
            ),
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.namespace]
            )
        )
