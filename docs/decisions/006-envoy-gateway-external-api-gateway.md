# 006 - Envoy Gateway as External API Gateway

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Accepted
- **Created:** 2026-01-30
- **Last modified:** 2026-06 (rewritten for publication)

> **Snapshot 2026-06. Implemented:** the Bedrock route through `aws-sigv4-proxy` with IRSA, credential-injection routes for third-party API-key services, and an `apiKeyAuth` SecurityPolicy on the gateway routes. The published tree keeps only the Bedrock example, in `gitops/services/external-apis/`. **Designed, not built:** TC-006-06 (developer documentation). Task list frozen at archive.

## Summary

Use Envoy Gateway, already deployed for HTTPS ingress, as a small API gateway in front of external services. Applications call the gateway without holding the external service's credentials. The gateway authenticates the client, then adds the upstream credential: a header for API-key services, a SigV4 signature for AWS.

## Context

LLM traffic (OpenAI-compatible chat, completions, embeddings) goes through the cluster's LLM gateway, LiteLLM or Bifrost ([009](009-bifrost-and-mlflow-deployment.md)). Two other needs did not fit there:

1. **Bedrock Titan Image Generator v2 advanced features.** LiteLLM's `/v1/images/generations` handles basic text-to-image, but not `BACKGROUND_REMOVAL`, `INPAINTING`, `OUTPAINTING`, `IMAGE_VARIATION` or `COLOR_GUIDED_GENERATION`. We tested `extra_body`; LiteLLM ignored it.
2. **Third-party API-key SaaS** (for example a text-to-speech API). Developers needed them without each application holding the key.

Putting keys in applications spreads them across repos and machines. Each service also authenticates differently, and there was no single point for observability or rate limits.

### Why Envoy Gateway

It was already running. Extending it reuses existing infrastructure, keeps upstream credentials inside the cluster (synced from Pulumi ESC by External Secrets), gives one hostname pattern (`<service>.dev.example.com`), and gives one place for metrics and limits.

## Design

### Two upstream authentication patterns

**Pattern 1: API-key header injection.** Most SaaS APIs take a static key in a header (`x-api-key`, `Authorization: Bearer ...`, `Authorization: Basic ...`, `Authorization: Token ...`). The gateway can add it.

**Pattern 2: AWS SigV4 signing.** AWS services need a signature computed over the method, path, headers, body and timestamp. A header filter cannot do that.

```
API-key service:
  client (no upstream key) -> Envoy Gateway (client auth, injects upstream key) -> api.vendor.example

AWS service:
  client (no AWS creds) -> Envoy Gateway (client auth, routing) -> aws-sigv4-proxy (signs, IRSA) -> Bedrock
```

### Options for header injection

- **A. BackendTrafficPolicy with a secret reference.** Pure configuration if supported; support was unclear when we started.
- **B. EnvoyPatchPolicy.** Full access to Envoy config through JSON patches, but complex and brittle, and reading the value from a secret was still unclear.
- **C. A small auth proxy** (nginx or a Go service) reading keys from Secrets. Flexible and well understood, but another service to run.

Research (TC-006-01) found a fourth option that made A-C unnecessary: Envoy Gateway's `HTTPRouteFilter` supports `credentialInjection` from a Secret.

### Options for SigV4

