#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster KEDA Component

Manages KEDA (Kubernetes Event-Driven Autoscaling) for enabling scale-to-zero
functionality for GPU inference workloads in TCLUSTER clusters.

KEDA monitors metrics (e.g., from Prometheus) and scales workloads between
0 and N replicas based on demand, enabling cost-effective GPU usage.
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs
from pulumi_kubernetes.core.v1 import Namespace


class TclusterClusterKeda(ComponentResource):
    """
    TCLUSTER Cluster KEDA Component

    Deploys KEDA for event-driven autoscaling, primarily used for:
    - Scale-to-zero GPU inference workloads
    - Prometheus-based scaling triggers
    - Cost optimization through demand-based scaling

    Features:
    - KEDA operator deployment via Helm
    - Prometheus metrics integration
    - Support for ScaledObject resources
    """

    def __init__(self,
                 name: str,
                 args: Optional[Dict[str, Any]] = None,
                 opts: Optional[ResourceOptions] = None):
        """
        Initialize the TCLUSTER Cluster KEDA component.

        Args:
            name: The name of this component instance
            args: Component configuration arguments
                - k8s_provider: Kubernetes provider for the cluster
                - chart_version: KEDA Helm chart version
                - namespace: Namespace for KEDA deployment
                - prometheus_address: Prometheus server address for metrics
            opts: Pulumi resource options
        """

        super().__init__("tcluster-cluster:keda:TclusterClusterKeda", name, None, opts)

        args = args or {}

        # Component configuration
        self.k8s_provider = args.get("k8s_provider")
        self.chart_version = args.get("chart_version", "2.19.0")
        self.namespace_name = args.get("namespace", "keda")
        self.prometheus_address = args.get(
            "prometheus_address",
            "http://k8s-monitoring-prometheus.grafana.svc:9090"
        )

        # Create namespace for KEDA
        self.namespace = Namespace(
            f"{name}-namespace",
            metadata={
                "name": self.namespace_name,
                "labels": {
                    "name": self.namespace_name,
                    "app.kubernetes.io/name": "keda",
                    "app.kubernetes.io/part-of": "tcluster-cluster-keda",
                    "tcluster.jamandtea.net/component": "keda"
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider
            )
        )

        # Deploy KEDA via Helm
        self.helm_release = self._deploy_keda()

        # Export component outputs
        self.register_outputs({
            "namespace": self.namespace_name,
            "chart_version": self.chart_version,
            "prometheus_address": self.prometheus_address
        })

    def _deploy_keda(self) -> Release:
        """
        Deploy KEDA using Helm.

        Returns:
            Helm release for KEDA
        """

        return Release(
            "keda",
            k8s.helm.v3.ReleaseArgs(
                chart="keda",
                version=self.chart_version,
                namespace=self.namespace_name,
                repository_opts=RepositoryOptsArgs(
                    repo="https://kedacore.github.io/charts"
                ),
                values={
                    # Pin image tag explicitly — Helm's three-way merge can
                    # preserve stale appVersion-derived tags across chart upgrades
                    "image": {
                        "keda": {
                            "tag": "2.19.0",
                        },
                        "metricsApiServer": {
                            "tag": "2.19.0",
                        },
                        "webhooks": {
                            "tag": "2.19.0",
                        },
                    },
                    # Prometheus integration for metrics server
                    "prometheus": {
                        "metricServer": {
                            "enabled": True
                        },
                        "webhookPrometheusMetrics": {
                            "enabled": True
                        },
                        "operator": {
                            "enabled": True
                        }
                    },
                    # Resource limits - minimal requests to fit on constrained nodes
                    "resources": {
                        "operator": {
                            "requests": {
                                "cpu": "25m",
                                "memory": "64Mi"
                            },
                            "limits": {
                                "cpu": "500m",
                                "memory": "256Mi"
                            }
                        },
                        "metricServer": {
                            "requests": {
                                "cpu": "25m",
                                "memory": "64Mi"
                            },
                            "limits": {
                                "cpu": "200m",
                                "memory": "128Mi"
                            }
                        },
                        "webhooks": {
                            "requests": {
                                "cpu": "10m",
                                "memory": "32Mi"
                            },
                            "limits": {
                                "cpu": "100m",
                                "memory": "64Mi"
                            }
                        }
                    },
                    # Logging configuration
                    "logging": {
                        "operator": {
                            "level": "info"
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
