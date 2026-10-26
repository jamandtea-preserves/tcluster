# External API Gateway

Snapshot: June 2026.

This guide covers the pattern we used to give cluster workloads and outside clients access to
third-party APIs without handing them the vendor's credentials. The gateway injects the
credential; the client only proves it is allowed to use the gateway.

Two auth patterns cover most vendors:

| Vendor auth | Gateway mechanism | Example in this guide |
|---|---|---|
| AWS SigV4 | An `aws-sigv4-proxy` Deployment signs each request with IRSA credentials | AWS Bedrock Runtime (shipped in `gitops/services/external-apis`) |
| Static API key or basic auth | Envoy Gateway `HTTPRouteFilter` with `credentialInjection` adds the vendor header | A third-party API-key SaaS, e.g. a TTS API (pattern only; not shipped) |

Both sit behind the same client-facing check: a `SecurityPolicy` with `apiKeyAuth` on the
HTTPRoute.

> **LLM access:** use Bifrost for chat and completion models. The Bedrock route here is
> for Bedrock Runtime features the LLM gateways don't expose, such as the image-generation task
> types shown below.

## How It Works

**SigV4 services (Bedrock).** The HTTPRoute sends traffic to an `aws-sigv4-proxy` Deployment.
Its ServiceAccount carries an IRSA role, so the proxy signs each request with short-lived AWS
credentials and forwards it to `bedrock-runtime.<region>.amazonaws.com`. Clients send no AWS
credentials.

