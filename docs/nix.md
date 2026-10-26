# How We Used Nix

Every tool tcluster needs (Pulumi, ESC, the AWS CLI, kubectl, Helm, Kustomize, the Argo CLIs,
Tailscale, Python, uv, Go, just) comes from one Nix flake. Anyone who enters the shell, person or
coding agent, gets the same versions.

## The Pieces

| File | Role |
|---|---|
| `flake.nix` | Defines the dev shell. Rarely edited. |
| `deps.toml` | The list of tools, read by `flake.nix`. This is the file you change. |
| `flake.lock` | Pins nixpkgs, so the versions are exact until you run `just update`. |
| `.envrc` | For direnv: enters the flake and loads secrets from Pulumi ESC into the shell. |
| `justfile` | The commands you actually run (`just cluster-up`, `just cluster-status`, …). |

`deps.toml` keeps the flake readable. Tools are listed by nixpkgs attribute name, grouped by
purpose, with optional bundles (`baseline` adds a set of everyday CLI tools):

```toml
[bundles]
include = ["baseline"]

[tools]
pulumi-bin = "*"
pulumi-esc = "*"
kubectl = "*"
kubernetes-helm = "*"
```

## How It Fits Together

1. `cd` into the repo. direnv runs `.envrc`, which enters the flake's shell (`use flake`).
2. `.envrc` then opens the Pulumi ESC environment named in `PULUMI_ESC_ENV`, if you're logged in,
   and exports its values. Secrets exist only in the shell's memory, never in a file.
3. `just` lists the operator commands. Recipes that touch the cluster wrap their command in
   `esc run <env> -- …`, so the kubeconfig also never lands on disk.

Without direnv, `nix develop` gives you the same shell, and you can run `esc run` yourself.

## Why Nix

- **One toolchain for people and agents.** Coding agents ran most of the routine operations on
  this cluster. Pinning their tools removed a whole class of "works in my shell" failures.
- **Python stays contained.** Pulumi programs need Python and a virtualenv. With Python and `uv`
  from Nix, and `uv` managing each stack's virtualenv, nothing leaks into or depends on the host.
- **The host stays minimal.** Outside the shell you need only Nix (and optionally direnv).

## Without Nix

Install the tools in `deps.toml` yourself, at roughly the versions in `flake.lock`, and set the
variables from `.envrc` by hand. Everything else works the same.
