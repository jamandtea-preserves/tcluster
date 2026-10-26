# TCLUSTER Cloud ElastiCache Component

A Pulumi component for creating ElastiCache Redis clusters in VPC environments for the TCLUSTER platform.

## Features

- **VPC Integration**: Creates security groups and subnet groups for VPC placement
- **Configurable**: Supports different node types, engine versions, and cluster sizes
- **Security**: Proper security group rules with CIDR and security group access control
- **Tagging**: Consistent tagging for cost allocation and management
- **Environment Support**: Environment-specific configuration patterns

## Usage

```python
from tcluster_cloud_elasticache import TclusterCloudElastiCache

cache = TclusterCloudElastiCache("my-cache", {
    "cluster_name": "my-app-cache",
    "environment": "prod",
    "vpc_id": "vpc-12345678",
    "subnet_ids": ["subnet-12345678", "subnet-87654321"],
    "vpc_cidr": "10.1.0.0/16",
    "node_type": "cache.t3.medium",
    "engine_version": "7.1"
})

# Export connection information
pulumi.export("cache_endpoint", cache.endpoint)
pulumi.export("cache_port", cache.port)
```

## Configuration

### Required Arguments

- `vpc_id`: VPC ID where the cache cluster will be created
- `subnet_ids`: List of private subnet IDs for the cache cluster

### Optional Arguments

- `cluster_name`: Name for the cache cluster (default: "tcluster-{environment}-cache")
- `environment`: Environment tag (default: "dev")
- `vpc_cidr`: VPC CIDR for security group rules (default: "10.1.0.0/16")
- `node_type`: ElastiCache node type (default: "cache.t3.medium")
- `num_nodes`: Number of cache nodes (default: 1)
- `engine_version`: Redis engine version (default: "7.1")
- `parameter_group`: Parameter group name (default: auto-generated)
- `port`: Redis port (default: 6379)
- `allowed_cidr_blocks`: List of CIDR blocks for access (default: [vpc_cidr])
- `allowed_security_group_ids`: List of security group IDs for access (default: [])
- `tags`: Additional tags to apply

## Outputs

- `cluster_id`: ElastiCache cluster ID
- `endpoint`: Redis endpoint address
- `port`: Redis port number
- `security_group_id`: Security group ID for the cache cluster
- `arn`: ARN of the ElastiCache cluster

## Security

The component creates a security group that:
- Allows inbound Redis traffic (port 6379) from the VPC CIDR
- Allows inbound traffic from specified security groups
- Allows all outbound traffic

## Best Practices

1. **Use Private Subnets**: Always place ElastiCache in private subnets
2. **Security Groups**: Use security group IDs instead of CIDR blocks when possible
3. **Tagging**: Include environment and cost center tags
4. **Node Types**: Start with t3.medium and scale as needed
5. **Engine Versions**: Use the latest stable Redis version

## Example Configurations

### Development Environment
```python
dev_cache = TclusterCloudElastiCache("dev-cache", {
    "environment": "dev",
    "vpc_id": dev_vpc.id,
    "subnet_ids": dev_vpc.private_subnet_ids,
    "node_type": "cache.t3.micro",
    "tags": {"CostCenter": "engineering"}
})
```

### Production Environment
```python
prod_cache = TclusterCloudElastiCache("prod-cache", {
    "environment": "prod",
    "vpc_id": prod_vpc.id,
    "subnet_ids": prod_vpc.private_subnet_ids,
    "node_type": "cache.r6g.large",
    "engine_version": "7.1",
    "tags": {"CostCenter": "production", "Backup": "required"}
})
```
