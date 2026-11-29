#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster KServe Component

Manages KServe (Kubernetes Inference Serving) for providing a standardized
inference serving platform in TCLUSTER clusters.

KServe provides:
- InferenceService CRD for declarative model deployment
- Stable endpoints that persist even at zero replicas
- ServingRuntime templates for reusable inference configurations
- Integration with KEDA for scale-to-zero

This component deploys KServe in Standard mode (no Knative), using native
Kubernetes Deployments with KEDA for autoscaling.
"""

import json
import os
from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions
import pulumi_kubernetes as k8s

# Path to pre-built KServe manifests (relative to this file's directory)
# Built from: kustomize build config/overlays/standalone/kserve
KSERVE_MANIFESTS_PATH = os.path.join(
    os.path.dirname(__file__),
    "..", "..", "..",  # Up to tcluster root
    "gitops", "platform", "kserve", "kserve-standalone.yaml"
)


class TclusterClusterKserve(ComponentResource):
    """
    TCLUSTER Cluster KServe Component

    Deploys KServe for Kubernetes-native inference serving, primarily used for:
    - Stable inference endpoints (persist at zero replicas)
    - InferenceService abstraction over raw Deployments
    - ServingRuntime templates for inference engines (SGLang, vLLM)
    - Integration with existing KEDA for scale-to-zero

    Features:
    - Standard deployment mode (no Knative dependency)
    - ARM64 affinity for cost optimization
    - Configurable ingress domain
    - KEDA integration for autoscaling
    """

    def __init__(self,
                 name: str,
                 args: Optional[Dict[str, Any]] = None,
                 opts: Optional[ResourceOptions] = None):
        """
        Initialize the TCLUSTER Cluster KServe component.

        Args:
            name: The name of this component instance
            args: Component configuration arguments
                - k8s_provider: Kubernetes provider for the cluster
                - version: KServe version (default: v0.17.0)
                - namespace: Namespace for KServe deployment (default: kserve)
                - ingress_domain: Domain for inference endpoints
            opts: Pulumi resource options
        """

        super().__init__("tcluster-cluster:kserve:TclusterClusterKserve", name, None, opts)

        args = args or {}

        # Component configuration
        self.k8s_provider = args.get("k8s_provider")
        self.version = args.get("version", "v0.17.0")
        self.namespace_name = args.get("namespace", "kserve")
        self.ingress_domain = args.get("ingress_domain", "example.com")

        # Create namespace explicitly first to avoid race conditions
        # The ConfigFile's namespace resource will adopt this existing namespace
        self.namespace = self._create_namespace()

        # Deploy KServe from pre-built manifests
        # The manifests include CRDs, controller, webhooks, etc.
        # ConfigMap configuration is done via transformation to avoid SSA conflicts
        self.kserve_resources = self._deploy_kserve()

        # Export component outputs
        self.register_outputs({
            "namespace": self.namespace_name,
            "version": self.version,
            "ingress_domain": self.ingress_domain
        })

    def _create_namespace(self) -> k8s.core.v1.Namespace:
        """
        Create the KServe namespace explicitly.

        This ensures the namespace exists before other resources are created,
        avoiding race conditions with ConfigFile resources.

        Returns:
            Namespace resource
        """
        return k8s.core.v1.Namespace(
            f"kserve-namespace",
            metadata=k8s.meta.v1.ObjectMetaArgs(
                name=self.namespace_name,
                labels={
                    "app.kubernetes.io/name": "kserve",
                    "app.kubernetes.io/component": "inference-serving"
                }
            ),
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider
            )
        )

    def _deploy_kserve(self) -> k8s.yaml.ConfigFile:
        """
        Deploy KServe from pre-built standalone manifests.

        The manifests are built from kustomize using the standalone/kserve
        overlay which includes:
        - Namespace (will be skipped since we create it explicitly)
        - CRDs (InferenceService, ServingRuntime, ClusterServingRuntime, etc.)
        - Controller deployment and webhook
        - RBAC (ClusterRoles, ServiceAccounts)
        - ConfigMaps

        Returns:
            ConfigFile resource for all KServe resources
        """
        manifest_path = os.path.abspath(KSERVE_MANIFESTS_PATH)

        # Transform to skip namespace, configure Standard mode, and add ARM64 affinity
        def transform_kserve_resources(obj, opts):
            # Skip namespace since we create it explicitly
            if obj.get("kind") == "Namespace" and obj.get("metadata", {}).get("name") == self.namespace_name:
                return None

            # Configure inferenceservice-config for Standard mode
            if (obj.get("kind") == "ConfigMap" and
                obj.get("metadata", {}).get("name") == "inferenceservice-config"):
                data = obj.get("data", {})
                # Set default deployment mode to Standard (no Knative)
                data["deploy"] = json.dumps({
                    "defaultDeploymentMode": "Standard"
                })
                # Configure ingress settings (must include required fields even when disabled)
                data["ingress"] = json.dumps({
                    "enableGatewayApi": False,
                    "ingressGateway": "unused/unused",  # Required field even when disabled
                    "kserveIngressGateway": "unused/unused",  # Required field
                    "localGateway": "unused/unused",  # Required field
                    "localGatewayService": "unused.unused.svc.cluster.local",  # Required field
                    "ingressDomain": self.ingress_domain,
                    "ingressClassName": "unused",  # Required field
                    "domainTemplate": "{{ .Name }}-{{ .Namespace }}.{{ .IngressDomain }}",
                    "urlScheme": "http",
                    "disableIstioVirtualHost": True,
                    "disableIngressCreation": True  # We use Tailscale/HTTPRoute
                })
                obj["data"] = data

            # Add ARM64 affinity to kserve-controller-manager deployment
            if (obj.get("kind") == "Deployment" and
                obj.get("metadata", {}).get("name") == "kserve-controller-manager"):
                spec = obj.get("spec", {})
                template = spec.get("template", {})
                pod_spec = template.get("spec", {})

                # Add node affinity for ARM64
                pod_spec["affinity"] = {
                    "nodeAffinity": {
                        "preferredDuringSchedulingIgnoredDuringExecution": [
                            {
                                "weight": 100,
                                "preference": {
                                    "matchExpressions": [
                                        {
                                            "key": "kubernetes.io/arch",
                                            "operator": "In",
                                            "values": ["arm64"]
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                }

            return obj

        return k8s.yaml.ConfigFile(
            f"kserve-standalone",
            file=manifest_path,
            transformations=[transform_kserve_resources],
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.namespace]
            )
        )


