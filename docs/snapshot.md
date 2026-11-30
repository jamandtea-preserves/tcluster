# Snapshot Versions and Deployment Updates

This is a source snapshot of the cluster as it stood in June 2026, with release preparation
changes made in October and November 2026. It preserves the design and operating record. It is not a current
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

## Floating References

The source snapshot was not a fully frozen set of image digests. Two sets of images that floated
are now pinned to the nearest tagged releases; two settings still need an explicit value from you:

| Location | What to review |
|---|---|
| `gitops/platform/kserve-runtimes/` | No longer floating, but not what ran. The cluster used SGLang `dev` and vLLM `nightly` for then-new model support. The release pins the first tagged versions with that support, by digest: SGLang `v0.5.10` and vLLM `v0.17.0`. The original team did not run these exact builds; validate them, or choose current versions, before deploying. |
| `gitops/platform/kserve/kserve-standalone.yaml` | No longer floating, but not what ran. The cluster used a build of upstream main from 2026-01-27, between the v0.16.0 and v0.17.0 releases, with `latest` controller and helper images; no release reproduces it. The release replaces it with the standalone overlay built from the v0.17.0 tag, images pinned to the v0.17.0 release by digest. It adds one resource the old file lacked, a default `ClusterStorageContainer`. The original team did not deploy this file; validate it, or build from a current release, before adopting KServe. The `version` value in the Pulumi config is a label and does not change what is installed. |
| `infra/tcluster-cluster-platform/__main__.py` | Monitoring falls back to a chart range when explicit config is missing. The example specifies an exact chart version; keep it explicit. |
| `infra/tcluster-cluster-core/` | Supply an explicit supported Kubernetes version in your stack configuration. |

The pinned builds are substitutes, named as such. They are not the tested historical system.

## Known Vulnerabilities in the Pinned Dependencies

When it was published (November 2026), GitHub's dependency scanning reported 57 known
vulnerabilities in this repository. All of them are in the Python lockfiles (`uv.lock`) of the
five Pulumi stacks under `infra/`: the libraries Pulumi uses on the operator's machine, not software
deployed into the cluster.

| Severity | Alerts | What |
|---|---|---|
| Critical | 3 (one advisory, in three stacks) | `certifi` 2026.2.25 bundles emSign root certificates whose intermediate CA keys were compromised ([GHSA-6q48-6c7w-9gw2](https://github.com/advisories/GHSA-6q48-6c7w-9gw2)). A program that trusts this bundle could accept a forged certificate, for example for the AWS or Pulumi Cloud endpoints a stack talks to. Fixed in 2026.10.18 |
| High | 14 | `urllib3` 2.6.3, four advisories (fixed in 2.8.0); `protobuf` 5.29.5 in the two cloud stacks (fixed in 5.29.6) |
| Moderate and low | 40 | `pip`, `opentelemetry-api`, `idna`, `requests`, `urllib3` |

Before running any stack, update its lockfile and preview the result:

```bash
cd infra/<stack>
uv lock --upgrade-package certifi --upgrade-package urllib3 --upgrade-package protobuf
pulumi preview
```

`uv lock --upgrade` updates everything instead. The scan does not cover container images or Helm
charts, which make up most of what would run in the cluster. Scan those too, with a tool such as
[Trivy](https://github.com/aquasecurity/trivy), before deploying anything.

## Release Preparation Changes

- LiteLLM, its dedicated dashboard, test recipe and IAM role are excluded. Bifrost is the gateway.
- Phoenix stays as an opt-in example under `gitops/examples/phoenix`. Its presence does not imply established team usage or
  automatic gateway trace export.
- Homepage is a static private portal without the original account/endpoint inventory,
  discovery, cluster API permissions or credentials.
- Tailscale chart and image versions align at the existing operator image version 1.94.2;
  tags and operator settings are configurable. The exit-node example is opt-in.

These changes still need an adopter's runtime validation. This archive carries no maintenance
or security-update commitment.
