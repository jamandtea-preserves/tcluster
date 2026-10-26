# Tailscale Setup for Your Organization

Tailscale is the private access layer for this distribution. Your organization supplies its own
tailnet, policy and operator credentials. Example hostnames and `tag:k8s` are reusable names,
not dependencies on Jam & Tea's tailnet.

## Operator Configuration

The platform stack passes `networking.tailscale` to the networking component. This release
aligns the chart, operator image and proxy image at **1.94.2**, the operator image version already
chosen in the source. It corrects the older chart default and floating proxy tag rather than
upgrading the whole distribution.

1. Set up your organization's tailnet and MagicDNS.
2. Define operator and proxy tags and access policy. Follow the prerequisites in the upstream
   [operator installation guide](https://tailscale.com/docs/kubernetes-operator/install-operator)
   for your chosen version, including OAuth scopes and tag ownership.
3. Create a dedicated operator OAuth client for this cluster. Supply its credentials through
   your own ESC environment or Pulumi config:

   ```bash
   pulumi -C infra/tcluster-cluster-platform config set tailscale_oauthClientId <client-id>
   pulumi -C infra/tcluster-cluster-platform config set --secret tailscale_oauthClientSecret
   ```

   The second command prompts for the secret. Keep it out of shell history, example files and git.
4. Copy `Pulumi.example.yaml`, retain `networking.tailscale_enabled: true`, and review its nested
   `tailscale` settings. Supply credentials as well as the flag: the component skips operator
   creation when credentials are absent.

Helm values follow the [pinned chart configuration](https://github.com/tailscale/tailscale/blob/v1.94.2/cmd/k8s-operator/deploy/chart/values.yaml).
The chart owns the operator service account and RBAC. CPU affinity is under `operatorConfig`;
the example prefers ARM without requiring it. Advanced proxy customization uses ProxyClass
resources, not unsupported extra Helm values.

## Tailnet Policy

Merge a suitably scoped policy into your existing policy. This minimal example shows tag
ownership and a human group permitted to reach the web services. Replace the example member
and review it against your access model:

```json
{
  "groups": {"group:cluster-operators": ["operator@example.com"]},
  "tagOwners": {
    "tag:k8s-operator": ["autogroup:admin"],
    "tag:k8s": ["tag:k8s-operator"]
  },
  "acls": [
    {"action": "accept", "src": ["group:cluster-operators"], "dst": ["tag:k8s:80,443"]}
  ]
}
```

The OAuth client's operator tag must own the tags assigned to proxies. Service manifests
explicitly use `tailscale.com/tags: tag:k8s`. Change those annotations, operator/proxy defaults
and policy together if you choose other tags. See upstream
[tag customization](https://tailscale.com/docs/kubernetes-operator/reference/tags).

This group reaches administrative dashboards as well as APIs. Bifrost's example has no client
authentication and can expose prompts and provider configuration. Phoenix can hold full prompt
traces when instrumented. Use separate tags/grants or application authentication when these
audiences differ; broad tailnet membership is not that separation.

## Hostnames and Cluster Access

`tailscale.com/hostname` on each private Service supplies its MagicDNS name. Rename them to
avoid collisions with other clusters in your tailnet. Update Homepage links and its Host
allowlist at the same time. [Accessing Services](05-accessing-services.md#hostnames) lists the
files and defaults. Clients need a tailnet connection and permission under its policy.

Short `http://` MagicDNS URLs travel over the encrypted tailnet. They do not configure browser
HTTPS or public access; use an appropriate private FQDN/TLS setup if your application needs it.

The snapshot enables the API-server proxy through `api_server_proxy_mode: "true"`. Reaching
it does not grant Kubernetes administrator rights: review the upstream API-server proxy setup
and Kubernetes RBAC separately. Disable it if you only need private Services.

The old `TclusterClusterTailnetServices` component is disabled. Individual GitOps Services
and the ArgoCD stack provide the active private endpoints.

## Optional Exit Node

An exit node is not required for private service access. Its ArgoCD Application is retained at
`gitops/examples/tailscale-exit-node/application.yaml`, outside the auto-discovered cluster
applications. Opt in only if you want that routing behavior. Its separate `tag:k8s-exit` needs
ownership and exit-node approval policy. Ordinary private access does not enable this example.

## Verification

After deploying in your own account, check the operator in the Tailscale admin console, list
deployments in the `tailscale` namespace, inspect operator logs, and confirm each Service has a
tailnet address. Test from both an allowed and a disallowed client. For resolution failures,
check MagicDNS, tag ownership, OAuth scopes and collisions before changing public DNS.
