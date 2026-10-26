# Snapshot Versions and Deployment Updates

This is a source snapshot of the cluster as it stood in June 2026, with release preparation
changes made in October 2026. It preserves the design and operating record. It is not a current
version recommendation or certification that the whole stack works together today.

## Why Keep the Snapshot

Keeping the source versions preserves the relationship between manifests, decisions and
incident write-ups. Updating everything introduces new behavior across Kubernetes APIs, CRDs,
controllers, inference engines, model support and telemetry. Establishing a new combination
requires integration tests and real GPU workloads.

A full update could bring security fixes, supported APIs and better hardware/model support.
It would also replace the historical reference with a new system that the original team has
not operated. This release retains the snapshot and identifies the work an adopter must do.

## Review Every Service Before Deployment

Treat deployment as an adaptation project. Review and, where needed, update **all services and
dependencies** before exposing workloads or storing real data:

- EKS/Kubernetes support, CRD APIs, GPU drivers, GPU Operator and KAI Scheduler.
- All Helm charts and images, including init containers and helpers.
- SGLang/vLLM versions, model compatibility, licenses and measured VRAM requirements.
- Tailscale, Envoy, authentication, secret handling and service permissions.
- Python dependency locks and the Nix toolchain. Updating `flake.lock` is separate from changing
  chart and service versions.

Read upstream migration notes, upgrade in dependency order, and validate rendered manifests.
Exercise actual requests, model startup/shutdown, storage, auth and telemetry on your own
infrastructure. Rendering manifests or compiling Python does not test a deployment.

## Remaining Floating References

The source snapshot was not a fully frozen set of image digests:

| Location | What to review |
|---|---|
| `gitops/platform/kserve-runtimes/` | The generic templates retain historical SGLang `dev` and vLLM `nightly` tags for then-new model support. Resolve compatible exact versions/digests before deploying. Pulling these tags today does not recreate the old binaries. |
| `gitops/platform/kserve/kserve-standalone.yaml` | The vendored upstream manifest contains `latest` controller/helper images. Review and pin them when adopting KServe; a version in Pulumi does not rewrite this local manifest. |
| `infra/tcluster-cluster-platform/__main__.py` | Monitoring falls back to a chart range when explicit config is missing. The example specifies an exact chart version; keep it explicit. |
| `infra/tcluster-cluster-core/` | Supply an explicit supported Kubernetes version in your stack configuration. |

The release does not silently substitute current builds and describe them as the tested
historical system.

## Release Preparation Changes

- LiteLLM, its dedicated dashboard, test recipe and IAM role are excluded. Bifrost is the gateway.
- Phoenix stays as an optional example. Its presence does not imply established team usage or
  automatic gateway trace export.
- Homepage is a static private portal without the original account/endpoint inventory,
  discovery, cluster API permissions or credentials.
- Tailscale chart and image versions align at the existing operator image version 1.94.2;
  tags and operator settings are configurable. The exit-node example is opt-in.

These changes still need an adopter's runtime validation. This archive carries no maintenance
or security-update commitment.
