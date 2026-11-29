# Lessons

Below is a collection of lessons learned. Yes, AI (Claude) drafted the list (but not this intro!). They come from looking over the incident reports, git logs, notes and whatnot over the months and years of running our clusters. Some are obvious, some perhaps less so.

If you truly have questions, please reach out to Aaron Farr at <farra@apache.org> or on [LinkedIn](https://www.linkedin.com/in/jaaronfarr/) or [Bluesky](https://bsky.app/profile/cautomaton.bsky.social).

## GPU Capacity

**Spot adds availability, not reliability.** More spot instance types give more chances to get a GPU, and the same risk of losing it mid-job. With no checkpointing, a two-hour training run lost to a reclaim is lost entirely. When g6e spot ran dry in April, every GPU workload stopped, because there was no other tier. ([013](decisions/013-gpu-capacity-strategy.md))

**Capacity blocks are a calendar, not a pool.** A block is pinned to one AZ, fixed in size, paid in full for its window, and cannot be extended. You learn the AZ only after buying, so subnet selection has to happen at deploy time. Name node groups with the date and plan the rotation before the end date. ([013](decisions/013-gpu-capacity-strategy.md), `infra/components/tcluster-cluster-eks/`)

**A paid block can sit idle.** EKS applies Cluster Autoscaler discovery tags to managed node groups by default, so the autoscaler scaled our reserved A100 group down. Skipping the tags in code was not enough; set `k8s.io/cluster-autoscaler/enabled=false` explicitly. At the same time, wrong VRAM annotations kept the pools that should have used the A100 off it. Watch reserved-GPU utilization from day one. ([013](decisions/013-gpu-capacity-strategy.md#what-happened-next), [017](decisions/017-gpu-capacity-queue-budget.md))

**Measure VRAM; do not declare it.** One annotation copied from a bf16 measurement onto an fp8 pool was enough to route work away from paid capacity. Another declared peak was 11 GB too low. Take peaks from DCGM under the real workflows. ([017](decisions/017-gpu-capacity-queue-budget.md))

**The GPU you want may not be there.** On-demand p5.4xlarge (H100) was unavailable in every us-east-1 AZ on 2026-04-29, according to our notes, and again in late May when our second H100 block ended. H100 spot had been unavailable for days before that. Capacity blocks were not always available when we wanted them either. Plan for the type you want not being there.

**Ask for VRAM, not hardware, and expect it to be a bit of a hack.** The design was that workloads request a VRAM range (`Gt`/`Lt` on `nvidia.com/gpu.memory`), a queue and a priority, never an instance type. In practice only our ComfyUI image-generation platform placed work by VRAM; the SGLang and vLLM services never did. The platform turned each workflow's declared peak VRAM into a range on the pool's node affinity. The declared values started from measured peaks, but when capacity changed we sometimes raised or lowered them to steer a pool onto a particular GPU type, not to match what the work needed: down to fit an L40S when an H100 block ended, up to exclude the L40S and A100 when we moved to RTX PRO 6000. It kept workloads free of instance types, at the cost of VRAM numbers that did not always mean what they said. ([014](decisions/014-workload-placement-labels-taints.md))

**Not every instance type is in every AZ.** g7e is offered only in some us-east-1 AZs. A spot group spread across all cluster subnets lost about a third of its launches to `InvalidFleetConfiguration`. An on-demand group whose ASG picked an AZ without capacity sat in a 35-minute `CREATE_FAILED` loop. Pin GPU groups to the AZs that offer the type. (comments in `infra/tcluster-cluster-core/Pulumi.example.yaml`)

**Cluster Autoscaler simulates on a template node.** Before scaling a group from zero, it checks whether the pending pod would fit on a node built from the group's labels. GPU Operator adds `nvidia.com/gpu.memory` only after a node joins, so a pod with VRAM affinity fails the simulation and the group never scales. Pre-set the label in the node-group config. (`Pulumi.example.yaml`, `gpu-spot-g7e`)

**Tune the autoscaler for slow GPU nodes.** With the default 10-second scan interval, it launched 3-4 GPU nodes for one pending pod, because it kept asking before the first node was ready. `scan-interval: 30s` and `max-node-provision-time: 15m` fixed it. `balance-similar-node-groups` terminated GPU nodes to chase AZ symmetry; we turned it off. (`Pulumi.example.yaml`, `autoscaler_config`)

**Non-preemptible pods never run over quota.** KAI will not schedule a pod with PriorityClass value 100 or more beyond its queue's quota, whatever the limit says. A `critical` quota sized to steady state deadlocks every rollout, because a rollout briefly needs old and new pods at once. Size it for replicas x pools plus surge. ([017](decisions/017-gpu-capacity-queue-budget.md), [010 changelog](decisions/010-kai-scheduler-queue-configuration.md#changelog))

**Plans for partitioning met real workloads.** We designed 22 MIG slices for the A100 node and never configured them. Measured VRAM showed the small slices would have held idle pods, and FP8 models on A100 need 10-20% more memory, which pushed the real workloads onto whole GPUs. ([013](decisions/013-gpu-capacity-strategy.md))

**A GPU outside the cluster escapes every guardrail.** A standalone GPU instance launched for manual testing had no queue, no autoscaler and no owner tag. After the cluster drain, it was the largest single running cost left. If someone needs a raw GPU, give it an expiry tag and put it in the cost report. ([018](decisions/018-right-sized-sre.md))

## Cost and Right-Sizing

**Standing GPU was most of the bill.** GPU was about two thirds of the bill in May and June. Setting the image-generation pools to zero let the autoscaler drain the eight GPU nodes in the cluster in about ten minutes. Most of the drop from June to July came from that; some came from retiring older resources elsewhere in the account. ([timeline](timeline.md#what-it-cost))

**A paper right-size was a wash.** An audit said the x86 platform pods would fit on two m6i.xlarge nodes instead of two m6i.2xlarge. In practice they needed three, and the build cache's AZ-locked EBS volume pinned a fourth, so the autoscaler held four nodes: the same cost as before. The smaller nodes also OOM-killed dev containers that burst to 24 GiB. We reverted the same day. Node count is set by the largest pods and by pods pinned to a node, not by average utilization. Deploy the change and watch it settle before counting the savings. (`Pulumi.example.yaml`, `cpu-general`)

**Orphaned EBS volumes keep billing.** Terminating an instance does not delete a volume whose `DeleteOnTermination` is false, and ours were inconsistent. Terabytes of unattached volumes sat for months. Set `DeleteOnTermination` on every node group and instance, and sweep for unattached volumes on a schedule. The cluster's own node groups left no orphans when drained. ([018](decisions/018-right-sized-sre.md))

**Storage was not the lever we expected.** Most of the EFS bill was data access driven by GPU cold starts reading models, and it fell with the GPUs. Model storage itself was small and mostly in infrequent-access already. Object storage was negligible.

**Merged is not deployed.** Two fixes sat in `main` for weeks without reaching the live stack. A preview before the right-size deploy showed eleven pending changes, not one. `pulumi_eks` can also ignore `scalingConfig` drift on a managed node group; if `max_size` does not change after a deploy, set it with `aws eks update-nodegroup-config`. Deploy only from `main`, and run a scheduled `refresh` plus `preview`. ([018](decisions/018-right-sized-sre.md), [timeline](timeline.md))

## Pulumi and Helm

The condensed list is in [docs/pulumi.md](pulumi.md#gotchas). The ones that cost us the most:

- **Set `image.tag` explicitly.** After a round of chart upgrades, three components still ran their old images. Our write-up put it down to Helm's three-way merge keeping the image tag rendered at first install, so a chart upgrade can succeed while pods run the old version. `kubectl rollout restart` does not help. Check running images after every upgrade. ([RCA 2026-03-06, chart upgrades](rca/2026-03-06-helm-chart-upgrades-stale-images.md))
- **Prefer `Release` over `Chart` for charts with CRDs.** `Chart` (v4) renders client-side, which is why we split CRDs into a `ConfigGroup` with `skip_crds=True`. `Release` hands everything to the Helm SDK, which installs CRDs and runs hooks atomically. The split was unnecessary for `Release` and turned out to be harmful. ([RCA 2026-04-04](rca/2026-04-04-gpu-spot-taint-and-kai-scheduler-config.md))
- **Deleting a CRD deletes every resource of that kind, permanently.** When KAI's CRDs were removed and recreated, the `kai-config` resource that a Helm pre-install hook had created was gone, and nothing recreated it. KAI ran with only its operator for about nine days before anyone noticed. ([RCA 2026-04-04](rca/2026-04-04-gpu-spot-taint-and-kai-scheduler-config.md))
- **`refresh` then `up` fights the autoscaler.** `pulumi refresh` recorded the autoscaler's `desired_size=2`, then `pulumi up` reset it to the coded 1 and terminated the node holding the build cache's volume. For autoscaled groups, treat `min_size` as the floor and do not code a `desired_size` that contradicts the autoscaler. ([RCA 2026-04-04](rca/2026-04-04-gpu-spot-taint-and-kai-scheduler-config.md))
- **Misplaced chart values are ignored silently.** GPU Operator DaemonSet tolerations belong under `daemonsets.tolerations`; a top-level `tolerations` key did nothing. A duplicate key in a Python values dict dropped half the operator's settings without an error. Render and inspect the values. ([RCA 2026-04-04](rca/2026-04-04-gpu-spot-taint-and-kai-scheduler-config.md))
- **CRD API version drops need the manifests first.** When External Secrets dropped `v1beta1`, the chart upgrade went out before the `v1` manifests reached the branch ArgoCD watches, and every sync broke. Merge the manifests before or with the chart upgrade. ([RCA 2026-03-06, chart upgrades](rca/2026-03-06-helm-chart-upgrades-stale-images.md))
- **Some dependencies are annotations.** Envoy Gateway's load balancer depended on the AWS Load Balancer Controller through a Service annotation. A search for consumers of the controller found none, and removing it left an internet-facing ELB unmanaged until we restored it the same day. Search annotations before removing a controller. ([RCA 2026-03-06, chart upgrades](rca/2026-03-06-helm-chart-upgrades-stale-images.md))
- **`preview` says "unchanged" when state is wrong.** KServe's controller vanished from the cluster while Pulumi state still listed it. Only `pulumi refresh` found the drift. ([RCA 2026-02-07](rca/2026-02-07-kserve-controller-missing.md))
- **A `uv` toolchain needs real dependencies.** Stacks with `toolchain: uv` and an empty `pyproject.toml` worked on the machine that had a cached venv and failed everywhere else. ([RCA 2026-03-04](rca/2026-03-04-argocd-oom-and-pulumi-venv.md))

## ArgoCD

**Auto-sync gives up.** It retries three times over about 35 seconds, then stops, even after the cause is fixed. Recovery: clear `/status/operationState`, add the hard-refresh annotation, and restart `repo-server` if the app still holds a stale git cache. A sync stuck in a zombie `Running` state needed the Application deleted (finalizers removed) so the ApplicationSet could recreate it. For apps that depend on slow infrastructure, raise the retry limit. ([RCA 2026-02-07](rca/2026-02-07-kserve-controller-missing.md), [RCA 2026-03-06, chart upgrades](rca/2026-03-06-helm-chart-upgrades-stale-images.md))

**The controller's memory scales with the number of apps.** At 16 Applications, a 512 Mi application controller OOMed on startup and every sync stalled. 1536 Mi fixed it. ([RCA 2026-03-04](rca/2026-03-04-argocd-oom-and-pulumi-venv.md))

## Storage and AZs

**An EBS-backed pod is pinned to one AZ.** The BuildKit cache volume lives in one AZ, so its pod can only run there. That set the CPU floor (two nodes, so one is likely in that AZ), kept the autoscaler from draining a node, and was half the reason the right-size failed. The autoscaler version we ran evaluated volume zones with the deprecated `failure-domain.beta.kubernetes.io/zone` label, so it could not self-heal a missing-AZ node. Put explicit zone affinity on any pod with an EBS volume so the constraint shows in the manifest. For a cache, use EFS (multi-AZ) and accept slower random I/O. ([runbook](runbooks/buildkitd-ebs-az-constraint.md))

## Observability

Phoenix was an intended destination for full prompt traces, not an established team workflow.
It remains as an optional example. LiteLLM is excluded from the release; the incident lessons
below describe the historical system and its retained telemetry normalization rules.

**Three tracks, because the data differs.** Folded from a design that otherwise did not ship:

| Data | Size | Query pattern | Home |
|---|---|---|---|
| Inference latency, token counts | Small (numbers) | Time-series aggregation | Grafana (Prometheus/Mimir) |
| Request traces (spans) | Small to medium | Trace lookup, service map | Grafana (Tempo) |
| Log lines | Small per line | Full-text search, label filter | Grafana (Loki) |
| Full LLM prompts and responses (LLM gateway traffic) | Large (1-50 KB each) | Prompt replay, evaluation, debugging | Phoenix |
| Large structured events and binary artifacts | Large (events plus images) | Lookup by session or event ID | Object storage (S3) |
| Aggregate analytics | Computed | OLAP across dimensions | Phoenix or DuckDB |

Grafana Cloud pricing scales with volume, and Loki is built for log lines, not 10 KB JSON bodies. Prompts need a tool with a prompt UI.

**The historical Phoenix design:**

| Tool | Stores prompts | Self-hosted | LiteLLM callback | UI |
|---|---|---|---|---|
| Phoenix | Yes (PostgreSQL) | Yes, free | `arize_phoenix` | Trace UI and prompt playground |
| Langfuse | Yes | Yes (OSS) | `langfuse` | Good UI |
| LiteLLM to S3 | Yes (JSON files) | n/a | `s3` | None |
| Custom collector to S3 | Yes (Parquet) | n/a | Custom | None |
| Grafana Tempo | Spans only, no prompts | Via Alloy | `otel` | Tempo UI |

The design favored Phoenix for its native callback and existing Postgres backend, but it was not an established team workflow. The comparison above records that exploration. A prompt store can hold full requests and responses, so keep it private and choose retention deliberately.

**No Kafka for two engineers.** For large events we wrote straight to object storage over HTTP instead of running a three-broker streaming cluster. The upgrade path stays open: swap the collector's HTTP input for a Kafka-compatible consumer.

**DELTA vs CUMULATIVE temporality.** LiteLLM hard-codes DELTA temporality for its histograms, and Grafana Cloud's OTLP gateway accepts only CUMULATIVE. The standard `OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE` variable cannot override it. We added a second OTLP receiver port in Alloy (4319) with a `deltatocumulative` processor, which needs the Alloy instance at `stabilityLevel: "experimental"`. Everything else uses the standard port. ([RCA 2026-03-06, LiteLLM OTEL](rca/2026-03-06-litellm-otel-traces-missing.md))

**Callback order decides where traces go.** LiteLLM's `ArizePhoenixLogger` subclasses its `OpenTelemetry` logger. When Phoenix initialized first, the `otel` callback reused Phoenix's instance and sent every trace to Phoenix. Use one `callbacks` list with `otel` first. LiteLLM's `environment_variables` config block does not set process environment variables; set them in the Deployment. `DEBUG_OTEL=true` shows the endpoint actually in use. ([RCA 2026-03-06, LiteLLM OTEL](rca/2026-03-06-litellm-otel-traces-missing.md))

**k8s-monitoring v3:** use the `destinations` list only; adding `destinationsMap` duplicates every destination. `extraConfig` appends raw Alloy config but does not wire it into the generated pipeline, so reference generated component names directly.

## Scale-Down Automation

**You may need to write your own orchestrator.** Building a better GPU watchdog was one of the original goals of tcluster, and we did not manage it the way we wanted. We made two or three attempts. KEDA, and scale to zero in the autoscalers we tried, did not behave the way we needed, and launching a GPU node and loading a model takes a long time. We pulled back to simpler approaches. Then the team's usage moved into applications that managed their own GPUs, such as the image-generation platform and the JamBot experiment, which covered most of what people needed, and I managed my own GPU use directly, with fewer safeguards than I would have liked. The watchdog was decommissioned and we never got back to it. If you need that level of on-demand control to manage costs, don't be afraid to write your own scheduler or orchestrator. With agents, that is far more practical than it used to be.

**"No data" must not read as "idle".** The gpu-watchdog queried recording-rule metric names (`sglang:generation_tokens_total`) that had no recording rules behind them, so the local Prometheus always returned nothing. An `or vector(0)` fallback turned nothing into zero traffic, and services in use were scaled down. We suspended the watchdog. Alert on absent data separately, and never treat it as a value. ([005](decisions/005-argo-workflows-gpu-lifecycle.md#what-happened-next))

**Check that monitors match something.** The SGLang and vLLM ServiceMonitors selected the `kserve` namespace, but KServe runs predictor pods in the InferenceService's own namespace, so they matched nothing. KEDA was installed with no ScaledObjects. A monitoring object that selects nothing reports no error.

**Some failures were never written up.** The incident write-ups do not cover everything. From April the in-cluster Prometheus was crash-looping (for about three weeks) and the watchdog was suspended, while GPU nodes kept running. Two deploys also went badly without a write-up: joining the first capacity blocks on 2026-04-13, and a run of stack operations on 2026-04-29, several of which failed.

**Default to zero.** Every InferenceService has `minReplicas: 0` in git, and a person scales one up with a commit. Even without working idle detection, a GPU runs only because someone asked for it. ([005](decisions/005-argo-workflows-gpu-lifecycle.md))

## Tools

**LLM tools converge.** You may start out needing many tools and find, as they develop, that they overlap. We saw it between LiteLLM, Bifrost, Phoenix and MLflow, and it can be confusing to decide which one you really want. Pick a suite, use the right tool for the job, and review the suite regularly so you can consolidate. Expect your architecture to change with it.

## Working With Agents

Most of tcluster was written by coding agents. Of the non-merge commits in the private repository, 94 of 106 in January and February carry a Claude co-author line, about 88% in March and about 79% from April to June. We used several agents and models along the way, mainly Claude Code and Codex, with OpenAI, Claude and Gemini models before coding agents existed.

My trust grew in steps: writing Python with AI help, then AI writing more while I reviewed, then barely reviewing, and finally agents running Pulumi directly, which at first I would never have allowed. Guardrails are why that worked: Pulumi ESC for secrets, a pinned Nix toolchain, direnv, and changes that go through code. Only once did a loosely supervised agent break things with an application deploy, and I knew I was being loose. With the right guardrails and tools, an agent is a very competent DevOps engineer.

The failures we saw from agents, as recorded in the commit history:

- Guessed image tags. Several deploys used a tag that did not exist, or was not the version intended.
- Wrong measurements. An agent pulled the wrong pod's metrics for a VRAM figure, which kept work off a paid A100 block.
- Task lists and status notes marked work done that was not, or claimed a reconciliation that did not happen.
- "Temporary" hotfixes left in place with no owner.
- The way changes landed drifted: from one pull request per change, to direct pushes, to applying first and committing after.
