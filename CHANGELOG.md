# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html) (with [PEP 440](https://peps.python.org/pep-0440/) pre-release identifiers for Python packaging).

## [v0.1.0-alpha.1] - 2026-12-21

> **Pre-release (Alpha):** Early alpha release, not production-grade. CLI flags, output schemas, and behavior may change before `1.0.0`.

### Added
- Initial `agyctl` CLI (`doctor`, `list`, `show`, `add`, `edit`, `rm`, `validate`, `run`, `skill print`, `skill install`) with `--json`, `--dir`, and `-V`/`--version` support.
- Agent frontmatter/body schema validator (`validate`) with optional `--live` check via `agy run --mode plan`.
- Built-in secret pattern scanner to prevent accidental credential commits in `agent.md` files.
- Bundled `agy-agent-manager` `SKILL.md` for AI assistant integration.
