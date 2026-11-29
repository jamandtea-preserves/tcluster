#!/usr/bin/env python3
# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
TCLUSTER Cluster GitOps Platform Assembly

Deploys ArgoCD and GitOps infrastructure for the TCLUSTER cluster.
Integrates with existing platform services and provides GitOps management capabilities.
"""

import sys
import os
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "components", "tcluster-cluster-argo"))

import pulumi
import pulumi_aws as aws
import pulumi_kubernetes as k8s
from pulumi import Config, StackReference
from tcluster_cluster_argo import TclusterClusterArgo

def main():
    """Deploy ArgoCD GitOps platform for TCLUSTER cluster"""
    
    # Configuration
    config = Config()
    environment = config.get("environment") or "devops"
    cluster_name = config.get("cluster_name") or f"tcluster-{environment}-cluster"
    
    # Get cluster stack reference for kubeconfig  
    cluster_stack_name = config.get("cluster_stack") or f"your-org/tcluster-cluster-core/{environment}"
    cluster_stack = StackReference(cluster_stack_name)
    
    # Get domain from config (pulled from tcluster-cloud-core stack via ESC)
    domain = config.get("domain") or "example.com"  # fallback
    
    # Create Kubernetes provider using cluster kubeconfig
    kubeconfig = cluster_stack.require_output("kubeconfig")
    k8s_provider = k8s.Provider(
        "k8s-provider",
        kubeconfig=kubeconfig,
        suppress_deprecation_warnings=True,
        suppress_helm_hook_warnings=True,
    )
    
    # Get repository configuration
    repo_url = config.get("repo_url") or "https://github.com/example/your-gitops-repo"
    repo_path = config.get("repo_path") or "gitops"
    repo_branch = config.get("repo_branch") or "main"
    github_org_url = config.get("github_org_url") or "https://github.com/example"
    github_user = config.get("github_user") or "example-bot"
    
    # Get secrets from ESC environment via Pulumi config
    admin_password = config.require_secret("argocd_admin_password")
    github_token = config.require_secret("github_token") 
    
    # Deploy ArgoCD using our component
    argocd = TclusterClusterArgo(
        "argocd",
        args={
            "k8s_provider": k8s_provider,
            "environment": environment,
            "cluster_name": cluster_name,
            "domain": domain,
            "namespace": "argocd",
            "admin_password": admin_password,
            "github_token": github_token,
            "repo_url": repo_url,
            "repo_path": repo_path,
            "repo_branch": repo_branch,
            "github_org_url": github_org_url,
            "github_user": github_user
        }
    )
    
    # Create Tailscale service for private admin access
    tailscale_service = k8s.core.v1.Service(
        "argocd-tailscale",
        metadata={
            "name": "argocd-admin-tailscale",
            "namespace": argocd.namespace,
            "annotations": {
                # Tailscale configuration
                "tailscale.com/hostname": f"argocd-admin-{environment}-tcluster",
                "tailscale.com/tags": "tag:k8s",
                
                # Documentation
                "tcluster.jamandtea.net/description": "ArgoCD admin interface via Tailscale",
                "tcluster.jamandtea.net/service-type": "platform-admin"
            },
            "labels": {
                "app.kubernetes.io/name": "argocd-tailscale",
                "app.kubernetes.io/component": "admin-access"
            }
        },
        spec={
            "type": "LoadBalancer",
            "loadBalancerClass": "tailscale",
            "selector": {
                "app.kubernetes.io/name": "argocd-server"
            },
            "ports": [{
                "name": "http",
                "port": 80,
                "targetPort": 8080,
                "protocol": "TCP"
            }]
        },
        opts=pulumi.ResourceOptions(provider=k8s_provider, parent=argocd)
    )
    
    # Export important outputs
    pulumi.export("argocd_namespace", argocd.namespace)
    pulumi.export("argocd_admin_url", argocd.admin_url)
    pulumi.export("argocd_tailscale_hostname", f"argocd-admin-{environment}-tcluster")
    pulumi.export("argocd_server_service", argocd.server_service)
    
    # Export cluster information for reference
    pulumi.export("cluster_name", cluster_name)
    pulumi.export("environment", environment)
    
    # Export repository configuration
    pulumi.export("repository_config", {
        "url": repo_url,
        "path": repo_path,
        "branch": repo_branch,
        "gitops_directory": f"{repo_path}/"
    })
    
    # Export admin password retrieval information
    pulumi.export("admin_password_command", "kubectl get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d")
    
    # Export next steps information
    pulumi.export("next_steps", {
        "https_access": f"https://argocd.{environment}.{domain}",
        "tailscale_access": f"http://argocd-admin-{environment}-tcluster",
        "admin_credentials": {
            "username": "admin",
            "password_retrieval": "Use 'pulumi stack output admin_password_command' to get the command to retrieve the password"
        },
        "gitops_status": "Repository secret and bootstrap applications are created automatically",
        "self_management": "ArgoCD will manage itself and platform services through GitOps"
    })

if __name__ == "__main__":
    main()
