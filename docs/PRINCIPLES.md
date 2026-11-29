# tcluster: Development Principles

> Snapshot 2026-06. These are the principles the cluster was built under, kept as written apart from small cuts. Pulumi stayed on Python.
>
> Two convictions sit behind them that the original did not write down. Standardize on Kubernetes, and add only what it is missing. And keep the system legible to coding agents: with `kubectl`, Pulumi and the AWS CLI, an agent can answer almost any question about it. [distribution.md](distribution.md#principles) has the fuller list.

## Core Philosophy

**Reproducibility is non-negotiable.** We must be able to spin infrastructure up and down cleanly, all day long. If it can't be reproduced from code, it doesn't exist.

**One-off scripts are sins we repent from.** During triage, ad-hoc commands happen. They are immediately treated as technical debt and codified properly. No lingering manual interventions.

**DRY and separation of concerns.** Keep things modular, avoid repetition, maintain clean boundaries between layers.

## Primary Tooling

| Tool | Purpose |
|------|---------|
| **Pulumi** | Infrastructure as Code |
| **Argo CD** | GitOps / service deployment |
| **Just** | Command runner (justfiles) |
| **Pulumi ESC** | Secrets and token management |
| **Nix** | Development environment (flake.nix) |
| **direnv** | Automatic environment loading |

## Secrets Management

**Pulumi ESC is the source of truth** for all tokens, secrets, and sensitive configuration.

- No secrets in git, environment files, or Pulumi config
- Shell-formatted output from Pulumi ESC injects tokens into the dev environment
- Balance between Pulumi stack config (non-sensitive) and Pulumi ESC environments (sensitive) - establish clear conventions

## Development Environment

### Nix-Based Sub-Shell Model

We use **Nix Develop** with a `flake.nix` (not Jetify DevBox) for hermetic, reproducible development environments.

**Outside the nix shell:**
- Minimal tooling available
- Only `just` (for bootstrapping) and nix itself

**Inside the nix shell (`nix develop`):**
- All project tooling: Pulumi, Pulumi ESC, cloud CLIs, etc.
- Environment variables populated via direnv + Pulumi ESC
- Python virtual environments managed within nix context

**Why this approach:**
- Reproducible across machines and developers
- Isolated from host system pollution
- Could provision a dev container from this setup if needed
- Avoids "works on my machine" problems

### Templates

Project includes templates for the nix flake and justfile patterns (to be added).

## Language Philosophy

### IaC Language Decision: Python vs Go

**Current state**: Prior project uses Python. Likely continuing with Python.

**Python pros:**
- Familiar, already in use
- Strong AI/ML ecosystem overlap
- DevOps ecosystem support

**Python cons:**
- Ecosystem complexity (uv, hatch, poetry, venvs)
- Virtual environment management friction
- This pain partly drove DevBox → Nix migration

**Go pros:**
- Ubiquitous in infrastructure tooling
- Simple dependency model (modules, single binaries)
- Pulumi support
- No venv complexity

**Rust**: Preferred increasingly for other work, but Pulumi doesn't support it, so not viable for IaC.

**Decision criteria**: If Python ecosystem friction remains manageable within the Nix shell, stay with Python. If venv complexity becomes a recurring tax, Go is the escape hatch.

## Infrastructure Patterns

### Pulumi Modules

Following patterns from a prior internal cluster:
- Modular Pulumi components
- Clear layer separation (base infrastructure vs. services)
- Reusable, composable pieces

### Argo CD for Services

Pulumi provisions the platform. Argo CD manages what runs on it.
- Base infrastructure: Pulumi
- Application workloads: Argo CD (GitOps)

## What We Avoid

- **Snowflakes**: Every resource is defined in code
- **Manual interventions**: If you SSH in to fix something, codify the fix immediately
- **Implicit dependencies**: Make relationships explicit in code
- **Over-engineering**: Solve today's problem; don't build for hypothetical futures
- **Venv shenanigans**: Keep Python complexity contained within nix

## Living Document

This document will evolve as we build. Patterns discovered during implementation may be added here.
