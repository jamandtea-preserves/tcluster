# Homepage Portal

Homepage is a private directory of the services in this release. It uses the existing
`ghcr.io/gethomepage/homepage:v1.11.0` snapshot image and is discovered by the service
ApplicationSet through `gitops/services/homepage/overlays/dev`.

The example links to Bifrost, Phoenix, MLflow, ArgoCD and Argo Workflows using their example
MagicDNS names. Replace those names for your own tailnet and remove links to services you
choose not to run.

## Configuration

- `base/config/services.yaml`: the static service links.
- `base/config/settings.yaml`: title and appearance.
- `base/tailscale-service.yaml`: the portal's MagicDNS hostname, `tcluster` by default.
- `base/deployment.yaml`: `HOMEPAGE_ALLOWED_HOSTS`. Update this when changing the portal's
  hostname, including any fully qualified name you use. The Pod IP entry permits health probes.

These paths are under `gitops/services/homepage/`. Kustomize generates the configuration
ConfigMap. After editing, render `gitops/services/homepage/overlays/dev`, then commit to your
own GitOps repo.

## Access and Disclosure

The external service is a Tailscale LoadBalancer. There is no public HTTPRoute. The separate
ClusterIP service is for in-cluster access; this example does not install NetworkPolicies.

Homepage v1.11.0 has no login boundary in this example. Tailnet policy must restrict who can
reach it. The Host allowlist is a request check, not authentication. Follow the upstream
[installation guidance](https://gethomepage.dev/installation/) for the version you adopt.

This is a static portal: no Kubernetes discovery, metrics widgets, API widgets, bookmarks or
credentials are configured. The pod has no additional RBAC and does not mount a service-account
token. It publishes no internal account-console or customer links.

If you add discovery or widgets, review the information and credentials they expose to portal
users. A portal can reveal endpoints, health and operational structure without containing a
secret. Keep it private and review its ConfigMap with the rest of your configuration.
[Tailscale setup](10-tailscale.md) covers adopting the network boundary.
