# Copyright 2026 Jam & Tea Studios, Inc.
# SPDX-License-Identifier: Apache-2.0
"""
tcluster Cluster EKS Component

Modern EKS component with 2025 patterns: EKS Access Entries, Amazon Linux 2023,
managed addons, and server-side apply enabled.
"""

from typing import Optional, Dict, Any, List
import pulumi
from pulumi import Output
import pulumi_aws as aws
import pulumi_eks as eks


class TclusterClusterEKS(pulumi.ComponentResource):
    """
    tcluster Cluster EKS component with modern 2025 patterns.

    Creates EKS cluster with:
    - EKS Access Entries (replaces aws-auth ConfigMap)
    - Amazon Linux 2023 node groups
    - Explicit managed addons (vpc-cni, coredns, kube-proxy)
    - Server-side apply enabled
    - Modern launch templates
    """

    def __init__(self,
                 name: str,
                 args: Optional[Dict[str, Any]] = None,
                 opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("jamandtea:tcluster:ClusterEKS", name, {}, opts)

        # Handle args as dict (for cross-language compatibility)
        args = args or {}
        vpc_id = args.get("vpc_id")
        public_subnet_ids = args.get("public_subnet_ids", [])
        private_subnet_ids = args.get("private_subnet_ids", [])
        cluster_name = args.get("cluster_name", name)
        cluster_version = args.get("cluster_version")  # No default - use EKS latest
        node_groups = args.get("node_groups", {})
        access_entries = args.get("access_entries", {})
        tags = args.get("tags", {})

        # Validate required inputs
        if not vpc_id:
            raise ValueError("vpc_id is required")
        if not private_subnet_ids:
            raise ValueError("private_subnet_ids is required")

        # Store vpc_id for capacity-block subnet lookups
        self._vpc_id = vpc_id

        # Apply EKS-specific subnet tags to enable proper load balancer functionality
        self._configure_subnet_tags(cluster_name, public_subnet_ids, private_subnet_ids)

        # Default tags
        default_tags = {
            "ManagedBy": "Pulumi",
            "Component": "tcluster-cluster-eks",
            "ClusterName": cluster_name,
        }
        combined_tags = {**default_tags, **tags}

        # Create IAM role for EKS node groups
        self.node_role = aws.iam.Role(
            f"{name}-node-role",
            assume_role_policy={
                "Version": "2012-10-17",
                "Statement": [{
                    "Effect": "Allow",
                    "Principal": {"Service": "ec2.amazonaws.com"},
                    "Action": "sts:AssumeRole"
                }]
            },
            managed_policy_arns=[
                "arn:aws:iam::aws:policy/AmazonEKSWorkerNodePolicy",
                "arn:aws:iam::aws:policy/AmazonEKS_CNI_Policy",
                "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
            ],
            tags=combined_tags,
            opts=pulumi.ResourceOptions(parent=self)
        )

        # Create EKS cluster with modern patterns
        self.cluster = eks.Cluster(
            f"{name}",
            name=cluster_name,
            version=cluster_version,
            vpc_id=vpc_id,
            public_subnet_ids=public_subnet_ids,
            private_subnet_ids=private_subnet_ids,

            # Modern authentication: API mode with ConfigMap fallback
            authentication_mode="API_AND_CONFIG_MAP",

            # Security configuration
            endpoint_private_access=True,
            endpoint_public_access=True,
            node_associate_public_ip_address=False,

            # Logging
            enabled_cluster_log_types=["api", "audit", "authenticator", "controllerManager", "scheduler"],

            # IAM configuration - let pulumi-eks handle cluster role, only specify node role
            instance_roles=[self.node_role],

            # Skip default node group - we'll create custom ones
            skip_default_node_group=True,

            # Enable server-side apply (2025 best practice)
            enable_config_map_mutable=False,

            # Create OIDC provider for service accounts
            create_oidc_provider=True,

            # Configure access entries (replaces aws-auth ConfigMap)
            access_entries=self._create_access_entries(access_entries, name),

            tags=combined_tags,
            opts=pulumi.ResourceOptions(parent=self)
        )

        # Store cluster name for ASG tagging
        self._cluster_name_str = cluster_name

        # Create node groups with Amazon Linux 2023 and capacity block support
        self.node_groups = self._create_node_groups(node_groups, name, combined_tags, private_subnet_ids)

        # Export useful properties
        self.cluster_name = self.cluster.name
        self.cluster_endpoint = self.cluster.core.endpoint
        self.cluster_arn = self.cluster.core.cluster.arn
        self.kubeconfig = self.cluster.kubeconfig
        self.oidc_provider_arn = self.cluster.core.oidc_provider.arn

        # Register outputs
        self.register_outputs({
            "cluster_name": self.cluster_name,
            "cluster_endpoint": self.cluster_endpoint,
            "cluster_arn": self.cluster_arn,
            "kubeconfig": self.kubeconfig,
            "oidc_provider_arn": self.oidc_provider_arn,
            "node_role_arn": self.node_role.arn,
        })

    def _create_access_entries(self, access_entries: Dict, name: str) -> Dict:
        """Create EKS Access Entries (modern replacement for aws-auth ConfigMap)"""
        if not access_entries:
            return {}

        eks_access_entries = {}
        for entry_name, entry_config in access_entries.items():
            principal_arn = entry_config.get("principal_arn")
            kubernetes_groups = entry_config.get("kubernetes_groups", [])
            access_policies = entry_config.get("access_policies", {})

            if not principal_arn:
                continue

            policy_associations = {}
            for policy_name, policy_config in access_policies.items():
                policy_associations[policy_name] = eks.AccessPolicyAssociationArgs(
                    policy_arn=policy_config.get("policy_arn"),
                    access_scope=aws.eks.AccessPolicyAssociationAccessScopeArgs(
                        type=policy_config.get("scope_type", "cluster"),
                        namespaces=policy_config.get("namespaces", [])
                    )
                )

            eks_access_entries[f"{name}-{entry_name}"] = eks.AccessEntryArgs(
                principal_arn=principal_arn,
                kubernetes_groups=kubernetes_groups,
                access_policies=policy_associations
            )

        return eks_access_entries

    def _create_node_groups(self, node_groups: Dict, name: str, tags: Dict, private_subnet_ids: pulumi.Output) -> Dict:
        """Create EKS node groups with Amazon Linux 2023"""
        if not node_groups:
            # Default node group configuration
            node_groups = {
                "default": {
                    "instance_types": ["t3.medium"],
                    "capacity_type": "ON_DEMAND",
                    "scaling_config": {"desired_size": 2, "max_size": 5, "min_size": 1}
                }
            }

        created_node_groups = {}
        for ng_name, ng_config in node_groups.items():
            # Determine capacity type and instance configuration
            capacity_type = ng_config.get("capacity_type", "ON_DEMAND").upper()
            instance_types = ng_config.get("instance_types", ["t3.medium"])

            # Create launch template with Amazon Linux 2023 and capacity block support
            launch_template_args = {
                "name_prefix": f"{name}-{ng_name}-",

                # Modern EBS configuration
                "block_device_mappings": [{
                    "device_name": "/dev/xvda",
                    "ebs": {
                        "volume_size": ng_config.get("disk_size", 100),
                        "volume_type": "gp3",
                        "iops": 3000,
                        "throughput": 125,
                        "delete_on_termination": True,
                        "encrypted": True
                    }
                }],

                # Security and metadata
                "metadata_options": {
                    "http_endpoint": "enabled",
                    "http_tokens": "required",  # IMDSv2 required
                    "http_put_response_hop_limit": 2
                },

                "tag_specifications": [{
                    "resource_type": "instance",
                    "tags": {**tags, "NodeGroup": ng_name}
                }, {
                    "resource_type": "volume",
                    "tags": {**tags, "NodeGroup": ng_name}
                }],

                "tags": tags
            }

            # Handle capacity blocks (critical for A100 instances)
            if ng_config.get("capacity_reservation_id"):
                launch_template_args.update({
                    "capacity_reservation_specification": {
                        "capacity_reservation_target": {
                            "capacity_reservation_id": ng_config["capacity_reservation_id"]
                        }
                    },
                    "instance_market_options": {
                        "market_type": "capacity-block"
                    }
                })
                capacity_type = "CAPACITY_BLOCK"

            # Add availability zone constraint if specified (required for capacity blocks)
            if ng_config.get("availability_zone"):
                launch_template_args["placement"] = {
                    "availability_zone": ng_config["availability_zone"]
                }

            # Set instance type in launch template (except for SPOT to avoid conflicts)
            if capacity_type != "SPOT":
                launch_template_args["instance_type"] = instance_types[0]

            launch_template = aws.ec2.LaunchTemplate(
                f"{name}-{ng_name}-lt",
                **launch_template_args,
                opts=pulumi.ResourceOptions(parent=self)
            )

            # Determine subnet placement (critical for capacity blocks)
            subnet_ids = self._get_subnets_for_node_group(ng_config, private_subnet_ids)

            # Handle instance type configuration based on capacity type
            node_group_args = {
                "cluster": self.cluster,
                "node_group_name": f"{name}-{ng_name}",
                "node_role_arn": self.node_role.arn,

                # Amazon Linux 2023
                "ami_type": ng_config.get("ami_type", "AL2023_x86_64_STANDARD"),
                "capacity_type": capacity_type,

                # Use our launch template
                "launch_template": {
                    "id": launch_template.id,
                    "version": launch_template.latest_version
                },

                # Scaling configuration
                "scaling_config": {
                    "desired_size": ng_config.get("scaling_config", {}).get("desired_size", 2),
                    "max_size": ng_config.get("scaling_config", {}).get("max_size", 5),
                    "min_size": ng_config.get("scaling_config", {}).get("min_size", 1)
                },

                # Subnet placement (AZ-specific for capacity blocks)
                "subnet_ids": subnet_ids,

                # Node labels
                "labels": ng_config.get("labels", {}),

                # Taints for specialized node groups
                "taints": [
                    {"key": t["key"], "value": t["value"], "effect": t["effect"]}
                    for t in ng_config.get("taints", [])
                ],

                "tags": {**tags, "NodeGroup": ng_name}
            }

            # For SPOT capacity, instance types go in node group (not launch template)
            if capacity_type == "SPOT":
                node_group_args["instance_types"] = instance_types

            # Create managed node group
            node_group = eks.ManagedNodeGroup(
                f"{name}-{ng_name}",
                **node_group_args,
                opts=pulumi.ResourceOptions(parent=self, depends_on=[self.cluster])
            )

            # Tag the underlying ASG for Cluster Autoscaler discovery.
            # Capacity blocks are fixed-size (we're paying for the reservation
            # regardless) so they must NOT be autoscaled. We explicitly set
            # enabled=false to override tags that EKS applies to managed node
            # groups by default — just skipping tag creation is insufficient.
            is_capacity_block = bool(ng_config.get("capacity_reservation_id"))
            self._tag_asg_for_autoscaler(name, ng_name, node_group,
                                         enabled=not is_capacity_block)

            created_node_groups[ng_name] = node_group

        return created_node_groups

    def _tag_asg_for_autoscaler(self, name: str, ng_name: str,
                               node_group: eks.ManagedNodeGroup,
                               enabled: bool = True) -> None:
        """
        Tag the Auto Scaling Group for Cluster Autoscaler discovery.

        Cluster Autoscaler auto-discovery requires:
        - k8s.io/cluster-autoscaler/enabled=true
        - k8s.io/cluster-autoscaler/{cluster-name}=owned

        For node groups that should NOT be autoscaled (e.g. capacity blocks),
        pass enabled=False to explicitly set enabled=false, overriding any
        tags applied by EKS on managed node groups.
        """

        # Get the ASG name from the node group's resources output
        # The node_group.nodeGroup gives access to the underlying aws.eks.NodeGroup
        # which has a 'resources' attribute containing ASG info
        def extract_asg_name(resources):
            """Extract ASG name from node group resources."""
            if resources and len(resources) > 0:
                # resources is a list of NodeGroupResource objects
                # Each has autoscaling_groups which is a list of ASG info
                for resource in resources:
                    if hasattr(resource, 'autoscaling_groups') and resource.autoscaling_groups:
                        for asg in resource.autoscaling_groups:
                            if hasattr(asg, 'name') and asg.name:
                                return asg.name
            return None

        # Access the underlying node group's resources
        # node_group.node_group is an Output[aws.eks.NodeGroup], so we need to chain applies
        asg_name_output = node_group.node_group.apply(
            lambda ng: ng.resources
        ).apply(extract_asg_name)

        # Tag 1: k8s.io/cluster-autoscaler/enabled
        aws.autoscaling.Tag(
            f"{name}-{ng_name}-ca-enabled",
            autoscaling_group_name=asg_name_output,
            tag=aws.autoscaling.TagTagArgs(
                key="k8s.io/cluster-autoscaler/enabled",
                value=str(enabled).lower(),
                propagate_at_launch=False
            ),
            opts=pulumi.ResourceOptions(parent=self, depends_on=[node_group])
        )

        # Tag 2: k8s.io/cluster-autoscaler/{cluster-name}=owned
        # Only add the ownership tag when enabled — without it, CA won't
        # discover the ASG even if someone flips enabled back to true.
        if enabled:
            aws.autoscaling.Tag(
                f"{name}-{ng_name}-ca-owned",
                autoscaling_group_name=asg_name_output,
                tag=aws.autoscaling.TagTagArgs(
                    key=f"k8s.io/cluster-autoscaler/{self._cluster_name_str}",
                    value="owned",
                    propagate_at_launch=False
                ),
                opts=pulumi.ResourceOptions(parent=self, depends_on=[node_group])
            )

    def _get_subnets_for_node_group(self, ng_config: Dict, private_subnet_ids: pulumi.Output) -> pulumi.Output:
        """Get appropriate subnets for node group, handling AZ-specific placement.

        Supports two forms of AZ constraint:
        - ``availability_zone`` (str): pin to a single AZ. Also drives the launch
          template ``placement`` (required for capacity blocks).
        - ``availability_zones`` (list[str]): restrict to a subset of AZs while
          keeping the node group multi-AZ. Use this for SPOT groups whose
          instance type is only offered in some AZs (e.g. g7e is not offered in
          us-east-1b) — it preserves spot-capacity diversity across the valid
          AZs without the single-AZ launch-template pin.
        """

        target_az = ng_config.get("availability_zone")
        target_azs = ng_config.get("availability_zones")
        has_az_constraint = bool(target_az or target_azs)

        # If no AZ constraint, use all private subnets.
        if not has_az_constraint and not ng_config.get("capacity_reservation_id"):
            return private_subnet_ids

        # AZ is required for capacity blocks; optional for other node groups
        # (useful for pinning GPU on-demand groups to AZs with known capacity,
        # or restricting SPOT groups to AZs where the instance type exists).
        if not has_az_constraint and ng_config.get("capacity_reservation_id"):
            raise ValueError("availability_zone is required when using capacity_reservation_id")

        # Normalize to a list of AZs to filter subnets on.
        azs = target_azs if target_azs else [target_az]

        def lookup_by_az(vid):
            result = aws.ec2.get_subnets(filters=[
                aws.ec2.GetSubnetsFilterArgs(name="vpc-id", values=[vid]),
                aws.ec2.GetSubnetsFilterArgs(name="availability-zone", values=azs),
                aws.ec2.GetSubnetsFilterArgs(name="map-public-ip-on-launch", values=["false"]),
            ])
            if not result.ids:
                raise ValueError(
                    f"No private subnet found in AZ(s) {azs} for VPC {vid}."
                )
            pulumi.log.info(f"Selected {len(result.ids)} subnet(s) in {azs} for AZ-constrained node group")
            return result.ids

        return pulumi.Output.from_input(self._vpc_id).apply(lookup_by_az)

    def _configure_subnet_tags(self, cluster_name: str, public_subnet_ids, private_subnet_ids) -> None:
        """Configure EKS-specific subnet tags for load balancer functionality"""

        # Tag public subnets for external load balancers
        def tag_public_subnets(subnet_list):
            if subnet_list:
                for i, subnet_id in enumerate(subnet_list):
                    aws.ec2.Tag(
                        f"public-subnet-{i}-elb-tag",
                        resource_id=subnet_id,
                        key="kubernetes.io/role/elb",
                        value="1",
                        opts=pulumi.ResourceOptions(parent=self)
                    )
                    aws.ec2.Tag(
                        f"public-subnet-{i}-cluster-tag",
                        resource_id=subnet_id,
                        key=f"kubernetes.io/cluster/{cluster_name}",
                        value="shared",
                        opts=pulumi.ResourceOptions(parent=self)
                    )
            return subnet_list

        # Tag private subnets for internal load balancers
        def tag_private_subnets(subnet_list):
            if subnet_list:
                for i, subnet_id in enumerate(subnet_list):
                    aws.ec2.Tag(
                        f"private-subnet-{i}-internal-elb-tag",
                        resource_id=subnet_id,
                        key="kubernetes.io/role/internal-elb",
                        value="1",
                        opts=pulumi.ResourceOptions(parent=self)
                    )
                    aws.ec2.Tag(
                        f"private-subnet-{i}-cluster-tag",
                        resource_id=subnet_id,
                        key=f"kubernetes.io/cluster/{cluster_name}",
                        value="shared",
                        opts=pulumi.ResourceOptions(parent=self)
                    )
            return subnet_list

        # Apply tagging functions to subnet outputs
        if public_subnet_ids:
            public_subnet_ids.apply(tag_public_subnets)
        if private_subnet_ids:
            private_subnet_ids.apply(tag_private_subnets)
