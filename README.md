# agy-agents

Declarative, GitOps-managed agents for the `agy` CLI. Every policy, output contract, and public-repo hygiene check is enforced in code via `scripts/validate_agents.py` and GitHub Actions CI.

## Repository Layout

```text
agy-agents/
├── _templates/
│   ├── AGENT.md
│   ├── config.yaml
│   └── output.schema.json
├── scripts/
│   ├── validate_agents.py   # Static schema, policy, secret/pattern & optional live smoke-test gate
│   └── sync_agents.py       # Validates first, then syncs passing agents to ~/.config/agy/agents
├── .github/workflows/
│   └── validate-agents.yml  # Runs validate, ruff lint, and gitleaks secret scan on PRs
└── Makefile
```

## Quick Start

```bash
pip install pyyaml jsonschema ruff
make validate      # Static schema + policy + secret-pattern check (zero tokens)
make verify-live   # Run each agent's smoke_test against agy CLI and validate JSON output
make sync          # Validate first, then publish passing agents to ~/.config/agy/agents
```

## Creating a New Agent

1. Copy `_templates/` to `<prefix>-<name>/` where `<prefix>` is one of `ops-`, `dev-`, `pm-`, or `media-`.
2. Set `id` in `config.yaml` to match the directory name.
3. Run `make validate` (and `make verify-live` after prompt/model changes).
4. Open a PR—CI enforces validation, linting, and secret scanning before merge.
