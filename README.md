# agyctl (`agy-agents`)

> **Status: Pre-release (v0.1.0-alpha.1)** — Early alpha, not production-grade. CLI flags and behavior may change before 1.0.0.

Distributable, local-first Python CLI and bundled AI Skill for managing local `agy` agents (`~/.gemini/config/agents/<name>/agent.md`).

![agyctl architecture](docs/architecture.svg)

## Install

```bash
# Recommended: uv or pipx (pinned pre-release)
uv tool install git+https://github.com/ramzpat/agy-agents.git@v0.1.0-alpha.1
# or latest main
uv tool install git+https://github.com/ramzpat/agy-agents.git
# or
pipx install git+https://github.com/ramzpat/agy-agents.git@v0.1.0-alpha.1
# or from a local clone
pip install -e ".[dev]"
```

## Quickstart

```bash
agyctl doctor --json
agyctl list
agyctl add my-helper --description "Focused helper agent" --policy sandbox --tools view_file,grep_search
agyctl validate my-helper --json
```

Override the target directory anytime via `--dir PATH` or `AGY_AGENTS_DIR`.

## Commands

| Command | Purpose |
| :--- | :--- |
| `agyctl doctor` | Check `agy` binary, agents directory, and valid/invalid agent counts |
| `agyctl list` | List local agents (`--subagent`, `--main-agent`, `--search`) |
| `agyctl show <name>` | Print `frontmatter`, `body`, or `all` |
| `agyctl add <name>` | Create an agent from the bundled template and validate before writing |
| `agyctl edit <name>` | Update fields (`--set`, `--add-tool`, `--remove-tool`, `--body`, `--editor`) atomically |
| `agyctl rm <name>` | Remove an agent (`--dry-run` to preview, `--force` to delete) |
| `agyctl validate [name]` | Validate schema + secret patterns (`--live` runs `agy run --mode plan`) |
| `agyctl run <name> --prompt "..."` | Thin wrapper around `agy run --agent <name>` |
| `agyctl skill print` | Print the bundled `SKILL.md` |
| `agyctl skill install [--target PATH]` | Install the bundled `SKILL.md` locally |

Global flags: `--dir PATH`, `--json`.

## Install the Bundled Skill

```bash
agyctl skill install
# or specify a custom path
agyctl skill install --target ~/.agents/skills/agy-agent-manager/SKILL.md
```


## CLI Grammar & Options Reference

```text
agyctl [GLOBAL OPTIONS] <command> [OPTIONS] [ARGS]
```

Run `agyctl --help`, `agyctl <command> --help`, or `agyctl help <command>` for full inline documentation and examples.

### `--policy` Values (`commandExecutionPolicy`)

| Value | Meaning |
| :--- | :--- |
| `sandbox` | Run commands inside the sandbox *(default)* |
| `auto` | Auto-approve commands without prompting |
| `ask` | Prompt before running commands |
| `off` | Disable command execution |

### Common `--tools` Examples

- **Read-only**: `view_file,grep_search,find_by_name`
- **Coding**: `view_file,grep_search,replace_file_content,write_to_file,run_command`
- **None**: `""`

### `--set KEY=VAL` Keys (`agyctl edit`)

- `description` (string)
- `model` (string, e.g. `inherit`)
- `commandExecutionPolicy` (`sandbox` | `auto` | `off` | `ask`)
- `mainAgent`, `subagent`, `hidden`, `inheritCustomizations`, `inheritMcp` (`true` | `false`)
- `tools` (comma-separated list)
