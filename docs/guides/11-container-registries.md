# Container Registries and Image Builds

Snapshot: June 2026.

tcluster uses two container registries: AWS ECR for images the cluster pulls, and GitHub Container
Registry (GHCR) for CI artifacts that live next to their source repo. Images are built locally, in
GitHub Actions, or in the cluster with Argo Workflows and a shared BuildKit daemon.

Placeholders: `<aws-account-id>`, `<region>` (the cluster's region), `<org>` (your Pulumi or GitHub
organization).

## When to Use Which Registry

| Use case | Registry | Why |
|---|---|---|
| Images pulled often by cluster workloads | **ECR** | Same-region pulls; EKS nodes authenticate natively |
| Large images (over 1 GB) | **ECR** | Pulls stay inside the region instead of crossing the internet each time |
| Images built by GitHub Actions for GitHub CI | **GHCR** | Lives next to the source repo |
| Upstream open-source images | **Pull directly** | No need to mirror what you don't build |

Examples:

- **ECR**: large devcontainer images, application services the cluster runs, build-tool images
  used by workflows.
- **GHCR**: test containers built and used mostly by GitHub Actions.
- **Either**: images built in GitHub Actions but pulled often by Argo Workflows. ECR is faster for
  the cluster.

## ECR

ECR repositories are infrastructure, created by the `tcluster-cloud-core` stack from a list in its
config. Give each application image its own repository.

### Adding a Repository

1. Add the name to `infra/tcluster-cloud-core/Pulumi.dev.yaml`:

   ```yaml
   tcluster-cloud-core:ecr_repositories:
     - tcluster-repository
     - my-app          # one ECR repository per application image
   ```

2. Deploy:

   ```bash
   pulumi -C infra/tcluster-cloud-core up
   ```

3. Read the registry URL:

   ```bash
   pulumi -C infra/tcluster-cloud-core stack output ecr_registry
   # <aws-account-id>.dkr.ecr.<region>.amazonaws.com
   ```

The full image reference is `<registry>/<repository>:<tag>`.

### Repository Settings

The `tcluster-cloud-ecr` component creates each repository with:

- **Scan on push**: basic vulnerability scanning.
- **Lifecycle policy**: keeps the last 50 images tagged `v*` or `sha-*` and expires untagged
  images after one day.
- **Mutable tags by default.** The component accepts `image_tag_mutability: IMMUTABLE`; use it for
  anything you deploy from, and tag with a git SHA or a semver either way.
- **Force delete on** (set by the stack, a dev setting), so `pulumi destroy` removes repositories
  that still hold images.

## Building Images

### Locally

```bash
REGISTRY=$(pulumi -C infra/tcluster-cloud-core stack output ecr_registry)

# Log in (the token is valid for 12 hours)
esc run <org>/tcluster/default -- sh -c \
  "aws ecr get-login-password | podman login --username AWS --password-stdin $REGISTRY"

podman build -t $REGISTRY/my-app:v1.0.0 .
podman push $REGISTRY/my-app:v1.0.0
```

Docker works the same way.

### In the Cluster (Argo Workflows and BuildKit)

`gitops/services/buildkitd` runs one shared [BuildKit](https://github.com/moby/buildkit) daemon.
Workflow steps run `buildctl` and submit builds to it over TCP.

**Why a shared daemon:** the layer cache. For images of 15 GB and more, a shared cache means only
changed layers rebuild. The first build is slow; later builds are fast.

| Setting | Value |
|---|---|
| Endpoint | `tcp://buildkitd.buildkitd:1234` |
| Image | `moby/buildkit:v0.21.1`, running privileged (the `-rootless` image is the alternative) |
| Cache | 100 Gi `gp3` PVC at `/var/lib/buildkit`, kept across restarts |
| Placement | x86 (`amd64`) nodes, pinned to the cache volume's availability zone |
| Rollout | `Recreate`, because BuildKit holds a lock on the cache volume |

BuildKit runs privileged because the rootless image could not run Nix builds: inside its user
namespace, Nix's build users cannot `chmod` root-owned files, and disabling build users trips
Nix's `/homeless-shelter` purity check instead. The cost is that anyone who can reach the
daemon and submit a build has root on the node. The daemon has no tailnet hostname or public
route; if your builds do not need Nix, use the `-rootless` image.

The zone pin exists because EBS volumes live in one availability zone. If the pin becomes a
problem, move the cache to EFS. `docs/runbooks/` has the details.

An Argo Workflows step that builds and pushes to ECR:

```yaml
- name: build-and-push
  container:
    image: moby/buildkit:v0.21.1
    command: [buildctl]
    args:
    - --addr
    - tcp://buildkitd.buildkitd:1234
    - build
    - --frontend=dockerfile.v0
    - --local
    - context=/workspace
    - --local
    - dockerfile=/workspace
    - --output
    - type=image,name=<aws-account-id>.dkr.ecr.<region>.amazonaws.com/my-app:$(TAG),push=true
```

**Push credentials.** The daemon pushes with AWS credentials from its pod identity. Its
ServiceAccount is annotated for an IRSA role named `tcluster-dev-cluster-buildkitd`, which the
Pulumi stacks in this repo do not create. Create it yourself with ECR push actions
(`ecr:InitiateLayerUpload`, `ecr:UploadLayerPart`, `ecr:CompleteLayerUpload`, `ecr:PutImage`,
`ecr:BatchCheckLayerAvailability`, plus `ecr:GetAuthorizationToken`) limited to the repositories
you build into.

**Who can build.** The daemon listens on plain TCP inside the cluster. Before more than one team
shares it, add:

- a NetworkPolicy that admits only the namespaces that run builds (`argo-workflows`, for
  example);
- BuildKit's mTLS (`--tlscacert`, `--tlscert`, `--tlskey` on both daemon and client), so a client
  must hold a certificate to submit a build.

### GitHub Actions

- **To GHCR:** `docker/build-push-action` with `ghcr.io/<org>/<repo>:<tag>`. No extra setup.
- **To ECR:** `aws-actions/configure-aws-credentials` (with OIDC, not stored keys) and
  `aws-actions/amazon-ecr-login`, then `docker/build-push-action` with the ECR reference.

## Pulling Images

### From ECR

EKS nodes pull from ECR in the same account through the node IAM role, so no `imagePullSecret`
is needed:

```yaml
image: <aws-account-id>.dkr.ecr.<region>.amazonaws.com/my-app:v1.0.0
```

### From GHCR

Private GHCR images need an `imagePullSecret` holding a GitHub token with `read:packages`.

`gitops/services/argo-workflows/base/ghcr-pull-secret.yaml` shows the pattern: an
`ExternalSecret` that reads a GitHub user and token from Pulumi ESC and templates them into a
`kubernetes.io/dockerconfigjson` Secret named `ghcr-pull`. Reference it from the ServiceAccount
your pods run as:

```yaml
apiVersion: v1
kind: ServiceAccount
metadata:
  name: my-workflow-runner
imagePullSecrets:
- name: ghcr-pull
```

To pull from GHCR in another namespace, copy the `ExternalSecret` there. Use a token that can only
read packages: a fine-grained token, or a GitHub App installation token.

## Notes

- **Model weights don't go in images.** The EFS model cache holds them; a model downloads once and
  every GPU pod reads it ([Model Cache](08-model-cache.md)).
- **Keep ECR in the cluster's region.** Cross-region pulls are slower and cost transfer.
- **BuildKit runs on the x86 CPU node group** (`cpu-general`).
