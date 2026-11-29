# event-bridge

A small Go service: `POST /v1/events` takes one JSON object with a `source` field and appends it
to the Redis stream `events:ingest`. It returns 202 as soon as Redis accepts the write. Bento
reads the stream and writes to S3. The whole path is described in
[the event pipeline guide](../../docs/guides/14-event-pipeline.md).

| Variable | Default | Meaning |
|---|---|---|
| `REDIS_ENDPOINT` | `localhost` | Redis host |
| `REDIS_PORT` | `6379` | Redis port |
| `PORT` | `8080` | HTTP listen port |

No image is published for this service. Build and push your own, then set the image in
`gitops/services/event-bridge/overlays/dev/kustomization.yaml`:

```bash
docker build -f Containerfile -t ghcr.io/your-org/event-bridge:<tag> .
docker push ghcr.io/your-org/event-bridge:<tag>
```

The original team built it in GitHub Actions on every push to `main` and deployed the `latest`
tag. This release asks for an explicit tag instead.

The service does no authentication of its own. The public route is protected by an Envoy Gateway
`SecurityPolicy`; inside the cluster, any pod that can reach the Service can post events.
