# Instructions for Coding Agents

This repository is an archived reference: an AI/ML development cluster on AWS EKS, published by Jam &
Tea Studios as a teaching resource. It is not maintained and is not meant to be deployed as-is. If
a person asks you to work with it, help them **learn from it and adapt its patterns** to their own
infrastructure.

## Before You Act

- **Do not run `pulumi up`, `kubectl apply`, `helm install` or `just *-up` recipes from this repo**
  unless the person has explicitly decided to deploy it and has replaced every placeholder
  (`example.com`, `your-org`, `<ACCOUNT_ID>`, `<REDIS_ENDPOINT>`, `example-tcluster-*`). Running it
  creates billable
  AWS resources, including GPU instances.
- Read `docs/distribution.md` first, then the doc for the area in question.
- Versions are pinned as of June 2026. Check upstream for current releases before copying a version.

## Where Things Are

| Question | Look in |
|---|---|
| What's in the cluster and why | `docs/distribution.md` |
| What an application can rely on | `docs/app-contract.md` |
| How the Pulumi stacks fit together | `docs/pulumi.md`, `infra/` |
| GPU node groups, capacity choices | `infra/tcluster-cluster-core/Pulumi.example.yaml` (read the comments), `docs/decisions/013`, `014`, `017`, `docs/timeline.md` |
| GPU scheduling, queues, priorities | `gitops/platform/kai-queues/`, `docs/decisions/014` |
| Model serving | `gitops/platform/kserve*`, `gitops/inference/`, `gitops/services/bifrost/` |
| Event pipeline (HTTP and Redis Streams to S3) | `docs/guides/14-event-pipeline.md`, `services/event-bridge/`, `gitops/services/bento-receiver/` |
| Which versions are substitutes for what ran | `docs/snapshot.md` |
| What went wrong and why | `docs/LESSONS.md`, `docs/rca/` |
| Bringing it up anyway | `docs/running-it.md` |

## Conventions the Repo Follows

When you adapt code from here, these conventions are the reason it looks the way it does:

1. **Infrastructure changes go through code.** Pulumi for what workloads depend on, git (ArgoCD) for
   workloads. Inspect with `kubectl get/describe/logs` freely; don't `kubectl patch` or `apply` what
   Pulumi or ArgoCD owns.
2. **Pin every chart and image** to an exact version, with the date in a comment.
3. **Workloads ask for VRAM ranges, queues and priorities,** never instance types or custom node
   labels.
4. **Secrets come from Pulumi ESC**, through `esc run` locally and External Secrets in the cluster.
   Never put a secret in git or stack config.
5. **Pulumi with Helm:** set `image.tag` explicitly; prefer `helm.v3.Release` for charts with CRDs;
   omit keys rather than passing `None`. The rest of the list is in `docs/pulumi.md`.

## Environment

Tools come from the Nix flake (`nix develop`, or direnv with `.envrc`). Commands that touch a
cluster are wrapped as `esc run <org>/tcluster/dev -- <command>`; see `docs/nix.md`.
