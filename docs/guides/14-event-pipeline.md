# Event Pipeline

> Snapshot: June 2026. Restored for the release with placeholders in place of the original
> endpoints, bucket and image. The manifests render; this exact templated form was not deployed.

How structured event data gets from producers to S3 for analytics. The pipeline is deliberately
small: one Go service of about a hundred lines, one Bento config, a Redis stream and a bucket.

- **Use Grafana** for metrics, traces and log lines.
- **Use the event pipeline** for everything else you want to query later: application sessions,
  job lifecycles, bulk analytics.

## How It Fits Together

```
External producers (clients, local dev)
       │
       │  POST /v1/events  (X-API-Key)
       ▼
┌───────────────────┐
│  event-bridge     │  events.dev.example.com (public, behind a SecurityPolicy)
│                   │  event-bridge.event-bridge.svc (in-cluster)
│  validates JSON   │
│  requires source  │
│  XADD, returns 202│
└────────┬──────────┘
         │  stream: events:ingest
         ▼
┌───────────────────┐     In-cluster producers
│  Redis            │ ◀── XADD to stream jobs:events (direct)
│  (ElastiCache)    │
└────────┬──────────┘
         │  consumer group: bento-s3
         ▼
┌───────────────────┐
│  bento-receiver   │  parses JSON, adds received_at,
│  (redis_streams)  │  batches 50 events or 5 s, writes NDJSON
└────────┬──────────┘
         ▼
   S3: example-tcluster-events-dev
```

| Stream | Producer | Used for |
|---|---|---|
| `events:ingest` | event-bridge, from HTTP | Anything outside the cluster, or anything that prefers HTTP |
| `jobs:events` | In-cluster services, by direct `XADD` | Job lifecycle events from our image-generation platform |

The first version had Bento accept HTTP directly and answer only after its S3 output
acknowledged. A producer therefore waited on the batch flush: with a 30 s batch period, a client
with a 10 s timeout failed. Shortening the batch helped; putting a Redis stream in between removed
the wait, so the HTTP path returns as soon as Redis has the event, and in-cluster producers skip
HTTP altogether. The same change added `group_by_value`, after batches that mixed sources wrote
events under the wrong source prefix, and `maxUnavailable: 0`, after a rollout dropped events
between the old pod stopping and the new one becoming ready.

## What You Supply

| Placeholder | Where | Value |
|---|---|---|
| `<REDIS_ENDPOINT>` | both Deployments | `pulumi stack output cache_endpoint` in `infra/tcluster-cloud-persistence` |
| `example-tcluster-events-dev` | `bento-receiver` Deployment, `cloud-core`, the IRSA policy in `cluster-platform` | Your bucket name. S3 names are global |
| `<ACCOUNT_ID>` | `bento-receiver` ServiceAccount | Your AWS account, for the `bento-s3-write` role that `cluster-platform` creates |
| `events.dev.example.com` | `event-bridge` HTTPRoute | Your public hostname |
| `ghcr.io/your-org/event-bridge` | `event-bridge` dev overlay | An image you build from [`services/event-bridge`](../../services/event-bridge/) |
| `secrets.gateway.api-key`, `secrets.github.*` | ExternalSecrets | Keys in your ESC environment: the gateway client key and GHCR pull credentials |

Both services are discovered by the `dev-services` ApplicationSet. Until you build and push the
event-bridge image, its pod will sit in `ImagePullBackOff`; delete its `overlays/dev` directory if
you do not want it.

## Sending Events

An event is one JSON object with a `source` field. The rest of the schema belongs to the producer.
This is the envelope we used:

```json
{
  "source": "my-app",
  "timestamp": "2026-04-16T14:32:07.123Z",
  "event_type": "session/start",
  "session_id": "ses_x1y2z3",
  "payload": { "player_count": 4 }
}
```

`source` becomes the S3 path prefix. `timestamp` (RFC 3339) sets the date partition; without it,
Bento uses the time it received the event. The body limit is 1 MB.

```bash
curl -X POST https://events.dev.example.com/v1/events \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $API_KEY" \
  -d '{"source":"test","timestamp":"2026-04-16T00:00:00Z","event_type":"test/ping"}'
# 202 Accepted
```

From inside the cluster, post to `http://event-bridge.event-bridge.svc/v1/events`. No key is
needed there.

## Security

- The public route is protected only by the Envoy Gateway `SecurityPolicy` and one shared key.
  event-bridge itself authenticates nothing.
- Inside the cluster, any pod that can reach the Service or Redis can write events. Add a
  NetworkPolicy if that is too open for you.
- The Redis connection is plain `redis://`, without TLS or auth, inside the VPC.
- Events land in S3 as sent. Do not put secrets or personal data in them unless the bucket's
  access and retention are set up for it.

## S3 Layout

```
s3://example-tcluster-events-dev/
├── my-app/2026/04/16/<uuid>.ndjson
├── test/2026/04/16/<uuid>.ndjson
└── ...
```

The path is `{source}/{year}/{month}/{day}/{uuid}.ndjson`. Each file holds one batch for one
source, one event per line. Bento adds `received_at` and `partition` to every event. The bucket's
lifecycle rules are set in `infra/tcluster-cloud-core`.

## Querying

DuckDB reads the files in place:

```sql
SELECT source, event_type, count(*)
FROM read_ndjson_auto('s3://example-tcluster-events-dev/**/*.ndjson', union_by_name=true)
GROUP BY source, event_type
ORDER BY count(*) DESC;
```

DuckDB needs AWS credentials; `esc run <org>/tcluster/default -- duckdb` supplies them.

## Checking It Works

```bash
# 1. Both services are running
just kubectl get pods -n event-bridge
just kubectl get pods -n bento-receiver

# 2. Send a test event (see above), then look at the stream
just kubectl run rc --rm -it --restart=Never --image=redis:7-alpine -- \
  redis-cli -h <REDIS_ENDPOINT> XLEN events:ingest

# 3. After about five seconds, look in S3
aws s3 ls s3://example-tcluster-events-dev/test/ --recursive | tail -5
```

## When Events Do Not Arrive

1. **event-bridge logs.** Is it receiving requests and writing to Redis? A 400 means the body was
   not valid JSON or had no `source`.
2. **Bento logs.** Is it consuming and writing to S3? An access error here usually means the IRSA
   role annotation or the bucket name is wrong.
3. **Consumer group.** `redis-cli -h <REDIS_ENDPOINT> XINFO GROUPS events:ingest` should show
   `bento-s3` on both streams. If it is missing, restart the Bento pod; it creates the group on
   startup.

The Bento ConfigMap is generated by Kustomize with a content hash, so a config change rolls the
pod. We added that after a config edit silently did nothing.

## Files

| File | What it is |
|---|---|
| `services/event-bridge/main.go` | The HTTP-to-Redis bridge |
| `gitops/services/event-bridge/` | Its manifests: route, `SecurityPolicy`, secrets |
| `gitops/services/bento-receiver/base/config.yaml` | The Bento pipeline: Redis Streams to S3 |
| `gitops/services/bento-receiver/` | Bento's manifests |
| `infra/tcluster-cloud-core/__main__.py` | The events bucket and its lifecycle |
| `infra/tcluster-cluster-platform/__main__.py` | The `bento-s3-write` IRSA role |
