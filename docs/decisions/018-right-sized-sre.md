# 018 - Right-Sized SRE for a Team of Two, Learned from a Cost Drawdown

> **About this record.** People and AI coding agents wrote this together while the cluster was in use. Not every claim in it was checked, and not every proposal an agent made was acted on. We publish it to show how we worked with AI to design and run the cluster in early 2026, not to recommend its specific decisions. See [how to read these records](README.md#how-to-read-these-records).

- **Author:** tcluster maintainers (with Claude Code)
- **Status:** Draft
- **Created:** 2026-06-19
- **Last modified:** 2026-06 (rewritten for publication)

> **Snapshot 2026-06. Draft, not executed.** Implemented: nothing in this record beyond the practices already in the repo (secrets from Pulumi ESC, pinned images). Designed, not built: all five workstreams below. Task list frozen at archive; open items were not carried out.

## Context

In June 2026 we cut the cluster's AWS account spend by about 90%, mostly by draining standing GPUs ([timeline](../timeline.md)). The drawdown doubled as an audit nobody had planned. We had to work out what was running, who owned it and what it cost, and back it up before deleting it. Four classes of problem came up repeatedly:

- **Backups were manual.** Every backup was a snapshot taken by hand before a delete. Volumes did not reliably go away with their instances, and no backup had ever been test-restored.
- **Cost and ownership were not visible.** There was no "what is running and what does it cost" view, and almost nothing carried owner tags. Spend ran above its known floor for weeks without an alert.
- **IaC drifted from reality.** `main` and the live stacks disagreed: fixes were merged but never deployed, and changes were deployed from branches. Unpinned EKS add-ons upgraded themselves.
- **Resources outlived their purpose.** Experiments and one-off instances ran long after anyone needed them.

None of this needs an SRE team. It needs a few automations that one engineer can stand up and then leave alone.

## Decision

Five workstreams, ordered by what would have prevented the most cost:

1. **Tagging and cost alerts.** Apply `Owner`, `Project`, `Environment` and `ManagedBy` as Pulumi default tags so everything IaC creates is tagged. Enforce with an AWS Tag Policy. Add AWS Budgets alerts and Cost Anomaly Detection, and schedule the cost-by-tag report we built by hand. Tags come first because orphan detection and cost attribution both depend on them.
2. **Drift detection and deploy-from-main.** `pulumi up` runs only from `main`. A scheduled `pulumi refresh` plus `preview` alerts when code and reality differ. Pin the core EKS add-ons (vpc-cni, kube-proxy, coredns) like every other chart and image. A CloudTrail rule alerts on resources created without the `ManagedBy` tag.
3. **Tag-driven backups.** AWS Backup plans select resources by tag (for example `backup:daily-30d`) and cover the stateful surface: the EFS model cache, Aurora, the build cache. Set `DeleteOnTermination` on every node group and instance. Bound snapshot retention. Run a quarterly restore drill, because a snapshot that has never been restored is not a verified backup.
4. **Secrets in one store, rotated.** All secrets live in Pulumi ESC and reach the cluster through External Secrets. Nothing secret goes in a build step, a script or stack config. Rotate on a cadence.
5. **Lifecycle and inventory.** Put an `expires-after` tag on ephemeral resources and run a sweep that flags or reaps them. Use a generated inventory (a proposed `just inventory` recipe that dumps live cluster and AWS state) instead of hand-written lists, which go stale. Keep one-off operational work in a task folder with its runbook, scripts and record together. Delete merged branches automatically.

We are explicitly not building on-call, SLOs, or dashboards for a platform team that does not exist. Each item must be automatable and then ignorable. Items 1 to 4 are worth standing up deliberately. Item 5, and the lower-priority pieces of the others (the add-on pins, the CloudTrail rule, the restore drill), can wait until a file in that area is being touched anyway.

## Consequences

- Cost and ownership questions get answered by tags and a scheduled report, not by an audit.
- Drift shows up within a day, not at the next unrelated deploy.
- One more scheduled job class (sweeps, drift checks, reports) runs and needs its own health check. Monitoring that nobody monitors fails silently, so the monitoring stack gets an alert on its own health.
- Open question: AWS-native cost tooling is zero-maintenance but separate from the Grafana stack. We leaned AWS-native first.

## What Happened Next

Nothing in this record was executed before the archive. The cluster was left at zero standing GPUs with a small always-on CPU platform. The audit's lessons are in [LESSONS.md](../LESSONS.md#cost-and-right-sizing).
