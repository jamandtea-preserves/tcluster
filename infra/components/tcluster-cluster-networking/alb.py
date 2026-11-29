# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
ALB Controller Management for TCLUSTER Networking

This module manages the AWS Load Balancer Controller for alternative HTTPS patterns.
It provides both traditional Ingress support and serves as an L4 proxy for Envoy Gateway.
"""

from typing import Dict, Any, Optional
import pulumi
from pulumi import ComponentResource, ResourceOptions, Output
import pulumi_kubernetes as k8s
import pulumi_aws as aws
from pulumi_kubernetes.helm.v3 import Release, RepositoryOptsArgs

class ALBControllerManagerArgs:
    """Arguments for ALB Controller Manager configuration."""
    
    def __init__(self,
                 k8s_provider: k8s.Provider,
                 cluster: ComponentResource,
                 config: Optional[Dict[str, Any]] = None):
        self.k8s_provider = k8s_provider
        self.cluster = cluster
        self.config = config or {}

class ALBControllerManager(ComponentResource):
    """
    ALB Controller Manager Component
    
    Manages the AWS Load Balancer Controller for:
    1. Alternative HTTPS path via direct ALB Ingress
    2. L4 proxy for Envoy Gateway traffic
    3. UDP/TCP services via Network Load Balancer
    """
    
    def __init__(self, 
                 name: str, 
                 args: Dict[str, Any],
                 opts: Optional[ResourceOptions] = None):
        
        super().__init__("tcluster-networking:alb:ALBControllerManager", name, None, opts)
        
        # Parse arguments
        self.k8s_provider = args["k8s_provider"]
        self.cluster = args["cluster"]
        self.config = args.get("config", {})
        
        # Configuration with defaults
        self.namespace = self.config.get("namespace", "kube-system")
        self.service_account = self.config.get("service_account", "aws-load-balancer-controller")
        self.controller_class = self.config.get("controller_class", "alb.ingress.k8s.aws/alb")
        
        # Get cluster information
        self.cluster_name = self._get_cluster_name()
        self.vpc_id = self._get_vpc_id()
        
        # Create IAM role and deploy controller
        self._create_iam_role()
        self._deploy_alb_controller()
        
        # Register outputs
        self.register_outputs({
            "service_account_name": Output.from_input(self.service_account),
            "namespace": Output.from_input(self.namespace),
            "controller_class": Output.from_input(self.controller_class),
            "alb_endpoint": self.alb_endpoint,
            "helm_release": self.alb_controller_release,
        })
    
    def _get_cluster_name(self) -> Output[str]:
        """Get the EKS cluster name from the cluster resource."""
        if hasattr(self.cluster, 'cluster_name'):
            return self.cluster.cluster_name
        elif hasattr(self.cluster, 'name'):
            return self.cluster.name
        else:
            return Output.from_input("unknown-cluster")
    
    def _get_vpc_id(self) -> Output[str]:
        """Get the VPC ID from configuration or cluster resource.""" 
        # VPC ID should be passed in config or extracted from cluster
        if "vpc_id" in self.config:
            return self.config["vpc_id"]
        elif hasattr(self.cluster, 'vpc_id'):
            return self.cluster.vpc_id
        elif hasattr(self.cluster, 'cluster') and hasattr(self.cluster.cluster, 'vpc_config'):
            return self.cluster.cluster.vpc_config.vpc_id
        else:
            return Output.from_input("unknown-vpc")
    
    def _create_iam_role(self) -> None:
        """
        Create IAM role and policy for AWS Load Balancer Controller.
        """
        
        # ALB Controller IAM policy (based on AWS documentation)
        alb_policy_doc = {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Action": ["iam:CreateServiceLinkedRole"],
                    "Resource": "*",
                    "Condition": {
                        "StringEquals": {
                            "iam:AWSServiceName": "elasticloadbalancing.amazonaws.com"
                        }
                    }
                },
                {
                    "Effect": "Allow", 
                    "Action": [
                        "ec2:DescribeAccountAttributes",
                        "ec2:DescribeAddresses",
                        "ec2:DescribeAvailabilityZones",
                        "ec2:DescribeInternetGateways",
                        "ec2:DescribeVpcs",
                        "ec2:DescribeVpcPeeringConnections",
                        "ec2:DescribeSubnets",
                        "ec2:DescribeSecurityGroups",
                        "ec2:DescribeInstances",
                        "ec2:DescribeNetworkInterfaces",
                        "ec2:DescribeTags",
                        "ec2:GetCoipPoolUsage",
                        "ec2:DescribeCoipPools",
                        "elasticloadbalancing:DescribeLoadBalancers",
                        "elasticloadbalancing:DescribeLoadBalancerAttributes",
                        "elasticloadbalancing:DescribeListeners",
                        "elasticloadbalancing:DescribeListenerCertificates",
                        "elasticloadbalancing:DescribeSSLPolicies",
                        "elasticloadbalancing:DescribeRules",
                        "elasticloadbalancing:DescribeTargetGroups",
                        "elasticloadbalancing:DescribeTargetGroupAttributes", 
                        "elasticloadbalancing:DescribeTargetHealth",
                        "elasticloadbalancing:DescribeTags"
                    ],
                    "Resource": "*"
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "cognito-idp:DescribeUserPoolClient",
                        "acm:ListCertificates",
                        "acm:DescribeCertificate",
                        "iam:ListServerCertificates",
                        "iam:GetServerCertificate",
                        "waf-regional:GetWebACL",
                        "waf-regional:GetWebACLForResource",
                        "waf-regional:AssociateWebACL",
                        "waf-regional:DisassociateWebACL",
                        "wafv2:GetWebACL",
                        "wafv2:GetWebACLForResource", 
                        "wafv2:AssociateWebACL",
                        "wafv2:DisassociateWebACL",
                        "shield:DescribeProtection",
                        "shield:CreateProtection",
                        "shield:DeleteProtection"
                    ],
                    "Resource": "*"
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "ec2:AuthorizeSecurityGroupIngress",
                        "ec2:RevokeSecurityGroupIngress",
                        "ec2:CreateSecurityGroup",
                        "ec2:DeleteSecurityGroup",
                        "elasticloadbalancing:CreateLoadBalancer",
                        "elasticloadbalancing:CreateTargetGroup",
                        "elasticloadbalancing:CreateListener",
                        "elasticloadbalancing:DeleteListener",
                        "elasticloadbalancing:CreateRule",
                        "elasticloadbalancing:DeleteRule",
                        "elasticloadbalancing:SetWebAcl",
                        "elasticloadbalancing:ModifyListener",
                        "elasticloadbalancing:AddListenerCertificates",
                        "elasticloadbalancing:RemoveListenerCertificates",
                        "elasticloadbalancing:ModifyRule"
                    ],
                    "Resource": "*"
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "elasticloadbalancing:AddTags",
                        "elasticloadbalancing:RemoveTags",
                        "elasticloadbalancing:ModifyLoadBalancerAttributes",
                        "elasticloadbalancing:SetIpAddressType",
                        "elasticloadbalancing:SetSecurityGroups",
                        "elasticloadbalancing:SetSubnets",
                        "elasticloadbalancing:DeleteLoadBalancer",
                        "elasticloadbalancing:ModifyTargetGroup",
                        "elasticloadbalancing:ModifyTargetGroupAttributes",
                        "elasticloadbalancing:DeleteTargetGroup",
                        "elasticloadbalancing:RegisterTargets",
                        "elasticloadbalancing:DeregisterTargets"
                    ],
                    "Resource": "*",
                    "Condition": {
                        "Null": {
                            "aws:ResourceTag/elbv2.k8s.aws/cluster": "false"
                        }
                    }
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "ec2:CreateTags",
                        "ec2:DeleteTags"
                    ],
                    "Resource": "arn:aws:ec2:*:*:security-group/*",
                    "Condition": {
                        "Null": {
                            "aws:ResourceTag/elbv2.k8s.aws/cluster": "false"
                        }
                    }
                },
                {
                    "Effect": "Allow",
                    "Action": [
                        "ec2:CreateTags",
                        "ec2:DeleteTags"
                    ],
                    "Resource": "arn:aws:ec2:*:*:security-group/*"
                }
            ]
        }
        
        # Create IAM policy
        self.alb_policy = aws.iam.Policy(
            f"{self._name}-policy",
            name=f"tcluster-alb-controller-policy",
            description="Policy for AWS Load Balancer Controller",
            policy=pulumi.Output.json_dumps(alb_policy_doc),
            opts=ResourceOptions(parent=self)
        )
        
        # Get cluster OIDC provider ARN
        if hasattr(self.cluster, 'oidc_provider_arn'):
            cluster_oidc_arn = self.cluster.oidc_provider_arn
        elif hasattr(self.cluster, 'oidc_provider') and hasattr(self.cluster.oidc_provider, 'arn'):
            cluster_oidc_arn = self.cluster.oidc_provider.arn
        else:
            cluster_oidc_arn = getattr(self.cluster, 'cluster_oidc_provider_arn', None)
        
        if not cluster_oidc_arn:
            raise ValueError("Could not determine cluster OIDC provider ARN for ALB Controller IAM role")
        
        # Create trust policy for OIDC
        assume_role_policy = pulumi.Output.all(
            oidc_arn=cluster_oidc_arn
        ).apply(lambda args: {
            "Version": "2012-10-17",
            "Statement": [{
                "Effect": "Allow",
                "Principal": {
                    "Federated": args["oidc_arn"]
                },
                "Action": "sts:AssumeRoleWithWebIdentity", 
                "Condition": {
                    "StringEquals": {
                        f"{args['oidc_arn'].split('oidc-provider/')[-1]}:sub": f"system:serviceaccount:{self.namespace}:{self.service_account}",
                        f"{args['oidc_arn'].split('oidc-provider/')[-1]}:aud": "sts.amazonaws.com"
                    }
                }
            }]
        })
        
        # Create IAM role
        self.alb_role = aws.iam.Role(
            f"{self._name}-role",
            name=f"tcluster-alb-controller-role",
            assume_role_policy=pulumi.Output.json_dumps(assume_role_policy),
            opts=ResourceOptions(parent=self)
        )
        
        # Attach policy to role
        aws.iam.RolePolicyAttachment(
            f"{self._name}-role-attachment",
            role=self.alb_role.name,
            policy_arn=self.alb_policy.arn,
            opts=ResourceOptions(parent=self.alb_role)
        )
    
    def _deploy_alb_controller(self) -> None:
        """
        Deploy AWS Load Balancer Controller via Helm chart.
        """
        
        # Deploy ALB Controller via Helm
        self.alb_controller_release = Release(
            "alb-controller",
            chart="aws-load-balancer-controller",
            version="1.8.1",  # Use latest stable version
            namespace=self.namespace,
            repository_opts=RepositoryOptsArgs(
                repo="https://aws.github.io/eks-charts"
            ),
            values={
                # Cluster configuration
                "clusterName": self.cluster_name,
                "region": "us-east-1",  # Default region
                "vpcId": self.vpc_id,
                
                # Service account configuration
                "serviceAccount": {
                    "create": True,
                    "name": self.service_account,
                    "annotations": {
                        "eks.amazonaws.com/role-arn": self.alb_role.arn
                    }
                },
                
                # Controller configuration  
                "enableServiceMutatorWebhook": True,
                "enableEndpointSlices": True,
                "enableBackendSecurityGroup": True,
                "disableIngressClassAnnotation": False,
                "disableIngressGroupNameAnnotation": False,
                
                # Resource configuration
                "resources": {
                    "requests": {
                        "cpu": "100m",
                        "memory": "200Mi"
                    },
                    "limits": {
                        "cpu": "500m",
                        "memory": "500Mi"
                    }
                },
                
                # Replica configuration
                "replicaCount": 2,  # HA deployment
                
                # Pod disruption budget
                "podDisruptionBudget": {
                    "maxUnavailable": 1
                },
                
                # Logging and monitoring
                "logLevel": "info", 
                "metrics": {
                    "enabled": True,
                    "service": {
                        "create": True,
                        "name": "aws-load-balancer-controller-metrics",
                        "type": "ClusterIP",
                        "port": 8080,
                        "targetPort": 8080,
                        "annotations": {
                            "prometheus.io/scrape": "true",
                            "prometheus.io/port": "8080",
                            "prometheus.io/path": "/metrics"
                        },
                        "labels": {
                            "app.kubernetes.io/name": "aws-load-balancer-controller",
                            "app.kubernetes.io/component": "controller"
                        }
                    }
                },
                
                # Security context
                "securityContext": {
                    "runAsNonRoot": True,
                    "runAsUser": 65534,
                    "allowPrivilegeEscalation": False,
                    "readOnlyRootFilesystem": True,
                    "capabilities": {
                        "drop": ["ALL"]
                    }
                },
                
                # Webhook configuration
                "webhookTLS": {
                    "caCert": "",
                    "cert": "",
                    "key": ""
                },
                
                # Additional args for fine-tuning
                "additionalArgs": [
                    "--enable-logging",
                    "--log-level=info",
                    f"--ingress-class={self.controller_class}",
                    "--feature-gates=SubnetsClusterTagging=true",
                    "--enable-shield=false",  # Disable AWS Shield integration by default
                    "--enable-waf=false",     # Disable WAF integration by default
                    "--enable-wafv2=false",   # Disable WAFv2 integration by default
                ],
                
                # Node selection - prefer ARM64 for cost optimization
                "nodeSelector": {},
                "tolerations": [],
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
                    },
                    "podAntiAffinity": {
                        "preferredDuringSchedulingIgnoredDuringExecution": [
                            {
                                "weight": 100,
                                "podAffinityTerm": {
                                    "labelSelector": {
                                        "matchExpressions": [
                                            {
                                                "key": "app.kubernetes.io/name",
                                                "operator": "In",
                                                "values": ["aws-load-balancer-controller"]
                                            }
                                        ]
                                    },
                                    "topologyKey": "kubernetes.io/hostname"
                                }
                            }
                        ]
                    }
                }
            },
            opts=ResourceOptions(
                parent=self, 
                provider=self.k8s_provider,
                depends_on=[self.alb_role]
            )
        )
    
    def create_ingress_class(self, class_name: str, is_default: bool = False) -> k8s.networking.v1.IngressClass:
        """
        Create an IngressClass for ALB Controller.
        
        Args:
            class_name: Name of the ingress class
            is_default: Whether this should be the default ingress class
            
        Returns:
            IngressClass resource
        """
        
        annotations = {}
        if is_default:
            annotations["ingressclass.kubernetes.io/is-default-class"] = "true"
        
        return k8s.networking.v1.IngressClass(
            f"{self._name}-ingress-class-{class_name}",
            metadata={
                "name": class_name,
                "annotations": annotations,
                "labels": {
                    "app.kubernetes.io/name": "aws-load-balancer-controller",
                    "app.kubernetes.io/component": "ingress-class"
                }
            },
            spec={
                "controller": self.controller_class
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.alb_controller_release]
            )
        )
    
    def create_envoy_gateway_alb(self, envoy_service_name: str, envoy_namespace: str = "envoy-gateway-system") -> k8s.core.v1.Service:
        """
        Create ALB service for Envoy Gateway L4 proxy.
        
        Args:
            envoy_service_name: Name of the Envoy Gateway service
            envoy_namespace: Namespace where Envoy Gateway is deployed
            
        Returns:
            LoadBalancer service for Envoy Gateway
        """
        
        return k8s.core.v1.Service(
            f"{self._name}-envoy-gateway-alb",
            metadata={
                "name": f"{envoy_service_name}-alb",
                "namespace": envoy_namespace,
                "annotations": {
                    "service.beta.kubernetes.io/aws-load-balancer-type": "external",
                    "service.beta.kubernetes.io/aws-load-balancer-scheme": "internet-facing",
                    "service.beta.kubernetes.io/aws-load-balancer-backend-protocol": "tcp",
                    "service.beta.kubernetes.io/aws-load-balancer-cross-zone-load-balancing-enabled": "true",
                    "external-dns.alpha.kubernetes.io/hostname": "gateway.dev.example.com",  # Will be templated
                },
                "labels": {
                    "app.kubernetes.io/name": "envoy-gateway-alb",
                    "app.kubernetes.io/component": "load-balancer"
                }
            },
            spec={
                "type": "LoadBalancer",
                "loadBalancerClass": "service.k8s.aws/alb",
                "ports": [
                    {
                        "name": "http",
                        "port": 80,
                        "targetPort": 8080,
                        "protocol": "TCP"
                    },
                    {
                        "name": "https", 
                        "port": 443,
                        "targetPort": 8443,
                        "protocol": "TCP"
                    }
                ],
                "selector": {
                    "app": envoy_service_name
                }
            },
            opts=ResourceOptions(
                parent=self,
                provider=self.k8s_provider,
                depends_on=[self.alb_controller_release]
            )
        )
    
    @property
    def alb_endpoint(self) -> Output[str]:
        """ALB endpoint URL (will be populated after deployment)."""
        # This will be set by the actual ALB creation
        return Output.from_input("pending-alb-creation")
    
    def get_supported_annotations(self) -> Dict[str, str]:
        """
        Get supported ALB Controller annotations for services and ingresses.
        
        Returns:
            Dictionary of annotation keys and descriptions
        """
        
        return {
            # Load Balancer Type
            "service.beta.kubernetes.io/aws-load-balancer-type": "ALB type: 'nlb' or 'external'",
            "service.beta.kubernetes.io/aws-load-balancer-scheme": "Scheme: 'internet-facing' or 'internal'",
            
            # ALB Configuration
            "alb.ingress.kubernetes.io/scheme": "ALB scheme: 'internet-facing' or 'internal'",
            "alb.ingress.kubernetes.io/target-type": "Target type: 'instance' or 'ip'",
            "alb.ingress.kubernetes.io/backend-protocol": "Backend protocol: 'HTTP' or 'HTTPS'",
            "alb.ingress.kubernetes.io/healthcheck-path": "Health check path",
            "alb.ingress.kubernetes.io/healthcheck-interval-seconds": "Health check interval",
            
            # SSL Configuration
            "alb.ingress.kubernetes.io/ssl-redirect": "Force SSL redirect",
            "alb.ingress.kubernetes.io/certificate-arn": "ACM certificate ARN",
            "alb.ingress.kubernetes.io/ssl-policy": "SSL policy name",
            
            # Advanced Features
            "alb.ingress.kubernetes.io/group.name": "ALB group name for sharing",
            "alb.ingress.kubernetes.io/group.order": "ALB group order",
            "alb.ingress.kubernetes.io/wafv2-acl-arn": "WAFv2 ACL ARN",
            "alb.ingress.kubernetes.io/shield-advanced-protection": "Shield Advanced protection",
        }