---
name: agy-agent-manager
description: Manage local agy CLI agents (list, inspect, create, edit, validate, doctor, and remove) using agyctl with --json output and strict safety gates.
---

# agy-agent-manager

Use `agyctl` to inspect, create, update, validate, and remove local `agy` agents stored under `~/.gemini/config/agents/<name>/agent.md` (or `--dir` / `AGY_AGENTS_DIR`).

## Machine-Readable Workflow (`--json`)

Always pass `--json` when scripting or inspecting agent state programmatically:

```bash
agyctl doctor --json
agyctl list --json
agyctl show <name> --json
agyctl validate --json
```

### Creating or Editing Agents

1. Create from the bundled template with explicit flags:
   ```bash
   agyctl add <name> --description "..." --policy sandbox --tools view_file,grep_search --json
   ```
2. Update fields non-interactively:
   ```bash
   agyctl edit <name> --set model=inherit --add-tool run_command --json
   ```
3. Every `add` and `edit` validates schema and scans for leaked secrets before atomically writing `agent.md`.

## Mandatory Safety Gates

1. **Always Validate After Changes**:
   Run `agyctl validate <name> --json` (and optionally `agyctl validate <name> --live --json` when verifying runtime behavior) after any agent creation or edit.
2. **Require Explicit User Confirmation Before `rm`**:
   Never run `agyctl rm <name> --force` without explicit confirmation from the user. Always preview first using:
   ```bash
   agyctl rm <name> --dry-run --json
   ```
   Show the user the target path and ask for confirmation before passing `--force`.
3. **Never Bypass Secret Scanning**:
   Do not store API keys, private keys, or tokens inside `agent.md`.
