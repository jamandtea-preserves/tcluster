#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0

import pulumi
import pulumi_kubernetes as k8s
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs
from pulumi_kubernetes.core.v1 import Namespace
from typing import Optional, Dict, Any

class TclusterClusterMonitoring(pulumi.ComponentResource):
    """
    TCLUSTER Cluster Monitoring Component - Grafana Cloud monitoring for EKS clusters
    
    Based on proven patterns from an earlier cluster of ours, with 2025 best practices:
    - Helm Chart 3.x with modern features and improved cleanup
    - Enhanced GPU monitoring with DCGM auto-discovery via ServiceMonitors
    - ESC-managed credentials for security
    - OpenCost integration for cost tracking
    - OpenMetrics protocol support for better performance
    
    Dependencies:
    - Prometheus CRDs (ServiceMonitor, PrometheusRule, etc.) from tcluster-cluster-foundations
    """
    
    def __init__(self, name: str, args: Optional[Dict[str, Any]] = None, opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("jamandtea:tcluster:ClusterMonitoring", name, None, opts)
        
        args = args or {}
        
        # Required dependencies
        self.cluster = args.get("cluster")  # EKS cluster resource for dependency
        self.k8s_provider = args.get("provider")  # Kubernetes provider configured with cluster
        
        # Configuration
        self.cluster_name = args.get("cluster_name", "tcluster-cluster")
        self.namespace_name = args.get("namespace", "grafana")
        self.enable_gpu_monitoring = args.get("enable_gpu_monitoring", True)
        self.enable_cost_monitoring = args.get("enable_cost_monitoring", True)
        self.enable_local_prometheus = args.get("enable_local_prometheus", False)  # For KEDA scaling (disabled by default - requires cluster capacity)
        self.chart_version = args.get("chart_version", "3.8.1")
        self.prometheus_chart_version = args.get("prometheus_chart_version", "28.13.0")

        # Grafana Cloud configuration (from ESC environment)
        self.grafana_config = args.get("grafana_config", {})
        
        # Create monitoring namespace
        self.namespace = Namespace(
            f"{name}-namespace",
            metadata={
                "name": self.namespace_name,
                "labels": {
                    "name": self.namespace_name,
                    "app.kubernetes.io/name": "tcluster-cluster-monitoring",
                    "app.kubernetes.io/component": "monitoring"
                }
            },
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cluster] if self.cluster else []
            )
        )
        
        # Deploy k8s-monitoring Helm chart (CRDs provided by foundations component)
        self.helm_release = self._deploy_monitoring_chart(name)
        
        # Set up enhanced GPU monitoring if enabled
        if self.enable_gpu_monitoring:
            self.gpu_monitoring = self._setup_gpu_monitoring(name)

        # Stable service alias for Alloy OTLP receiver
        # The Helm chart generates a service name with a hash (e.g. grafana-k8s-monitoring-c2d34fbc-alloy-receiver)
        # that changes if the release is recreated. This stable service selects pods by label instead,
        # so external consumers (e.g. otel-ingest HTTPRoute) don't break.
        self.alloy_receiver_service = k8s.core.v1.Service(
            f"{name}-alloy-otlp-receiver",
            metadata={
                "name": "alloy-otlp-receiver",
                "namespace": self.namespace_name,
                "annotations": {
                    # Skip readiness wait — DaemonSet rolling updates can be slow
                    # and the Service selector works regardless
                    "pulumi.com/skipAwait": "true"
                },
                "labels": {
                    "app.kubernetes.io/name": "alloy-otlp-receiver",
                    "app.kubernetes.io/component": "receiver",
                    "app.kubernetes.io/part-of": "tcluster-cluster-monitoring"
                }
            },
            spec={
                "type": "ClusterIP",
                "selector": {
                    "app.kubernetes.io/name": "alloy-receiver"
                },
                "ports": [
                    {"name": "otlp-grpc", "port": 4317, "targetPort": 4317, "protocol": "TCP"},
                    {"name": "otlp-http", "port": 4318, "targetPort": 4318, "protocol": "TCP"},
                    {"name": "otlp-delta", "port": 4319, "targetPort": 4319, "protocol": "TCP"},
                    {"name": "otlp-bifrost", "port": 4320, "targetPort": 4320, "protocol": "TCP"},
                ]
            },
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.helm_release]
            )
        )

        # Deploy local Prometheus server for KEDA scaling triggers
        self.prometheus_release = None
        self.prometheus_service_url = None
        if self.enable_local_prometheus:
            self.prometheus_release = self._deploy_prometheus_server(name)
            self.prometheus_service_url = f"http://prometheus-server.{self.namespace_name}.svc:80"

        self.register_outputs({
            "namespace": self.namespace.metadata.apply(lambda m: m.name),
            "helm_release_name": self.helm_release.name,
            "monitoring_enabled": True,
            "gpu_monitoring_enabled": self.enable_gpu_monitoring,
            "local_prometheus_enabled": self.enable_local_prometheus,
            "prometheus_service_url": self.prometheus_service_url
        })
    
    def _deploy_monitoring_chart(self, name: str) -> Release:
        """Deploy Grafana k8s-monitoring Helm chart (depends on Prometheus CRDs from foundations)"""
        
        helm_values = self._build_helm_values()
        
        return Release(
            f"grafana-k8s-monitoring",
            k8s.helm.v3.ReleaseArgs(
                chart="k8s-monitoring",
                version=self.chart_version,
                namespace=self.namespace.metadata.apply(lambda m: m.name),
                repository_opts=RepositoryOptsArgs(
                    repo="https://grafana.github.io/helm-charts"
                ),
                values=helm_values,
                wait_for_jobs=True,
                timeout=900,  # 15 minutes timeout for Helm operations
                create_namespace=False,  # Namespace created separately
                # Cleanup configuration to avoid stuck Alloy resources
                cleanup_on_fail=True,
                atomic=True  # Rollback on failure and clean up properly
            ),
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.cluster, self.namespace] if self.cluster else [self.namespace]
            )
        )
    
    
    def _build_helm_values(self) -> Dict[str, Any]:
        """Build Helm chart values using modern Grafana Cloud v3.x format with v2.x compatibility"""
        
        values = {
            "cluster": {
                "name": self.cluster_name
            },
            
            # Global settings (v3.x enhancements)
            "global": {
                "scrapeInterval": "30s",  # Faster than default 60s for GPU metrics
                "scrapeProtocols": ["OpenMetricsText1.0.0", "OpenMetricsText0.0.1", "PrometheusText0.0.4"],
                "scrapeClassicHistograms": False,  # Prefer native histograms
                "maxCacheSize": 150000,  # Increased for GPU-heavy clusters
                # Cleanup settings for sub-charts
                "deleteSubchartsOnUninstall": True,  # Ensure sub-charts are deleted
                "cleanupOnFail": True  # Clean up resources on failure
            },
            
            # Destinations configuration
            "destinations": self._build_destinations(),
            
            # Cluster metrics (replaces old metrics section)
            "clusterMetrics": {
                "enabled": True,
                "opencost": {
                    "enabled": self.enable_cost_monitoring,
                    "metricsSource": "grafana-cloud-metrics",
                    "opencost": {
                        "exporter": {
                            "defaultClusterId": self.cluster_name
                        },
                        "prometheus": {
                            "external": {
                                "url": self.grafana_config.get("prometheus_url", "").replace("/api/prom/push", "/api/prom")
                            }
                        }
                    }
                },
                "kepler": {
                    "enabled": self.enable_gpu_monitoring,  # Energy monitoring for GPU nodes
                    # Run Kepler only on x86 nodes - eBPF probes work best on x86 and
                    # energy monitoring is primarily relevant for GPU workloads.
                    # Must tolerate GPU node taints so it runs on every GPU node:
                    #   - nvidia.com/gpu: carried by all GPU node groups (spot + CB)
                    #   - preemptible:    carried only by spot GPU node groups
                    # Without the nvidia.com/gpu toleration Kepler wouldn't land on the
                    # capacity-block p4d/p5 nodes, which is where the energy data matters
                    # most (reserved spend on the longest-running GPUs).
                    "nodeSelector": {
                        "kubernetes.io/arch": "amd64"
                    },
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
            },
            
            # Cluster events (replaces old logs.cluster_events)
            "clusterEvents": {
                "enabled": True
            },
            
            # Pod logs (replaces old logs.pod_logs)
            "podLogs": {
                "enabled": True
            },
            
            # Application observability (replaces old receivers)
            "applicationObservability": {
                "enabled": True,
                "receivers": {
                    "otlp": {
                        "grpc": {
                            "enabled": True,
                            "port": 4317
                        },
                        "http": {
                            "enabled": True,
                            "port": 4318
                        }
                    },
                    "zipkin": {
                        "enabled": True,
                        "port": 9411
                    }
                },
                "logs": {
                    "transforms": {
                        # Default: ["cluster", "namespace", "job", "pod"]
                        # Add service_name so OTLP service.name is promoted to a
                        # Loki stream label (enables Logs Drilldown service filtering)
                        "labels": ["cluster", "namespace", "job", "pod", "service_name"]
                    }
                }
            },
            
            # Modern Alloy component configurations
            **self._build_alloy_configs(),
            
            # Alloy Operator configuration with proper cleanup for destroy operations
            "alloy-operator": {
                "deploy": True,  # Deploy the Alloy Operator (manages Alloy instance lifecycle)
                "waitForAlloyRemoval": {
                    # CRITICAL: Enables pre-delete hook to clean up Alloy finalizers before uninstall
                    # This prevents the common destroy hanging issue with Alloy resources
                    "enabled": True,
                    "image": {
                        "registry": "ghcr.io",
                        "repository": "grafana/helm-chart-toolbox-kubectl",
                        "tag": "0.1.1",
                        "pullPolicy": "IfNotPresent"
                    },
                    "tolerations": [],
                    "nodeSelector": {
                        "kubernetes.io/os": "linux"
                    }
                }
            },
            
            # Prometheus Operator Objects for DCGM metrics collection with internal CRD management
            "prometheusOperatorObjects": self._build_prometheus_operator_objects() if self.enable_gpu_monitoring else {}
        }
        
        return values
    
    def _build_prometheus_operator_objects(self) -> Dict[str, Any]:
        """Build Prometheus Operator Objects configuration with networking and GPU monitoring"""
        
        # Namespaces with ServiceMonitors that Alloy should discover and scrape
        monitored_namespaces = [
            "gpu-operator",           # GPU metrics (DCGM, device plugin)
            "cert-manager",           # Certificate management metrics
            "envoy-gateway-system",   # L7 gateway metrics
            "kai-scheduler",          # KAI scheduler queue/preemption metrics
            "kube-system",            # External DNS, AWS Load Balancer Controller
            "kserve",                 # Inference engine metrics (SGLang, vLLM)
            # Add application namespaces whose ServiceMonitors should be scraped
        ]

        return {
            "enabled": True,  # MUST be enabled at top level for ServiceMonitor discovery to work
            "destinations": [],  # Use default destinations
            "collector": "alloy-metrics",  # Use the metrics collector

            # CRDs provided by tcluster-cluster-foundations component (in core stack)
            "crds": {
                "deploy": False  # CRDs managed externally by foundations component
            },

            "serviceMonitors": {
                "enabled": True,
                "namespaces": monitored_namespaces,
                "scrapeInterval": "30s",
                # Discover all ServiceMonitors in the monitored namespaces.
                # Namespace scoping provides sufficient filtering — no label
                # selector needed. This allows inference-metrics ServiceMonitors
                # (in kserve) alongside platform ServiceMonitors.
            }
        }
    
    def _build_destinations(self) -> list:
        """Build destinations configuration for modern Grafana Cloud v2.x format"""
        
        return [
            {
                "name": "grafana-cloud-metrics",
                "type": "prometheus",
                "url": self.grafana_config.get("prometheus_url", ""),
                "auth": {
                    "type": "basic",
                    "username": self.grafana_config.get("prometheus_username", ""),
                    "password": self.grafana_config.get("prometheus_password", "")
                }
            },
            {
                "name": "grafana-cloud-logs",
                "type": "loki",
                "url": self.grafana_config.get("loki_url", ""),
                "auth": {
                    "type": "basic",
                    "username": self.grafana_config.get("loki_username", ""),
                    "password": self.grafana_config.get("loki_password", "")
                }
            },
            {
                "name": "grafana-cloud-otlp-endpoint",
                "type": "otlp",
                "url": self.grafana_config.get("tempo_url", "").replace("/api/traces", "/otlp"),
                "protocol": "http",
                "auth": {
                    "type": "basic",
                    "username": self.grafana_config.get("tempo_username", ""),
                    "password": self.grafana_config.get("tempo_password", "")
                },
                "metrics": {"enabled": True},
                "logs": {"enabled": True},
                "traces": {"enabled": True}
            }
        ]
    
    def _build_destinations_map(self) -> Dict[str, Any]:
        """Build destinationsMap configuration for v3.x - alternative to destinations list"""
        
        # Convert destinations list to map format for better organization
        destinations_list = self._build_destinations()
        destinations_map = {}
        
        for dest in destinations_list:
            destinations_map[dest["name"]] = {
                "type": dest["type"],
                "url": dest["url"],
                "auth": dest["auth"]
            }
            
            # Add additional fields if present
            if "protocol" in dest:
                destinations_map[dest["name"]]["protocol"] = dest["protocol"]
            if "metrics" in dest:
                destinations_map[dest["name"]]["metrics"] = dest["metrics"]
            if "logs" in dest:
                destinations_map[dest["name"]]["logs"] = dest["logs"] 
            if "traces" in dest:
                destinations_map[dest["name"]]["traces"] = dest["traces"]
        
        return destinations_map
    
    def _build_alloy_configs(self) -> Dict[str, Any]:
        """Build modern Alloy component configurations"""
        
        # Common environment variables for all Alloy components
        common_env = [
            {"name": "CLUSTER_NAME", "value": self.cluster_name},
            {
                "name": "NAMESPACE",
                "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}}
            },
            {
                "name": "POD_NAME", 
                "valueFrom": {"fieldRef": {"fieldPath": "metadata.name"}}
            }
        ]
        
        # ARM64 affinity preference for cost optimization
        arm64_affinity = {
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

        return {
            "alloy-metrics": {
                "enabled": True,
                "alloy": {
                    "extraEnv": common_env
                },
                "controller": {
                    "affinity": arm64_affinity
                }
            },
            "alloy-singleton": {
                "enabled": True,
                "alloy": {
                    "extraEnv": common_env
                },
                "controller": {
                    "affinity": arm64_affinity
                }
            },
            "alloy-logs": {
                "enabled": True,
                # alloy-logs is a DaemonSet - runs on all nodes for log collection
                "alloy": {
                    "extraEnv": common_env + [
                        {
                            "name": "NODE_NAME",
                            "valueFrom": {"fieldRef": {"fieldPath": "spec.nodeName"}}
                        }
                    ]
                }
            },
            "alloy-receiver": {
                "enabled": True,
                # Extra OTLP receiver on port 4319 that converts DELTA→CUMULATIVE
                # temporality before forwarding metrics to Grafana Cloud.
                # Grafana Cloud requires CUMULATIVE; some emitters hardcode DELTA for
                # OTEL histogram metrics. Services needing this conversion should send
                # to port 4319 instead of 4318. Historical: added for a gateway this
                # release no longer ships (docs/rca/2026-03-06-litellm-otel-traces-missing.md).
                "extraConfig": """
                    // Drop high-cardinality labels that the removed gateway added to OTEL metrics.
                    // These contain per-request JSON blobs, HTTP headers, and API key hashes
                    // that create unbounded series and break Grafana Drilldown/dashboards.
                    otelcol.processor.transform "drop_high_cardinality" {
                        error_mode = "ignore"
                        metric_statements {
                            context    = "datapoint"
                            statements = [
                                `delete_key(attributes, "hidden_params")`,
                                `delete_key(attributes, "metadata.requester_metadata")`,
                                `delete_key(attributes, "metadata.applied_guardrails")`,
                                `delete_key(attributes, "metadata.requester_ip_address")`,
                                `delete_key(attributes, "metadata.user_api_key_hash")`,
                                `delete_key(attributes, "metadata.user_api_key_user_id")`,
                                `delete_key(attributes, "metadata.user_api_key_team_id")`,
                                `delete_key(attributes, "metadata.user_api_key_alias")`,
                                `delete_key(attributes, "metadata.user_api_key_org_id")`,
                                `delete_key(attributes, "metadata.user_api_key_team_alias")`,
                                `delete_key(attributes, "metadata.user_api_key_user_email")`,
                                `delete_key(attributes, "metadata.spend_logs_metadata")`,
                                `delete_key(attributes, "metadata.user_api_key_end_user_id")`,
                                `delete_key(attributes, "metadata.prompt_management_metadata")`,
                                `delete_key(attributes, "metadata.mcp_tool_call_metadata")`,
                                `delete_key(attributes, "metadata.vector_store_request_metadata")`,
                            ]
                        }
                        output {
                            metrics = [otelcol.processor.deltatocumulative.default.input]
                        }
                    }

                    otelcol.processor.deltatocumulative "default" {
                        max_stale = "5m"
                        output {
                            metrics = [otelcol.exporter.otlphttp.grafana_cloud_otlp_endpoint.input]
                        }
                    }

                    otelcol.receiver.otlp "delta_converter" {
                        http {
                            endpoint = "0.0.0.0:4319"
                        }
                        output {
                            metrics = [otelcol.processor.transform.drop_high_cardinality.input]
                            traces  = [otelcol.exporter.otlphttp.grafana_cloud_otlp_endpoint.input]
                            logs    = [otelcol.exporter.otlphttp.grafana_cloud_otlp_endpoint.input]
                        }
                    }

                    // Bifrost-specific OTLP receiver on port 4320.
                    // Normalizes Bifrost duration histogram names to OTel GenAI semconv
                    // so the unified GenAI Overview dashboard can query by semconv name.
                    // Original bifrost_* names remain available via
                    // Prometheus scrape on :8080. See design doc 011.
                    otelcol.processor.transform "bifrost_normalize" {
                        error_mode = "ignore"

                        // Rename duration histograms to OTel GenAI semconv names.
                        // Only histograms are renamed (type matches spec). Token counters
                        // stay as bifrost_* (spec requires Histogram for token.usage).
                        metric_statements {
                            context = "metric"
                            statements = [
                                `set(name, "gen_ai_client_operation_duration_seconds") where name == "bifrost_upstream_latency_seconds"`,
                                `set(name, "gen_ai_server_time_to_first_token_seconds") where name == "bifrost_stream_first_token_latency_seconds"`,
                                `set(name, "gen_ai_server_time_per_output_token_seconds") where name == "bifrost_stream_inter_token_latency_seconds"`,
                            ]
                        }

                        // Rename Bifrost labels to match GenAI semconv attributes.
                        metric_statements {
                            context = "datapoint"
                            statements = [
                                `set(attributes["gen_ai_request_model"], attributes["model"]) where attributes["model"] != nil`,
                                `delete_key(attributes, "model") where attributes["gen_ai_request_model"] != nil`,
                                `set(attributes["gen_ai_provider_name"], attributes["provider"]) where attributes["provider"] != nil`,
                                `delete_key(attributes, "provider") where attributes["gen_ai_provider_name"] != nil`,
                            ]
                        }

                        output {
                            metrics = [otelcol.exporter.otlphttp.grafana_cloud_otlp_endpoint.input]
                        }
                    }

                    otelcol.receiver.otlp "bifrost" {
                        http {
                            endpoint = "0.0.0.0:4320"
                        }
                        output {
                            metrics = [otelcol.processor.transform.bifrost_normalize.input]
                            traces  = [otelcol.exporter.otlphttp.grafana_cloud_otlp_endpoint.input]
                            logs    = [otelcol.exporter.otlphttp.grafana_cloud_otlp_endpoint.input]
                        }
                    }
                """,
                "alloy": {
                    # deltatocumulative requires experimental stability level
                    "stabilityLevel": "experimental",
                    "extraPorts": [
                        {"name": "otlp-grpc", "port": 4317, "targetPort": 4317, "protocol": "TCP"},
                        {"name": "otlp-http", "port": 4318, "targetPort": 4318, "protocol": "TCP"},
                        {"name": "otlp-delta", "port": 4319, "targetPort": 4319, "protocol": "TCP"},
                        {"name": "otlp-bifrost", "port": 4320, "targetPort": 4320, "protocol": "TCP"},
                        {"name": "zipkin", "port": 9411, "targetPort": 9411, "protocol": "TCP"}
                    ],
                    "extraEnv": common_env + [
                        {
                            "name": "NODE_NAME",
                            "valueFrom": {"fieldRef": {"fieldPath": "spec.nodeName"}}
                        }
                    ]
                },
                "controller": {
                    "affinity": arm64_affinity
                }
            }
        }
    
    def _setup_gpu_monitoring(self, name: str):
        """
        Enhanced GPU monitoring setup with auto-discovery
        Improvement over our earlier manual DaemonSet patching
        """

        # For now, return a placeholder - GPU monitoring will be handled
        # by the NVIDIA operator deployment with proper annotations
        # This is where we would add GPU node discovery and annotation logic

        gpu_config = {
            "dcgm_annotations": {
                "k8s.grafana.com/scrape": "true",
                "k8s.grafana.com/job": "dcgm-exporter",
                "k8s.grafana.com/metrics.path": "/metrics",
                "k8s.grafana.com/metrics.portNumber": "9400"
            },
            "enabled": self.enable_gpu_monitoring
        }

        # TODO: Implement GPU node discovery and automatic annotation
        # This will be an enhancement over that earlier approach

        return gpu_config

    def _deploy_prometheus_server(self, name: str) -> Release:
        """
        Deploy local Prometheus server for in-cluster metric queries.

        This enables KEDA and other components to query metrics locally without
        needing access to Grafana Cloud. The server is configured for minimal
        resource usage since it's primarily used for scaling triggers.
        """

        prometheus_values = {
            # Alertmanager disabled - alerts go through Grafana Cloud
            "alertmanager": {
                "enabled": False
            },
            # Kube-state-metrics disabled - already deployed by k8s-monitoring
            "kube-state-metrics": {
                "enabled": False
            },
            # Prometheus-node-exporter disabled - already deployed by k8s-monitoring
            "prometheus-node-exporter": {
                "enabled": False
            },
            # Prometheus pushgateway disabled - not needed
            "prometheus-pushgateway": {
                "enabled": False
            },
            # Server configuration - minimal resources for constrained cluster
            # No persistent volume - Prometheus is only used for KEDA queries,
            # long-term metrics are stored in Grafana Cloud
            "server": {
                "persistentVolume": {
                    "enabled": False
                },
                "retention": "2h",  # Very short retention - just for KEDA scale triggers
                "resources": {
                    "requests": {
                        "cpu": "100m",
                        "memory": "512Mi"
                    },
                    "limits": {
                        "cpu": "500m",
                        "memory": "1Gi"  # Needs headroom for WAL replay
                    }
                },
                # Startup probe gives Prometheus time to replay WAL segments
                # before liveness probe kicks in. Without this, the liveness
                # probe kills Prometheus during WAL replay, creating a death
                # spiral where each restart adds more WAL segments.
                "startupProbe": {
                    "enabled": True,
                    "httpGet": {
                        "path": "/-/ready",
                        "port": 9090
                    },
                    "initialDelaySeconds": 10,
                    "periodSeconds": 10,
                    "failureThreshold": 30,  # 10 + (30 * 10) = 5 min max startup
                },
                "global": {
                    "scrape_interval": "30s",
                    "evaluation_interval": "30s"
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
            # ConfigMap reload sidecar
            "configmapReload": {
                "prometheus": {
                    "enabled": True
                }
            },
            # Scrape configs for inference workloads
            "serverFiles": {
                "prometheus.yml": {
                    "scrape_configs": [
                        # Scrape inference services (SGLang, vLLM) for KEDA scaling
                        {
                            "job_name": "inference-services",
                            "kubernetes_sd_configs": [
                                {
                                    "role": "pod",
                                    "namespaces": {
                                        "names": []  # All namespaces
                                    }
                                }
                            ],
                            "relabel_configs": [
                                # Only scrape pods with gpu-workload label
                                {
                                    "source_labels": ["__meta_kubernetes_pod_label_tcluster_jamandtea_net_gpu_workload"],
                                    "action": "keep",
                                    "regex": "true"
                                },
                                # Combine pod IP with metrics port from annotation
                                {
                                    "source_labels": ["__meta_kubernetes_pod_ip", "__meta_kubernetes_pod_annotation_prometheus_io_port"],
                                    "action": "replace",
                                    "target_label": "__address__",
                                    "regex": "(.+);(\\d+)",
                                    "replacement": "${1}:${2}"
                                },
                                # Set namespace label
                                {
                                    "source_labels": ["__meta_kubernetes_namespace"],
                                    "action": "replace",
                                    "target_label": "namespace"
                                },
                                # Set pod label
                                {
                                    "source_labels": ["__meta_kubernetes_pod_name"],
                                    "action": "replace",
                                    "target_label": "pod"
                                },
                                # Set service label from app label
                                {
                                    "source_labels": ["__meta_kubernetes_pod_label_app"],
                                    "action": "replace",
                                    "target_label": "service"
                                }
                            ]
                        }
                    ]
                }
            }
        }

        return Release(
            "prometheus-server",
            k8s.helm.v3.ReleaseArgs(
                chart="prometheus",
                version=self.prometheus_chart_version,
                namespace=self.namespace.metadata.apply(lambda m: m.name),
                repository_opts=RepositoryOptsArgs(
                    repo="https://prometheus-community.github.io/helm-charts"
                ),
                values=prometheus_values,
                wait_for_jobs=True,
                timeout=600,
                create_namespace=False,
                cleanup_on_fail=True,
                atomic=True
            ),
            opts=pulumi.ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.namespace, self.helm_release]
            )
        )
