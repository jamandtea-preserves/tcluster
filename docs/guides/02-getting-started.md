# Getting Started

Snapshot: June 2026.

This guide sets up a workstation to work on your own copy of tcluster: the toolchain, the cloud
accounts, the secrets environments, and a first check that everything connects. For the order to
bring the stacks up and what the result costs, see [running-it.md](../running-it.md).

Placeholders used below:

| Placeholder | Meaning |
|---|---|
| `<org>` | Your Pulumi organization (the repo ships `your-org`) |
| `<aws-account-id>` | Your AWS account ID |
| `<your-tailnet>` | Your Tailscale tailnet name |

## Prerequisites

### Tools

The repo pins its toolchain with Nix. You need:

1. **Nix**, with flakes enabled.

   ```bash
   curl -L https://nixos.org/nix/install | sh
   ```

2. **direnv** (recommended), so the environment loads when you `cd` into the repo.

   ```bash
   # macOS
   brew install direnv

   # Add to your shell, e.g. ~/.zshrc
   eval "$(direnv hook zsh)"
   ```

If you would rather not use Nix, `deps.toml` lists the tools and versions to install by hand. See
[nix.md](../nix.md).

### Accounts

| Resource | What you need |
|---|---|
| AWS account | An IAM principal that can create VPC, EKS, IAM, EFS, RDS and ECR resources, plus GPU quota for the instance types you plan to use |
| Pulumi | A Pulumi Cloud organization (for state and ESC), or a self-managed backend |
| Tailscale | A tailnet and an OAuth client for the Kubernetes operator |
| GitHub | A fork of this repo that ArgoCD can read |
| DNS | A domain you can delegate a subdomain of to Route 53 |

## Environment Setup

### 1. Clone the Repository

```bash
git clone https://github.com/jamandtea-preserves/tcluster.git
cd tcluster
```

To run the cluster, push your own fork and point ArgoCD at it (see
[running-it.md](../running-it.md#configure)).

### 2. Set Your Organization

Replace the `your-org` placeholders in three places:

- `.envrc`: `PULUMI_ORG` and `PULUMI_ESC_ENV`
- `justfile`: the `env` and `cluster_env` variables
- each stack's `Pulumi.<stack>.yaml`, copied from `Pulumi.example.yaml`

### 3. Enter the Nix Shell

```bash
# Option A: with direnv (loads automatically on cd)
direnv allow

# Option B: by hand
nix develop
```

The shell provides Pulumi, the ESC CLI, kubectl, Helm, the AWS CLI, `uv`, `just` and the other
tools the recipes use.

### 4. Log In to Pulumi

```bash
pulumi login
pulumi org get-default
# Should show: <org>
```

### 5. Check AWS Access Through ESC

AWS credentials come from Pulumi ESC, not from files on disk:

```bash
# Run one command with ESC credentials
esc run <org>/tcluster/default -- aws sts get-caller-identity

# Or open the environment in the current shell
eval "$(just esc-refresh)"
```

With direnv, `.envrc` opens `PULUMI_ESC_ENV` for you when it can.

## Project Structure

```
tcluster/
├── flake.nix              # Nix environment
├── deps.toml              # Tool list for non-Nix installs
├── justfile               # Operator commands
├── docs/
│   ├── decisions/         # Design records
│   ├── guides/            # User guides (you are here)
│   ├── rca/               # Incident write-ups
│   └── runbooks/          # Step-by-step procedures
├── gitops/                # Everything ArgoCD deploys (see gitops/README.md)
└── infra/
    ├── components/        # Reusable Pulumi components
    ├── tcluster-cloud-core/
    ├── tcluster-cloud-persistence/
    ├── tcluster-cluster-core/
    ├── tcluster-cluster-platform/
    └── tcluster-cluster-gitops/
```

## Pulumi Stacks

Each stack is one layer and reads the layer below through a `StackReference`.
[pulumi.md](../pulumi.md) explains the layout.

| Stack | Purpose | Reads from |
|---|---|---|
| `<org>/tcluster-cloud-core/dev` | VPC, DNS zone, ECR, EFS | None |
| `<org>/tcluster-cloud-persistence/dev` | Aurora Serverless v2, ElastiCache | cloud-core |
| `<org>/tcluster-cluster-core/dev` | EKS, node groups, GPU Operator, KAI Scheduler, Cluster Autoscaler | cloud-core |
| `<org>/tcluster-cluster-platform/dev` | Networking, monitoring, secrets, KServe, KEDA, Argo Workflows | cluster-core, cloud-core, cloud-persistence |
| `<org>/tcluster-cluster-gitops/dev` | ArgoCD, pointed at `gitops/` | cluster-core |

## ESC Environments

We used two ESC environments per cluster. The split exists because one of them can only be opened
after the cluster exists.

### `<org>/tcluster/default`

The base environment. It holds the credentials needed to create infrastructure: AWS (through
OIDC), and the tokens the platform stack installs into the cluster (Tailscale OAuth, Grafana
Cloud, GitHub). Use it for `pulumi up` before the cluster exists.

Keep this environment as small as you can. Everything in it is available to anyone who can open
it, so give each person and each automation only the environments they need.

### `<org>/tcluster/dev`

Imports `default` and adds the kubeconfig, read from the cluster-core stack's outputs. Use it once
the cluster exists, for kubectl and Helm.

```bash
# Infrastructure work (no cluster needed)
esc run <org>/tcluster/default -- pulumi -C infra/tcluster-cloud-core preview

# Cluster access (cluster must exist)
esc run <org>/tcluster/dev -- kubectl get pods -A
```

The `justfile` wraps both: `just aws ...` uses `default`, and `just kubectl ...` and
`just helm ...` use `dev`.

## Quick Verification

```bash
# Stacks in your org
pulumi stack ls -a --organization <org> | grep tcluster

# Cluster access (cluster must be running)
just cluster-status
just kubectl get nodes
```

## Common Issues

### "No module named 'pulumi'"

Each stack is a `uv` project, and Pulumi creates its virtualenv on the first run. If that fails,
sync it by hand:

```bash
cd infra/tcluster-cluster-core
uv sync
```

### AWS credentials not found

Run the command through ESC:

```bash
# Wrong: no credentials in the shell
kubectl get nodes

# Right: ESC provides credentials and the kubeconfig
esc run <org>/tcluster/dev -- kubectl get nodes
```

### Stack not found

Create the stack and its config from the example:

```bash
cd infra/tcluster-cluster-core
pulumi stack init <org>/tcluster-cluster-core/dev
cp Pulumi.example.yaml Pulumi.dev.yaml
```

### `<org>/tcluster/dev` fails to open

It reads the kubeconfig from the cluster-core stack. Until that stack has been deployed, use
`<org>/tcluster/default`.

## Next Steps

- [Architecture](01-architecture.md): how the layers fit together
- [Operations](03-operations.md): deploy, update and destroy stacks
- [Accessing Services](05-accessing-services.md): reach what runs on the cluster