- **A. Envoy's native `aws_request_signing` filter.** Not exposed through the Gateway API; would need EnvoyPatchPolicy.
- **B. [aws-sigv4-proxy](https://github.com/awslabs/aws-sigv4-proxy)** as a cluster service, with IRSA for credentials. AWS-maintained, simple, one small pod.
- **C. A Lambda function URL.** No pods, but cold-start latency and more AWS resources.

### Alternatives considered

- **Knative Serving** for scale-to-zero proxies: a heavy dependency for a few routes, and we had already avoided Knative for KServe ([004](004-inference-service-lifecycle.md)).
- **Kong or Ambassador:** more features than needed, and a second gateway to run.
- **A service mesh (Istio):** much heavier, designed for service-to-service traffic, weak at external egress auth.

## Decision

1. **Every public route requires client authentication.** An Envoy Gateway `SecurityPolicy` with `apiKeyAuth` targets each HTTPRoute on the public listener. Clients send `X-API-Key`.
2. **API-key services:** native Envoy Gateway, an `HTTPRouteFilter` with `credentialInjection`. The upstream key comes from Pulumi ESC through an ExternalSecret.
3. **AWS services (Bedrock):** `aws-sigv4-proxy` with IRSA. No AWS keys anywhere.
4. **Pass-through.** Clients use the upstream API's native format; the gateway handles only authentication.
5. **One hostname per service** under a wildcard certificate: `bedrock.dev.example.com`, `tts.dev.example.com`.
6. **Not for LLM traffic.** Chat, completion and embedding calls go through the LLM gateway. The Bedrock route exists for the Titan Image v2 features LiteLLM does not expose.

### The pattern: auth on every public route

The cluster's access policy is that admin UIs and model endpoints are reachable only on the tailnet, and the only public routes are gateway routes with authentication.

What ran was simpler than what we recommend. There was one shared gateway key: the `gateway-api-key` Secret, synced from Pulumi ESC, holds a single entry with the client ID `default`. No route had a rate limit. The SigV4 proxy's IRSA role allowed `bedrock:InvokeModel`, `InvokeModelWithResponseStream`, `Converse` and `ConverseStream` on all resources (`Resource: "*"`). The SecurityPolicy named each route in `targetRefs`.

The points below are recommendations added for publication, not a description of what ran:

- **Attach the SecurityPolicy to every route**, and check it whenever a route is added. A route outside the policy's `targetRefs` is an open, credential-injecting proxy to a paid API. A policy attached to the Gateway, with route-level exceptions only where needed, fails closed.
- **One key per client**, not the one shared key we used. `apiKeyAuth` reads a Secret whose keys are client IDs and whose values are API keys, so per-client keys cost one line each. A leaked key can then be revoked without touching every other client, and logs show who called what.
- **Rotate keys** on a schedule and when a client goes away.
- **Rate-limit** each route with a `BackendTrafficPolicy`, so a leaked key cannot run up an unbounded bill.
- **Scope the IRSA role** to `bedrock:InvokeModel` on the models the route needs, not invoke on `*` as ours was.

### Worked example: Bedrock

From `gitops/services/external-apis/base/`:

```yaml
# bedrock/deployment.yaml (excerpt): the signer, running as an IRSA service account
spec:
  serviceAccountName: aws-sigv4-proxy   # annotated with eks.amazonaws.com/role-arn
  containers:
  - name: proxy
    image: public.ecr.aws/aws-observability/aws-sigv4-proxy:1.11.1
    args:
    - --name=bedrock
    - --region=us-east-1
    - --host=bedrock-runtime.us-east-1.amazonaws.com
    ports:
    - containerPort: 8080
---
# bedrock/httproute.yaml: public hostname on the gateway's HTTPS listener
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: bedrock
  annotations:
    external-dns.alpha.kubernetes.io/hostname: bedrock.dev.example.com
spec:
  parentRefs:
  - name: tcluster-gateway
    namespace: envoy-gateway-system
    sectionName: https
  hostnames:
  - bedrock.dev.example.com
  rules:
  - backendRefs:
    - name: aws-sigv4-proxy
      port: 8080
---
# gateway-auth/security-policy.yaml: client auth on the route
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: SecurityPolicy
metadata:
  name: external-apis-auth
spec:
  targetRefs:
  - group: gateway.networking.k8s.io
    kind: HTTPRoute
    name: bedrock
  apiKeyAuth:
    credentialRefs:
    - group: ""
      kind: Secret
      name: gateway-api-key
    extractFrom:
    - headers:
      - X-API-Key
```

A `BackendTrafficPolicy` raises the request timeout on this route to 300 seconds, because image generation is slow.

### Worked example: a third-party API-key SaaS

Not shipped in the published tree. The shape, with placeholder names:

```yaml
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: Backend
metadata:
  name: tts-api
spec:
  endpoints:
  - fqdn:
      hostname: api.vendor.example
      port: 443
---
apiVersion: gateway.networking.k8s.io/v1alpha3
kind: BackendTLSPolicy        # verify the upstream's certificate
metadata:
  name: tts-tls
spec:
  targetRefs:
  - group: gateway.envoyproxy.io
    kind: Backend
    name: tts-api
  validation:
    wellKnownCACertificates: System
    hostname: api.vendor.example
---
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: HTTPRouteFilter
metadata:
  name: tts-auth
spec:
  credentialInjection:
    header: x-api-key           # whatever header the vendor expects
    overwrite: true
    credential:
      valueRef:
        name: tts-credentials   # Secret synced by an ExternalSecret
---
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: tts
spec:
  parentRefs:
  - name: tcluster-gateway
    namespace: envoy-gateway-system
    sectionName: https
  hostnames:
  - tts.dev.example.com
  rules:
  - filters:
    - type: ExtensionRef
      extensionRef:
        group: gateway.envoyproxy.io
        kind: HTTPRouteFilter
        name: tts-auth
    backendRefs:
    - group: gateway.envoyproxy.io
      kind: Backend
      name: tts-api
```

Add `tts` to the SecurityPolicy's `targetRefs` in the same change.

## Consequences

- Applications hold one gateway key instead of one key per vendor. Upstream keys live in one secret store and rotate without touching applications.
- Bedrock access needs no AWS credentials outside the cluster.
- The gateway becomes a spend path to paid APIs. Its security depends on every public route staying inside the auth policy, which is why the policy and the route belong in the same review.
- One extra pod (the SigV4 proxy) and one namespace. The proxy exposes no metrics; observability comes from Envoy Gateway route metrics.

## Tasks

Task list frozen at archive; open items were not carried out.

| Task | Status at archive |
|---|---|
| TC-006-01 Research header injection from secrets | Done: `HTTPRouteFilter` `credentialInjection` |
| TC-006-02 Research SigV4 in Envoy Gateway | Done: not exposed; use `aws-sigv4-proxy` |
| TC-006-03 Prototype an API-key SaaS route | Done |
| TC-006-04 Prototype the Bedrock route | Done; `COLOR_GUIDED_GENERATION` and `BACKGROUND_REMOVAL` validated |
| TC-006-05 GitOps structure under `gitops/services/external-apis/` | Done |
| TC-006-06 Developer documentation | Not done |

## What Happened Next

The gateway stayed a handful of pass-through routes and needed little attention after TC-006-05. One Bedrock detail worth knowing before debugging a 400 through the proxy: newer Bedrock models must be called by their `us.`-prefixed cross-region inference profile ID, not the bare model ID.
