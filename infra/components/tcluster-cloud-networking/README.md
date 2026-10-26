# TCLUSTER Cloud Networking Component

Unified cloud networking infrastructure component for the TCLUSTER platform, providing both DNS and VPC management in a single, reusable component.

## Overview

This component creates and manages core networking resources that are shared across multiple services and environments:

- **Root Domain Management**: Creates and manages the primary Route 53 hosted zone
- **VPC Infrastructure**: Provides generic VPC with public/private subnets and NAT gateways
- **DNS Delegation Infrastructure**: Provides foundation for cluster subdomain delegation
- **Multi-Service Support**: VPC can be used by EKS, ElastiCache, RDS, and other services
- **Shared SSL Certificates**: (Future) Manages organization-level certificates
- **Cross-Account Permissions**: (Future) Enables multi-account DNS management

## Quick Start

```python
from tcluster_cloud_networking import TclusterCloudNetworking

# Basic usage - DNS + VPC
cloud_networking = TclusterCloudNetworking(
    "tcluster-cloud-networking",
    {
        "domain": "tc.example.com",
        "vpc_config": {
            "cidr_block": "10.2.0.0/16",
            "az_count": 3,
            "enable_nat_gateways": True
        },
        "tags": {
            "Environment": "prod",
            "Project": "tcluster-cloud-core"
        }
    }
)

# Access DNS outputs
domain_zone_id = cloud_networking.domain_zone_id
nameservers = cloud_networking.domain_nameservers

# Access VPC outputs
vpc_id = cloud_networking.vpc_id
public_subnets = cloud_networking.public_subnet_ids
private_subnets = cloud_networking.private_subnet_ids
```

## What Gets Created

### DNS Infrastructure
- **Root Hosted Zone**: `tc.example.com` Route 53 hosted zone
- **Nameservers**: AWS nameservers for DNS provider configuration

### VPC Infrastructure
- **VPC**: Generic VPC with configurable CIDR block
- **Public Subnets**: Internet-accessible subnets across multiple AZs
- **Private Subnets**: NAT gateway-routed subnets (optional)
- **Internet Gateway**: For public subnet internet access
- **NAT Gateways**: For private subnet outbound internet (optional)
- **Route Tables**: Proper routing for public and private subnets

### Tagging Strategy
All resources are tagged with:
- `Component`: `tcluster-cloud-networking`
- `ManagedBy`: `Pulumi`
- `Purpose`: `cloud-networking`
- Custom tags from configuration

## Configuration

### Required Parameters
- `domain`: Root domain name (e.g., "tc.example.com")

### Optional Parameters
- `vpc_config`: VPC configuration options (Dict[str, Any])
  - `cidr_block`: VPC CIDR block (default: "10.2.0.0/16")
  - `az_count`: Number of availability zones (default: 3)
  - `enable_dns_hostnames`: Enable DNS hostnames in VPC (default: True)
  - `enable_dns_support`: Enable DNS support in VPC (default: True)
  - `enable_nat_gateways`: Create NAT gateways for private subnets (default: True)
- `tags`: Additional resource tags (Dict[str, str])

## Outputs

| Output | Type | Description |
|--------|------|-------------|
| `domain` | string | The root domain name |
| `domain_zone_id` | string | Route 53 hosted zone ID |
| `domain_zone_arn` | string | Route 53 hosted zone ARN |
| `domain_nameservers` | array | DNS nameservers for provider setup |
| `vpc_id` | string | VPC ID for shared networking |
| `public_subnet_ids` | array | Public subnet IDs across AZs |
| `private_subnet_ids` | array | Private subnet IDs across AZs |

## Usage with Other Services

Services can reference this component's outputs for both DNS and VPC infrastructure:

```python
import pulumi

# Reference the cloud-core stack
cloud_stack = pulumi.StackReference("your-org/tcluster-cloud-core/prod")

# DNS references
parent_zone_id = cloud_stack.get_output("domain_zone_id")

# VPC references
vpc_id = cloud_stack.get_output("vpc_id")
public_subnets = cloud_stack.get_output("public_subnet_ids")
private_subnets = cloud_stack.get_output("private_subnet_ids")

# Use in EKS cluster
cluster = TclusterClusterEks("my-cluster", {
    "vpc_id": vpc_id,
    "subnet_ids": private_subnets,
    "parent_domain_zone_id": parent_zone_id
})

# Use in ElastiCache
cache = aws.elasticache.SubnetGroup("cache-subnets", {
    "subnet_ids": private_subnets
})

# Use in RDS
db_subnets = aws.rds.SubnetGroup("db-subnets", {
    "subnet_ids": private_subnets
})
```

## DNS Provider Setup

After deployment, configure your DNS provider (NameCheap, etc.) to use the Route 53 nameservers:

```bash
# Get nameservers
pulumi stack output domain_nameservers

# Configure DNS provider to point root domain to these nameservers
```

## Architecture

This component is designed for the **cloud layer** of TCLUSTER infrastructure, providing foundational networking that multiple services can consume:

```
Cloud Layer (tcluster-cloud-*) - Organization-wide Shared Infrastructure
├── tcluster-cloud-core          # Assembly project (VPC, DNS)
│   └── tcluster-cloud-networking # This component
└── (future: shared certificates, cross-account IAM)

Cluster Layer (tcluster-cluster-*) - Environment-specific Infrastructure
├── tcluster-cluster-core        # Assembly project (EKS base)
│   └── tcluster-cluster-eks     # Uses VPC from cloud layer
├── tcluster-cluster-platform    # Assembly project (platform services)
│   ├── tcluster-cluster-monitoring
│   ├── tcluster-cluster-networking (L7 ingress)
│   ├── tcluster-cluster-gpu
│   ├── tcluster-cluster-tailnet-services
│   └── tcluster-cluster-foundations

Service Layer - Application Workloads
├── ElastiCache                # Uses VPC subnets from cloud layer
├── RDS                        # Uses VPC subnets from cloud layer
└── Application services       # Use shared infrastructure
```

### Layer Responsibilities

- **Cloud Layer (this component)**: Creates generic, reusable VPC and DNS infrastructure shared across all environments
- **Cluster Layer**: References cloud layer VPC via stack references, adds service-specific configurations
- **Service Layer**: Consumes both cloud and cluster layer infrastructure through stack references
- **Key Innovation**: VPC moved from cluster layer to cloud layer for cost optimization and resource sharing

## Future Enhancements

### DNS Features
- **Multi-Account Support**: Cross-account IAM roles for DNS delegation
- **Shared SSL Certificates**: Organization-level wildcard certificates
- **DNS Health Monitoring**: Route 53 health checks and alarms
- **Advanced Routing**: Geographic or weighted routing policies

### VPC Features
- **VPC Peering**: Connect multiple VPCs across regions/accounts
- **Transit Gateway**: Hub-and-spoke networking for complex architectures
- **VPN Connections**: Site-to-site VPN for hybrid cloud
- **VPC Flow Logs**: Network monitoring and security analysis

## Version

- **Version**: 1.0.0
- **Pulumi Runtime**: Python
- **AWS Provider**: 6.0.2+
- **AWSX Provider**: 2.0.0+