**API-key services.** An `ExternalSecret` syncs the vendor key from Pulumi ESC into a Kubernetes
Secret. An `HTTPRouteFilter` with `credentialInjection` reads that Secret and sets the vendor's
auth header on every request before Envoy forwards it to a `Backend` (the vendor's FQDN), with a
`BackendTLSPolicy` validating the vendor's certificate. Clients never see the vendor key.

**Client auth.** These routes are on the public gateway, so anything on the internet can reach
them. The `SecurityPolicy` in `gateway-auth/` requires an `X-API-Key` header that matches one of
the keys in the `gateway-api-key` Secret. Requests without a valid key get `401 Unauthorized`.

## Client Authentication

```bash
curl -H "X-API-Key: $GATEWAY_API_KEY" https://bedrock.dev.example.com/...
```

Envoy Gateway's `apiKeyAuth` reads a Secret in which each data key is a client ID and each value
is that client's API key. The shipped `ExternalSecret` templates a single client, `default`.
Prefer one entry per client:

```yaml
# gateway-auth/external-secret.yaml, target template
template:
  type: Opaque
  data:
    batch-jobs: "{{ .batchJobsKey }}"
    partner-app: "{{ .partnerAppKey }}"
```

With per-client keys you can revoke one caller without rotating everyone, and access logs can say
which client made a call. Rotate keys on a schedule.

## AWS Bedrock Runtime

The shipped manifests are in `gitops/services/external-apis/base/bedrock/`:

| File | Purpose |
|---|---|
| `serviceaccount.yaml` | IRSA annotation for the proxy's role (created by the `tcluster-cluster-platform` stack) |
| `deployment.yaml` | `aws-sigv4-proxy`, pointed at Bedrock Runtime in the cluster's region |
| `service.yaml` | ClusterIP in front of the proxy |
| `httproute.yaml` | Route on the shared gateway |
| `backend-traffic-policy.yaml` | 300-second request timeout, for slow image generation |

The proxy forwards any Bedrock Runtime call its role allows. The role in
`infra/components/tcluster-cluster-workload-irsa` grants the invoke and converse actions on any
model; to limit what the route exposes, narrow its `Resource` to the model ARNs you need. Bedrock
also requires model access to be enabled per account and region.

### Text to Image

The examples use Amazon Titan Image Generator v2.

```bash
curl -s -X POST "https://bedrock.dev.example.com/model/amazon.titan-image-generator-v2:0/invoke" \
  -H "X-API-Key: $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "taskType": "TEXT_IMAGE",
    "textToImageParams": {
      "text": "A Japanese garden with a red bridge over a koi pond, watercolor style",
      "negativeText": "blurry, low quality"
    },
    "imageGenerationConfig": {
      "numberOfImages": 1,
      "height": 1024,
      "width": 1024,
      "cfgScale": 8.0,
      "seed": 42
    }
  }' > /tmp/titan-response.json

jq -r '.images[0]' /tmp/titan-response.json | base64 -d > generated-image.png
file generated-image.png
# generated-image.png: PNG image data, 1024 x 1024, 8-bit/color RGB
```

Supported sizes include 512x512, 1024x1024, 1280x720, 720x1280, 1408x768, 768x1408, 1024x768 and
768x1024.

### Other Task Types

The request body changes with `taskType`; the route and headers stay the same.

| `taskType` | Parameters object | Notes |
|---|---|---|
| `COLOR_GUIDED_GENERATION` | `colorGuidedGenerationParams` | `colors`: 1 to 10 hex codes; optional `referenceImage` |
| `BACKGROUND_REMOVAL` | `backgroundRemovalParams` | `image`: base64 PNG or JPEG; returns a transparent PNG |
| `INPAINTING` | `inPaintingParams` | `maskPrompt` (text) or `maskImage` (black = edit) |
| `IMAGE_VARIATION` | `imageVariationParams` | `similarityStrength` 0.2 to 1.0; lower varies more |

Background removal, for example:

```bash
SOURCE_IMAGE=$(base64 -w0 source-image.png)

curl -s -X POST "https://bedrock.dev.example.com/model/amazon.titan-image-generator-v2:0/invoke" \
  -H "X-API-Key: $GATEWAY_API_KEY" \
  -H "Content-Type: application/json" \
  -d "{
    \"taskType\": \"BACKGROUND_REMOVAL\",
    \"backgroundRemovalParams\": { \"image\": \"$SOURCE_IMAGE\" }
  }" > /tmp/bg-removal.json

jq -r '.images[0]' /tmp/bg-removal.json | base64 -d > no-background.png
```

## A Third-Party API-Key SaaS

This repo does not ship a credential-injection route; we removed ours with the vendor accounts.
The pattern is five small manifests. The example assumes a TTS vendor at `api.tts-vendor.example`
that expects its key in an `x-api-key` header.

```yaml
# 1. ExternalSecret: vendor key from ESC into a Secret
apiVersion: external-secrets.io/v1
kind: ExternalSecret
metadata:
  name: tts-credentials
spec:
  refreshInterval: 1h
  secretStoreRef:
    name: esc-dev-secrets
    kind: ClusterSecretStore
  target:
    name: tts-credentials
    creationPolicy: Owner
  data:
  - secretKey: credential          # credentialInjection reads this key
    remoteRef:
      key: <your-esc-key-for-the-vendor>
---
# 2. Backend: the vendor's FQDN
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: Backend
metadata:
  name: tts-api
spec:
  endpoints:
  - fqdn:
      hostname: api.tts-vendor.example
      port: 443
---
# 3. BackendTLSPolicy: validate the vendor's certificate
apiVersion: gateway.networking.k8s.io/v1alpha3
kind: BackendTLSPolicy
metadata:
  name: tts-tls
spec:
  targetRefs:
  - group: gateway.envoyproxy.io
    kind: Backend
    name: tts-api
  validation:
    wellKnownCACertificates: System
    hostname: api.tts-vendor.example
---
# 4. HTTPRouteFilter: inject the vendor header
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: HTTPRouteFilter
metadata:
  name: tts-auth
spec:
  credentialInjection:
    header: x-api-key
    overwrite: true                # replace anything the client sent
    credential:
      valueRef:
        name: tts-credentials
---
# 5. HTTPRoute: public hostname, filter, backend
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata:
  name: tts
  annotations:
    external-dns.alpha.kubernetes.io/hostname: tts.dev.example.com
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

Then add `tts` to the `targetRefs` of the `SecurityPolicy` in `gateway-auth/security-policy.yaml`,
so the route requires a client key. A route missing from that list is open.

For vendors that use HTTP basic auth, inject an `Authorization` header instead and template the
Secret value as `Basic <base64 of key:secret>` in the ExternalSecret.

Envoy Gateway's `Backend` resource must be enabled (`extensionApis.enableBackend`), which the
`tcluster-cluster-platform` stack does.

## Setup

### Secrets

The `ExternalSecret` manifests name the ESC keys they read. Add a value for each one to the ESC
environment behind the `esc-dev-secrets` ClusterSecretStore:

- the client API key or keys for `gateway-auth/external-secret.yaml`;
- one vendor key per credential-injection route.

### Deploy

```bash
# Envoy Gateway Backend API and the Bedrock proxy's IRSA role
pulumi -C infra/tcluster-cluster-platform up

# The ApplicationSet deploys gitops/services/external-apis/overlays/dev
git add gitops/services/external-apis/
git commit -m "external-apis: add tts route"
git push
```

### Verify

```bash
just kubectl get all -n external-apis
just kubectl get backend,httproute,securitypolicy -n external-apis
just kubectl get externalsecrets -n external-apis
```

## Troubleshooting

### 401 Unauthorized

The client key is missing or wrong, or the `gateway-api-key` Secret has not synced.

```bash
just kubectl get externalsecret gateway-api-key -n external-apis
just kubectl describe securitypolicy external-apis-auth -n external-apis
```

### 403 Forbidden from the Vendor

The vendor key did not reach the request. Check that its Secret exists and has a `credential` key:

```bash
just kubectl describe externalsecret <name>-credentials -n external-apis
just kubectl get secret <name>-credentials -n external-apis -o jsonpath='{.data}' | jq 'keys'
```

### 502 Bad Gateway

The `Backend` or `BackendTLSPolicy` is misconfigured.

```bash
just kubectl describe backend <name> -n external-apis
just kubectl logs -n envoy-gateway-system -l app.kubernetes.io/name=envoy-gateway
just kubectl logs -n envoy-gateway-system \
  -l gateway.envoyproxy.io/owning-gateway-name=tcluster-gateway
```

### Bedrock SigV4 Errors

Usually the IRSA role: wrong ARN on the ServiceAccount, or a policy that doesn't allow the model.

```bash
just kubectl get pods -n external-apis -l app=aws-sigv4-proxy
just kubectl logs -n external-apis -l app=aws-sigv4-proxy
just kubectl get serviceaccount aws-sigv4-proxy -n external-apis -o yaml | grep eks.amazonaws.com
```

### DNS Not Resolving

```bash
just kubectl logs -n external-dns -l app.kubernetes.io/name=external-dns --tail=100
just kubectl get httproute <name> -n external-apis -o yaml | grep external-dns
```

### TLS Certificate Errors

The wildcard certificate should cover every route under `*.dev.example.com`.

```bash
just kubectl get certificate -n cert-manager
```

## Architecture

### API-Key Injection

```
Client (X-API-Key)                     Pulumi ESC
     │                                     │
     ▼                                     ▼
┌──────────────────┐               ┌────────────────┐
│ HTTPRoute        │               │ ExternalSecret │
│ + SecurityPolicy │               └───────┬────────┘
└────────┬─────────┘                       │
         ▼                                 ▼
┌──────────────────┐               ┌────────────────┐
│ HTTPRouteFilter  │◄──────────────│ Secret         │
│ (credential      │               │ (vendor key)   │
│  injection)      │               └────────────────┘
└────────┬─────────┘
         │ x-api-key: <injected>
         ▼
┌──────────────────┐
│ Backend (FQDN)   │
│ + TLS validation │
└────────┬─────────┘
         ▼
     Vendor API
```

### Bedrock (SigV4)

```
Client (X-API-Key)
     │
     ▼
┌──────────────────┐
│ HTTPRoute        │
│ + SecurityPolicy │
└────────┬─────────┘
         ▼
┌──────────────────┐    ┌─────────────┐
│ aws-sigv4-proxy  │◄───│ IRSA role   │
└────────┬─────────┘    └─────────────┘
         │ Authorization: AWS4-HMAC-SHA256 ...
         ▼
  Bedrock Runtime
```

## Next Steps

- [Accessing Services](05-accessing-services.md): the access policy and the tailnet
- [Bifrost Inference Gateway](12-bifrost-inference.md): LLM access, hosted and self-hosted
- [Operations](03-operations.md): managing the cluster
