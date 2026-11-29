# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster Platform - Networking and Monitoring Services

Deploys networking (ALB, cert-manager, external-dns, Envoy Gateway) and
monitoring (Grafana Cloud integration) services to an existing TCLUSTER cluster.

Depends on: tcluster-cluster-core stack for cluster infrastructure.
"""

import pulumi
import pulumi_kubernetes as k8s
import sys
import os

# Add component paths for direct import
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-monitoring'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-networking'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-tailnet-services'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-secrets'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-workload-irsa'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-keda'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-kserve'))
sys.path.append(os.path.join(os.path.dirname(__file__), '..', 'components', 'tcluster-cluster-workflows'))

from tcluster_cluster_monitoring import TclusterClusterMonitoring
from tcluster_cluster_networking import TclusterClusterNetworking
from tcluster_cluster_tailnet_services import TclusterClusterTailnetServices
from tcluster_cluster_secrets import TclusterClusterSecrets
from tcluster_cluster_workload_irsa import TclusterClusterWorkloadIRSA, BEDROCK_INVOKE_POLICY, s3_write_policy, s3_readwrite_policy
from tcluster_cluster_keda import TclusterClusterKeda
from tcluster_cluster_kserve import TclusterClusterKserve
from tcluster_cluster_workflows import TclusterClusterWorkflows

# TclusterClusterDelivery is not ported yet - delivery component disabled in config

def main():
    # Get configuration
    config = pulumi.Config()
    
    # Reference the tcluster-cluster-core stack (must be explicitly configured)
    core_stack_name = config.require("core_stack")
    core_stack = pulumi.StackReference(core_stack_name)
    
    # Get cluster infrastructure from core stack
    cluster_name = core_stack.get_output("cluster_name")
    kubeconfig = core_stack.get_output("kubeconfig")
    oidc_provider_arn = core_stack.get_output("oidc_provider_arn")
    
    # Reference the tcluster-cloud-core stack for shared DNS infrastructure (must be explicitly configured)
    cloud_core_stack_name = config.require("cloud_core_stack")
    cloud_core_stack = pulumi.StackReference(cloud_core_stack_name)
    
    # Get shared cloud resources
    root_domain = cloud_core_stack.get_output("domain")  # "example.com"
    parent_domain_zone_id = cloud_core_stack.get_output("domain_zone_id")
    artifacts_bucket_name = cloud_core_stack.get_output("artifacts_bucket_name")
    
    # Get platform configuration
    monitoring_config = config.get_object("monitoring") or {"enabled": True}
    networking_config = config.get_object("networking") or {"enabled": True}
    delivery_config = config.get_object("delivery") or {"enabled": False}
    secrets_config = config.get_object("secrets") or {"enabled": True}
    workload_irsa_config = config.get_object("workload_irsa") or {"enabled": True}
    keda_config = config.get_object("keda") or {"enabled": True}
    kserve_config = config.get_object("kserve") or {"enabled": True}
    workflows_config = config.get_object("workflows") or {"enabled": True}
    environment = config.require("environment")  # Environment must be explicitly configured
    
    # Create Kubernetes provider using cluster kubeconfig
    k8s_provider = k8s.Provider(
        "tcluster-cluster-k8s-provider",
        kubeconfig=kubeconfig,
        opts=pulumi.ResourceOptions(
            depends_on=[]  # Will be provided by core stack reference
        )
    )
    
    # Grafana Cloud configuration (from ESC environment)
    # ESC provides these in pulumiConfig section
    grafana_config = {
        "prometheus_url": config.get("grafana_prometheus_url"),
        "prometheus_username": config.get("grafana_prometheus_username"), 
        "prometheus_password": config.get("grafana_prometheus_password"),
        "loki_url": config.get("grafana_loki_url"),
        "loki_username": config.get("grafana_loki_username"),
        "loki_password": config.get("grafana_loki_password"),
        "tempo_url": config.get("grafana_tempo_url"),
        "tempo_username": config.get("grafana_tempo_username"),
        "tempo_password": config.get("grafana_tempo_password")
    }
    
    # Deploy monitoring first (creates Prometheus CRDs)
    # NOTE: Destroy order is reverse of creation order (networking → monitoring)
    # This ensures ServiceMonitors are deleted before monitoring namespace
    monitoring = None
    if monitoring_config.get("enabled", True):
        monitoring = TclusterClusterMonitoring(
            "tcluster-platform-monitoring",
            {
                "cluster": None,  # Not needed for platform-only deployment
                "provider": k8s_provider,
                "cluster_name": cluster_name,
                "oidc_provider_arn": oidc_provider_arn,
                "grafana_config": grafana_config,
                "enable_gpu_monitoring": monitoring_config.get("enable_gpu_monitoring", False),
                "enable_cost_monitoring": monitoring_config.get("enable_cost_monitoring", False),
                "enable_local_prometheus": monitoring_config.get("enable_local_prometheus", False),
                "chart_version": monitoring_config.get("chart_version", "^2")
            }
        )
    
    # Deploy networking with dependsOn monitoring for ServiceMonitor CRDs
    networking = None
    if networking_config.get("enabled", True):
        networking_opts = pulumi.ResourceOptions()
        if monitoring:
            # Ensure monitoring CRDs are available before creating ServiceMonitors
            networking_opts = pulumi.ResourceOptions(depends_on=[monitoring])
            
        # Get VPC ID from core stack for networking component
        vpc_id = core_stack.get_output("vpc_id")
        
        networking = TclusterClusterNetworking(
            "tcluster-platform-networking", 
            {
                "k8s_provider": k8s_provider,
                "cluster_name": cluster_name,
                "oidc_provider_arn": oidc_provider_arn,
                "vpc_id": vpc_id,
                "cluster_domain": pulumi.Output.concat(environment, ".", root_domain),  # e.g., "dev.example.com"
                "environment": environment,
                "parent_domain_zone_id": parent_domain_zone_id,
                "ssl_email": networking_config.get("ssl_email", "admin@example.com"),
                "envoy_gateway_enabled": networking_config.get("envoy_gateway_enabled", True),
                "alb_controller_enabled": networking_config.get("alb_controller_enabled", True), 
                "cert_manager_enabled": networking_config.get("cert_manager_enabled", True),
                "external_dns_enabled": networking_config.get("external_dns_enabled", True),
                "tailscale_enabled": networking_config.get("tailscale_enabled", True),
                "tailscale_oauth_client_id": config.get("tailscale_oauthClientId"),
                "tailscale_oauth_client_secret": config.get_secret("tailscale_oauthClientSecret"),
                "tailscale_config": networking_config.get("tailscale", {})
            },
            opts=networking_opts
        )
    
    # Deploy Tailnet services (exposes foundational services to Tailscale network)
    tailnet_services = None
    # if networking and networking_config.get("tailscale_enabled", True):
    if False:
        tailnet_opts = pulumi.ResourceOptions(depends_on=[networking])
        
        tailnet_services = TclusterClusterTailnetServices(
            "tcluster-platform-tailnet-services",
            {
                "k8s_provider": k8s_provider,
                "environment": environment,
                "cluster_name": cluster_name,
                "tailnet_domain": config.get("tailnet", "example.ts.net")
            },
            opts=tailnet_opts
        )
    
    # Deploy External Secrets Operator for secure secret management
    secrets = None
    if secrets_config.get("enabled", True):
        # Build dependencies list for secrets
        secrets_dependencies = []
        if monitoring:
            secrets_dependencies.append(monitoring)
        if networking:
            # Ensure ALB controller webhook is ready before ESO deployment
            secrets_dependencies.append(networking)

        secrets_opts = pulumi.ResourceOptions(depends_on=secrets_dependencies) if secrets_dependencies else pulumi.ResourceOptions()
        
        secrets = TclusterClusterSecrets(
            "tcluster-platform-secrets",
            {
                "k8s_provider": k8s_provider,
                "pulumi_organization": pulumi.get_organization(),
                "pulumi_access_token": config.get_secret("pulumi_access_token"),
                "environment": environment,
                "chart_version": secrets_config.get("chart_version", "2.0.1"),
                "namespace": secrets_config.get("namespace", "external-secrets"),
                "secret_stores": secrets_config.get("secret_stores", [
                    {
                        "name": "esc-default-secrets",
                        "project": secrets_config.get("project", "secrets"),
                        "environment": secrets_config.get("default_environment", "default"),
                        "description": "Default secret store for shared secrets"
                    },
                    {
                        "name": f"esc-{environment}-secrets",
                        "project": secrets_config.get("project", "secrets"),
                        "environment": f"{secrets_config.get('environment_prefix', 'tcluster-')}{environment}",
                        "description": f"Environment-specific secrets for {environment}"
                    }
                ])
            },
            opts=secrets_opts
        )
    
    # Deploy progressive delivery (Argo Rollouts) - DISABLED
    # NOTE: TclusterClusterDelivery component not ported - delivery is disabled in config
    delivery = None

    # Deploy Workload IRSA roles for gitops-deployed services needing AWS access
    workload_irsa = None
    if workload_irsa_config.get("enabled", True):
        workload_irsa = TclusterClusterWorkloadIRSA(
            "tcluster-platform-workload-irsa",
            {
                "cluster_name": cluster_name,
                "environment": environment,
                "oidc_provider_arn": oidc_provider_arn,
                "workloads": workload_irsa_config.get("workloads", [
                    {
                        "name": "bedrock-proxy",
                        "namespace": "external-apis",
                        "service_account": "aws-sigv4-proxy",
                        "policy_document": BEDROCK_INVOKE_POLICY,
                        "description": "External API gateway proxy for Bedrock access"
                    },
                    {
                        "name": "bento-s3-write",
                        "namespace": "bento-receiver",
                        "service_account": "bento-receiver",
                        "policy_document": s3_write_policy("example-tcluster-events-"),
                        "description": "Bento event receiver S3 write access"
                    },
                    {
                        "name": "argo-workflows-artifacts",
                        "namespace": "argo-workflows",
                        "service_account": "argo-workflow",
                        "policy_document": s3_readwrite_policy(f"example-tcluster-artifacts-{environment}"),
                        "description": "Argo Workflows artifact storage"
                    },
                    {
                        "name": "mlflow-s3",
                        "namespace": "mlflow",
                        "service_account": "mlflow",
                        "policy_document": s3_readwrite_policy("example-tcluster-mlflow-artifacts"),
                        "description": "MLflow access to S3 artifact storage"
                    },
                    {
                        "name": "bifrost-bedrock",
                        "namespace": "bifrost",
                        "service_account": "bifrost",
                        "policy_document": BEDROCK_INVOKE_POLICY,
                        "description": "Bifrost access to Bedrock foundation models"
                    }
                ])
            }
        )

    # Deploy KEDA for event-driven autoscaling (scale-to-zero GPU workloads)
    keda = None
    if keda_config.get("enabled", True):
        # KEDA depends on monitoring for Prometheus-based scaling
        keda_dependencies = []
        if monitoring:
            keda_dependencies.append(monitoring)

        keda_opts = pulumi.ResourceOptions(depends_on=keda_dependencies) if keda_dependencies else pulumi.ResourceOptions()

        keda = TclusterClusterKeda(
            "tcluster-platform-keda",
            {
                "k8s_provider": k8s_provider,
                "chart_version": keda_config.get("chart_version", "2.16.1"),
                "namespace": keda_config.get("namespace", "keda"),
                "prometheus_address": keda_config.get(
                    "prometheus_address",
                    "http://k8s-monitoring-prometheus.grafana.svc:9090"
                )
            },
            opts=keda_opts
        )

    # Deploy KServe for inference serving (stable endpoints, InferenceService CRD)
    kserve = None
    if kserve_config.get("enabled", True):
        # KServe depends on KEDA for autoscaling
        kserve_dependencies = []
        if keda:
            kserve_dependencies.append(keda)

        kserve_opts = pulumi.ResourceOptions(depends_on=kserve_dependencies) if kserve_dependencies else pulumi.ResourceOptions()

        kserve = TclusterClusterKserve(
            "tcluster-platform-kserve",
            {
                "k8s_provider": k8s_provider,
                "version": kserve_config.get("version", "v0.17.0"),
                "namespace": kserve_config.get("namespace", "kserve"),
                "ingress_domain": f"{environment}.example.com"
            },
            opts=kserve_opts
        )

    # Deploy Argo Workflows for GitOps-compliant GPU lifecycle management
    workflows = None
    if workflows_config.get("enabled", True):
        workflows_args = {
            "k8s_provider": k8s_provider,
            "chart_version": workflows_config.get("chart_version", "0.45.1"),
            "namespace": workflows_config.get("namespace", "argo-workflows"),
            "artifacts_bucket": artifacts_bucket_name,
            "artifacts_region": "us-east-1",
        }
        # Wire IRSA role ARN if workload_irsa created the role
        if workload_irsa and "argo-workflows-artifacts" in workload_irsa.role_arns:
            workflows_args["service_account_role_arn"] = workload_irsa.role_arns["argo-workflows-artifacts"]

        workflows = TclusterClusterWorkflows(
            "tcluster-platform-workflows",
            workflows_args
        )

    # Deploy EFS model cache storage resources (PV/PVC for shared inference model weights)
    efs_filesystem_id = cloud_core_stack.get_output("efs_filesystem_id")

    efs_storage_class = k8s.storage.v1.StorageClass(
        "efs-model-cache",
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name="efs-model-cache",
        ),
        provisioner="efs.csi.aws.com",
        mount_options=["tls"],
        reclaim_policy="Retain",
        volume_binding_mode="Immediate",
        opts=pulumi.ResourceOptions(provider=k8s_provider),
    )

    # Dynamic provisioning StorageClass — creates EFS access points per PVC
    # Used by workloads that need their own EFS-backed storage (e.g. per-user workspaces)
    efs_dynamic_storage_class = k8s.storage.v1.StorageClass(
        "efs-dynamic",
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name="efs-dynamic",
        ),
        provisioner="efs.csi.aws.com",
        parameters={
            "provisioningMode": "efs-ap",
            "fileSystemId": efs_filesystem_id,
            "directoryPerms": "755",
            "basePath": "/dynamic",
        },
        mount_options=["tls"],
        reclaim_policy="Retain",
        volume_binding_mode="Immediate",
        opts=pulumi.ResourceOptions(provider=k8s_provider),
    )

    # gp3 StorageClass — modern EBS provisioning via the EBS CSI driver.
    #
    # Why not gp2: the default gp2 StorageClass (created by EKS) uses the
    # in-tree provisioner with allowVolumeExpansion=false, meaning PVC resizes
    # require manual intervention (delete + recreate, losing cache data).
    #
    # gp3 advantages:
    #   - allowVolumeExpansion=true: resize is pure GitOps — commit new size,
    #     ArgoCD applies it, EBS expands online with no pod restart needed.
    #   - ~20% cheaper per GB than gp2, with better baseline performance
    #     (3000 IOPS / 125 MB/s free vs gp2's 3 IOPS/GB).
    #   - WaitForFirstConsumer: defers volume creation until pod scheduling
    #     so the EBS volume is always in the same AZ as its pod.
    #
    # Not set as cluster default — use explicitly via storageClassName: gp3.
    gp3_storage_class = k8s.storage.v1.StorageClass(
        "gp3",
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name="gp3",
        ),
        provisioner="ebs.csi.aws.com",
        parameters={
            "type": "gp3",
            "csi.storage.k8s.io/fstype": "ext4",
        },
        allow_volume_expansion=True,
        reclaim_policy="Delete",
        volume_binding_mode="WaitForFirstConsumer",
        opts=pulumi.ResourceOptions(provider=k8s_provider),
    )

    efs_pv = k8s.core.v1.PersistentVolume(
        "efs-model-cache-pv",
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name="efs-model-cache",
        ),
        spec=k8s.core.v1.PersistentVolumeSpecArgs(
            capacity={"storage": "200Gi"},
            volume_mode="Filesystem",
            access_modes=["ReadWriteMany"],
            persistent_volume_reclaim_policy="Retain",
            storage_class_name="efs-model-cache",
            csi=k8s.core.v1.CSIPersistentVolumeSourceArgs(
                driver="efs.csi.aws.com",
                volume_handle=efs_filesystem_id,
            ),
            mount_options=["tls"],
        ),
        opts=pulumi.ResourceOptions(
            provider=k8s_provider,
            depends_on=[efs_storage_class],
        ),
    )

    efs_pvc_dependencies = [efs_pv]
    if kserve:
        efs_pvc_dependencies.append(kserve)

    efs_pvc = k8s.core.v1.PersistentVolumeClaim(
        "efs-model-cache-pvc",
        metadata=k8s.meta.v1.ObjectMetaArgs(
            name="model-cache",
            namespace="kserve",
        ),
        spec=k8s.core.v1.PersistentVolumeClaimSpecArgs(
            access_modes=["ReadWriteMany"],
            storage_class_name="efs-model-cache",
            resources=k8s.core.v1.VolumeResourceRequirementsArgs(
                requests={"storage": "200Gi"},
            ),
        ),
        opts=pulumi.ResourceOptions(
            provider=k8s_provider,
            depends_on=efs_pvc_dependencies,
        ),
    )

    # Export platform outputs
    if monitoring:
        pulumi.export("monitoring_enabled", True)
        pulumi.export("monitoring_namespace", monitoring.namespace)
        pulumi.export("monitoring_helm_release", monitoring.helm_release.name)
    else:
        pulumi.export("monitoring_enabled", False)
        
    if networking:
        pulumi.export("networking_enabled", True)
        pulumi.export("networking_cluster_issuer_name", networking.cluster_issuer_name)
        pulumi.export("networking_env_zone_id", networking.env_zone_id)
        pulumi.export("networking_gateway_endpoint", networking.gateway_endpoint)
    else:
        pulumi.export("networking_enabled", False)
        
    if tailnet_services:
        pulumi.export("tailnet_services_enabled", True)
        pulumi.export("tailnet_service_urls", tailnet_services.service_urls)
        pulumi.export("tailnet_exposed_services", tailnet_services.exposed_services)
    else:
        pulumi.export("tailnet_services_enabled", False)
    
    if delivery:
        pulumi.export("delivery_enabled", True)
        pulumi.export("delivery_namespace", delivery.namespace)
        pulumi.export("delivery_service_account", delivery.service_account)
        pulumi.export("delivery_plugin_enabled", delivery.plugin_enabled)
        pulumi.export("delivery_analysis_enabled", delivery.analysis_enabled)
    else:
        pulumi.export("delivery_enabled", False)
    
    if secrets:
        pulumi.export("secrets_enabled", True)
        pulumi.export("secrets_namespace", secrets.namespace_name)
        pulumi.export("secrets_stores", secrets.secret_stores)
        pulumi.export("secrets_environment", secrets.environment)
    else:
        pulumi.export("secrets_enabled", False)

    if workload_irsa:
        pulumi.export("workload_irsa_enabled", True)
        pulumi.export("workload_irsa_role_arns", workload_irsa.role_arns)
    else:
        pulumi.export("workload_irsa_enabled", False)

    if keda:
        pulumi.export("keda_enabled", True)
        pulumi.export("keda_namespace", keda.namespace_name)
        pulumi.export("keda_chart_version", keda.chart_version)
    else:
        pulumi.export("keda_enabled", False)

    if kserve:
        pulumi.export("kserve_enabled", True)
        pulumi.export("kserve_namespace", kserve.namespace_name)
        pulumi.export("kserve_version", kserve.version)
    else:
        pulumi.export("kserve_enabled", False)

    if workflows:
        pulumi.export("workflows_enabled", True)
        pulumi.export("workflows_namespace", workflows.namespace_name)
        pulumi.export("workflows_chart_version", workflows.chart_version)
    else:
        pulumi.export("workflows_enabled", False)

    pulumi.export("efs_model_cache_storage_class", efs_storage_class.metadata.name)
    pulumi.export("efs_dynamic_storage_class", efs_dynamic_storage_class.metadata.name)
    pulumi.export("efs_model_cache_pv", efs_pv.metadata.name)
    pulumi.export("efs_model_cache_pvc", efs_pvc.metadata.name)

    print("🎯 TCLUSTER cluster platform services successfully configured!")
    print(f"🔗 Networking: {'enabled' if networking else 'disabled'}")
    print(f"📊 Monitoring: {'enabled' if monitoring else 'disabled'}")
    print(f"🌐 Tailnet Services: {'enabled' if tailnet_services else 'disabled'}")
    print(f"🚀 Progressive Delivery: {'enabled' if delivery else 'disabled'}")
    print(f"🔐 Secrets Management: {'enabled' if secrets else 'disabled'}")
    print(f"🔑 Workload IRSA: {'enabled' if workload_irsa else 'disabled'}")
    print(f"⚡ KEDA Autoscaling: {'enabled' if keda else 'disabled'}")
    print(f"🤖 KServe Inference: {'enabled' if kserve else 'disabled'}")
    print(f"🔄 Argo Workflows: {'enabled' if workflows else 'disabled'}")
    print(f"💾 EFS Model Cache: enabled (filesystem: {efs_filesystem_id})")

if __name__ == "__main__":
    main()
