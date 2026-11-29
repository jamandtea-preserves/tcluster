# Runbooks

> These runbooks are kept close to how they were used on the running cluster. The cluster no longer exists; to bring the published tree up or down, follow [running-it.md](../running-it.md) and replace every placeholder first.

Operational procedures for tcluster infrastructure management.

## Conventions

### Audience
Runbooks are designed for both humans and AI agents. They should be:
- Procedural and step-by-step
- Include verification commands after each step
- Provide troubleshooting guidance for common failure modes

### Format
Each runbook follows this structure:
1. **Overview** - What the runbook accomplishes
2. **Prerequisites** - Required access, tools, and state
3. **Procedure** - Step-by-step instructions with commands
4. **Verification** - How to confirm success
5. **Troubleshooting** - Common issues and resolutions

### Reports
Execution reports go in `reports/` with the naming convention:
```
<operation>-YYYY-MM-DD.md
```

Example: `cluster-rebuild-2026-01-27.md`

Execution reports from the cluster's own runs are not included in this release.

Reports should capture:
- Start/end times
- Any deviations from the runbook
- Issues encountered and resolutions
- Final verification status

## Available Runbooks

| Runbook | Description |
|---------|-------------|
| [tcluster-destroy-complete.md](tcluster-destroy-complete.md) | Full cluster teardown procedure |
| [tcluster-deploy-complete.md](tcluster-deploy-complete.md) | Full cluster deployment procedure |
| [buildkitd-ebs-az-constraint.md](buildkitd-ebs-az-constraint.md) | Why buildkitd is pinned to one AZ, and how to recover when it is stuck Pending |
