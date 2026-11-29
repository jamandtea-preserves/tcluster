#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TclusterClusterGPU: Modern GPU management component for Kubernetes

Combines NVIDIA GPU Operator, KAI Scheduler, and enhanced monitoring
for comprehensive GPU resource management.
"""

import pulumi
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs
from pulumi_kubernetes.apiextensions import CustomResource
from typing import Dict, Any, Optional


# Default queue for testing (replaced priority groups with KAI queues)
DEFAULT_QUEUE = "gpu-development"


class TclusterClusterGPU(pulumi.ComponentResource):
    """
    Modern GPU management component that provides:
    - NVIDIA GPU Operator with enhanced DCGM monitoring
    - KAI Scheduler for intelligent GPU workload placement
    - Custom GPU labeling system (performance tiers, KAI queue integration)
    - MIG and Triton monitoring framework (future-ready)
    """

    def __init__(self, name: str, args: Optional[Dict[str, Any]] = None, opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("jamandtea:tcluster:ClusterGPU", name, None, opts)

        # Parse arguments with defaults
        args = args or {}

        # Required dependencies
        self.cluster = args.get("cluster")
        self.k8s_provider = args.get("provider")
        self.node_groups = args.get("node_groups", {})

        if not self.cluster or not self.k8s_provider:
            raise ValueError("TclusterClusterGPU requires 'cluster' and 'provider' arguments")

        # Configuration
        self.enable_gpu_operator = args.get("enable_gpu_operator", True)
        self.enable_kai_scheduler = args.get("enable_kai_scheduler", True)
        self.enable_enhanced_monitoring = args.get("enable_enhanced_monitoring", True)
        self.driver_strategy = args.get("driver_strategy", "pre-installed")

        # GPU sharing and future features
        self.enable_mig_framework = args.get("enable_mig_framework", False)
        self.enable_triton_monitoring = args.get("enable_triton_monitoring", False)

        # Initialize components
        self.gpu_operator = None
        self.kai_scheduler = None
        self.dcgm_exporter_patch = None

        # Deploy GPU Operator
        if self.enable_gpu_operator:
            self.gpu_operator = self._deploy_gpu_operator()
            self.dcgm_exporter_patch = None

        # Deploy KAI Scheduler
        if self.enable_kai_scheduler:
            self.kai_scheduler = self._deploy_kai_scheduler()

        # Create ServiceMonitor for DCGM metrics if monitoring is enabled
        self.dcgm_service_monitor = None
        if self.enable_enhanced_monitoring and self.gpu_operator:
            self.dcgm_service_monitor = self._create_dcgm_service_monitor()

        # Register outputs
        self.register_outputs({
            "gpu_operator_name": self.gpu_operator.name if self.gpu_operator else None,
            "kai_scheduler_name": self.kai_scheduler.name if self.kai_scheduler else None,
            "dcgm_exporter_patched": self.dcgm_exporter_patch.metadata.name if self.dcgm_exporter_patch else None,
            "dcgm_service_monitor": self.dcgm_service_monitor.id if self.dcgm_service_monitor else None,
            "enhanced_monitoring_enabled": self.enable_enhanced_monitoring,
        })

    def _deploy_gpu_operator(self) -> Release:
        """
        Deploy NVIDIA GPU Operator with enhanced configuration.
        """

        # Configure driver and toolkit based on strategy
        driver_enabled = self.driver_strategy == "operator-managed"
        toolkit_enabled = True

        # Use shorter name to avoid exceeding Kubernetes 63-char limit
        gpu_operator = Release(
            "gpu-operator",
            k8s.helm.v3.ReleaseArgs(
                chart="gpu-operator",
                version="25.10.1",
                namespace="gpu-operator",
                create_namespace=True,
                repository_opts=RepositoryOptsArgs(
                    repo="https://helm.ngc.nvidia.com/nvidia"
                ),
                values={
                    "driver": {
                        "enabled": driver_enabled
                    },
                    "toolkit": {
                        "enabled": toolkit_enabled
                    },
                    "devicePlugin": {
                        "enabled": True
                    },
                    "dcgm": {
                        "enabled": True
                    },
                    "dcgmExporter": {
                        "enabled": True,
                        "serviceMonitor": {
                            "enabled": False
                        }
                    },
                    # GPU Operator controller pod: x86-only, containerd runtime
                    "operator": {
                        "defaultRuntime": "containerd",
                        "affinity": {
                            "nodeAffinity": {
                                "requiredDuringSchedulingIgnoredDuringExecution": {
                                    "nodeSelectorTerms": [{
                                        "matchExpressions": [{
                                            "key": "kubernetes.io/arch",
                                            "operator": "In",
                                            "values": ["amd64"]
                                        }]
                                    }]
                                }
                            }
                        }
                    },
                    "nodeFeatureDiscovery": {
                        "enabled": True
                    },
                    "gfd": {
                        "enabled": True
                    },
                    # All GPU Operator DaemonSets must tolerate GPU node taints so they
                    # can run on GPU nodes and initialize drivers/toolkit/device-plugin.
                    # Without this, GPU nodes never become Ready after the taint was added.
                    # NOTE: The chart has no top-level 'tolerations' key — DaemonSet
                    # tolerations go under 'daemonsets.tolerations'. This REPLACES the
                    # chart default (nvidia.com/gpu), so we must include both.
                    "daemonsets": {
                        "tolerations": [
                            {
                                "key": "nvidia.com/gpu",
                                "operator": "Exists",
                                "effect": "NoSchedule"
                            },
                            {
                                "key": "node.jamandtea.net/preemptible",
                                "operator": "Exists",
                                "effect": "NoSchedule"
                            }
                        ]
                    },
                    # NFD worker also needs GPU node tolerations to discover GPU
                    # features on tainted nodes.
                    "node-feature-discovery": {
                        "worker": {
                            "tolerations": [
                                {
                                    "key": "nvidia.com/gpu",
                                    "operator": "Exists",
                                    "effect": "NoSchedule"
                                },
                                {
                                    "key": "node.jamandtea.net/preemptible",
                                    "operator": "Exists",
                                    "effect": "NoSchedule"
                                }
                            ]
                        }
                    }
                },
                wait_for_jobs=True
            ),
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cluster] if self.cluster else []
            )
        )

        return gpu_operator

    def _create_dcgm_service_monitor(self) -> CustomResource:
        """
        Create ServiceMonitor for DCGM exporter to enable Prometheus metrics collection.
        """

        service_monitor = CustomResource(
            f"{self.get_name()}-dcgm-service-monitor",
            api_version="monitoring.coreos.com/v1",
            kind="ServiceMonitor",
            metadata={
                "name": "dcgm-exporter",
                "namespace": "gpu-operator",
                "labels": {
                    "app.kubernetes.io/name": "dcgm-exporter",
                    "app.kubernetes.io/component": "gpu-metrics"
                }
            },
            spec={
                "selector": {
                    "matchLabels": {
                        "app": "nvidia-dcgm-exporter"
                    }
                },
                "endpoints": [
                    {
                        "port": "gpu-metrics",
                        "path": "/metrics",
                        "interval": "30s",
                        "scrapeTimeout": "10s"
                    }
                ],
                "namespaceSelector": {
                    "matchNames": ["gpu-operator"]
                }
            },
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.gpu_operator] if self.gpu_operator else []
            )
        )

        return service_monitor

    def _deploy_kai_scheduler(self) -> Release:
        """
        Deploy NVIDIA KAI Scheduler for intelligent GPU workload placement.

        The Release resource handles CRD installation atomically via the Helm SDK.
        The chart includes a pre-install/pre-upgrade hook that creates the required
        Config CR (kai-config). CRD reference files are kept in crds/kai-scheduler-<version>/
        for version upgrade reference.
        """
        kai_version = "v0.13.4"
        kai_chart = "oci://ghcr.io/kai-scheduler/kai-scheduler/kai-scheduler"

        kai_scheduler = Release(
            "kai-scheduler",
            k8s.helm.v3.ReleaseArgs(
                chart=kai_chart,
                namespace="kai-scheduler",
                create_namespace=True,
                version=kai_version,
                values={
                    "scheduler": {
                        "placementStrategy": "binpack",
                        "additionalArgs": [
                            "--v=2"
                        ],
                        # KAI Scheduler must run on x86 nodes
                        "affinity": {
                            "nodeAffinity": {
                                "requiredDuringSchedulingIgnoredDuringExecution": {
                                    "nodeSelectorTerms": [{
                                        "matchExpressions": [{
                                            "key": "kubernetes.io/arch",
                                            "operator": "In",
                                            "values": ["amd64"]
                                        }]
                                    }]
                                }
                            }
                        }
                    },
                    "global": {
                        "gpuSharing": False,
                        "clusterAutoscaling": True,
                        "leaderElection": True
                    },
                    "podgrouper": {
                        "queueLabelKey": "kai.scheduler/queue",
                        # Pod grouper must run on x86 nodes
                        "affinity": {
                            "nodeAffinity": {
                                "requiredDuringSchedulingIgnoredDuringExecution": {
                                    "nodeSelectorTerms": [{
                                        "matchExpressions": [{
                                            "key": "kubernetes.io/arch",
                                            "operator": "In",
                                            "values": ["amd64"]
                                        }]
                                    }]
                                }
                            }
                        }
                    }
                },
                wait_for_jobs=True
            ),
            opts=pulumi.ResourceOptions(
                provider=self.k8s_provider,
                parent=self,
                depends_on=[self.cluster] if self.cluster else []
            )
        )

        return kai_scheduler

    def get_name(self) -> str:
        """Get the component name."""
        return self._name

    @property
    def gpu_operator_release(self) -> Optional[Release]:
        """Access to GPU Operator release for external integrations."""
        return self.gpu_operator

    @property
    def kai_scheduler_release(self) -> Optional[Release]:
        """Access to KAI Scheduler release for external integrations."""
        return self.kai_scheduler
