#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
tcluster Cluster Foundations Component

Provides fundamental cluster resources and CRDs that serve as building blocks
for platform services. This component ensures core observability and policy
infrastructure is available before higher-level services deploy.

Architecture:
- Prometheus Operator CRDs (ServiceMonitor, PrometheusRule, etc.) for observability
- Future: Kyverno for policy enforcement
- Future: Gateway API CRDs, external-secrets CRDs, etc.

Deployed as part of tcluster-cluster-core to ensure availability before platform services.
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs


class TclusterClusterFoundations(ComponentResource):
    """
    tcluster Cluster Foundations Component

    Manages fundamental cluster resources that other components depend on:
    - Prometheus Operator CRDs (required for ServiceMonitor, PrometheusRule, etc.)
    - Future: Kyverno policy engine
    - Future: Other foundational CRDs and cluster-wide policies

    This component ensures these foundational resources are available in the core
    cluster before platform services that depend on them are deployed.
    """

    def __init__(self,
                 name: str,
                 args: Optional[Dict[str, Any]] = None,
                 opts: Optional[ResourceOptions] = None):
        """
        Initialize the tcluster Cluster Foundations component.

        Args:
            name: The name of this component instance
            args: Component configuration arguments
            opts: Pulumi resource options
        """

        super().__init__("tcluster:foundations:TclusterClusterFoundations", name, None, opts)

        args = args or {}

        # Component configuration
        self.k8s_provider = args.get("k8s_provider")
        self.prometheus_crds_version = args.get("prometheus_crds_version", "27.0.0")
        self.prometheus_crds_enabled = args.get("prometheus_crds_enabled", True)

        # Future configuration options
        self.kyverno_enabled = args.get("kyverno_enabled", False)

        # Deploy foundational resources
        self.prometheus_crds = None
        self.prometheus_crds_ready = Output.from_input(False)

        if self.prometheus_crds_enabled:
            self.prometheus_crds = self._deploy_prometheus_crds()
            self.prometheus_crds_ready = Output.from_input(True)

        # Future: Kyverno deployment
        if self.kyverno_enabled:
            pass

        # Register component outputs
        self.register_outputs({
            "prometheus_crds_ready": self.prometheus_crds_ready,
            "prometheus_crds_version": Output.from_input(self.prometheus_crds_version),
            "kyverno_enabled": Output.from_input(self.kyverno_enabled),
        })

    def _deploy_prometheus_crds(self) -> Release:
        """
        Deploy Prometheus Operator CRDs required for observability.

        These CRDs enable ServiceMonitor, PrometheusRule, and other observability
        resources used by platform services for metrics collection.

        Returns:
            Helm release for prometheus-operator-crds
        """

        return Release(
            "prometheus-operator-crds",
            k8s.helm.v3.ReleaseArgs(
                chart="prometheus-operator-crds",
                version=self.prometheus_crds_version,
                namespace="kube-system",
                repository_opts=RepositoryOptsArgs(
                    repo="https://prometheus-community.github.io/helm-charts"
                ),
                values={},
                wait_for_jobs=True,
                timeout=300,
                create_namespace=False,
                cleanup_on_fail=True,
                atomic=True
            ),
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider
            )
        )
