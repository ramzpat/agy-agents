"""Local filesystem store for agy agent directories and agent.md files."""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agyctl.validator import ValidationResult, validate_agent_data

ORDERED_KEYS = (
    "name",
    "description",
    "tools",
    "mainAgent",
    "subagent",
    "hidden",
    "model",
    "commandExecutionPolicy",
    "inheritCustomizations",
    "inheritMcp",
)


class AgentStoreError(Exception):
    """Base error for agent store operations."""


class AgentNotFoundError(AgentStoreError):
    """Raised when a requested agent directory or agent.md does not exist."""


class AgentExistsError(AgentStoreError):
    """Raised when creating an agent that already exists."""


class AgentParseError(AgentStoreError):
    """Raised when agent.md frontmatter cannot be parsed."""


class AgentValidationError(AgentStoreError):
    """Raised when an agent fails validation before write."""

    def __init__(self, result: ValidationResult) -> None:
        self.result = result
        super().__init__("; ".join(result.errors))


@dataclass
class AgentRecord:
    """In-memory representation of a local agy agent."""

    name: str
    path: Path
    frontmatter: dict[str, Any]
    body: str
    raw: str

    def to_dict(self, include_body: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "path": str(self.path),
            "frontmatter": dict(self.frontmatter),
        }
        if include_body:
            data["body"] = self.body
        return data


def resolve_agents_dir(override: str | None = None) -> Path:
    """Resolve the local agy agents directory.

    Precedence: explicit override -> AGY_AGENTS_DIR env var -> ~/.gemini/config/agents.
    """
    if override:
        return Path(override).expanduser()
    env_dir = os.environ.get("AGY_AGENTS_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".gemini" / "config" / "agents"


def parse_agent_markdown(raw: str) -> tuple[dict[str, Any], str]:
    """Parse YAML frontmatter and Markdown body from an agent.md string."""
    lines = raw.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise AgentParseError("Missing opening '---' YAML frontmatter delimiter.")

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        raise AgentParseError("Missing closing '---' YAML frontmatter delimiter.")

    fm_text = "".join(lines[1:end_idx])
    body_text = "".join(lines[end_idx + 1 :])

    try:
        loaded = yaml.safe_load(fm_text)
    except yaml.YAMLError as exc:
        raise AgentParseError(f"Invalid YAML frontmatter: {exc}") from exc

    if loaded is None:
        loaded = {}
    if not isinstance(loaded, dict):
        raise AgentParseError("YAML frontmatter must be a mapping.")

    return loaded, body_text.lstrip("\r\n")


def serialize_agent_markdown(frontmatter: dict[str, Any], body: str) -> str:
    """Serialize frontmatter (preserving clean key order) and Markdown body."""
    ordered: dict[str, Any] = {}
    for key in ORDERED_KEYS:
        if key in frontmatter:
            ordered[key] = frontmatter[key]
    for key, value in frontmatter.items():
        if key not in ordered:
            ordered[key] = value

    fm_yaml = yaml.safe_dump(
        ordered,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
    ).rstrip("\n")

    clean_body = body.strip("\r\n")
    return f"---\n{fm_yaml}\n---\n\n{clean_body}\n"


def list_agent_dirs(agents_dir: Path) -> list[Path]:
    """Return sorted candidate agent directories under agents_dir."""
    if not agents_dir.exists() or not agents_dir.is_dir():
        return []
    return sorted(
        (p for p in agents_dir.iterdir() if p.is_dir() and not p.name.startswith(".")),
        key=lambda p: p.name,
    )


def load_agent(agent_dir: Path) -> AgentRecord:
    """Load and parse agent.md from a single agent directory."""
    agent_file = agent_dir / "agent.md"
    if not agent_file.is_file():
        raise AgentNotFoundError(f"Missing agent.md in {agent_dir}")
    raw = agent_file.read_text(encoding="utf-8")
    frontmatter, body = parse_agent_markdown(raw)
    return AgentRecord(
        name=agent_dir.name,
        path=agent_file,
        frontmatter=frontmatter,
        body=body,
        raw=raw,
    )


def list_agents(agents_dir: Path) -> list[AgentRecord]:
    """Load all parseable agents in agents_dir sorted by directory name."""
    records: list[AgentRecord] = []
    for agent_dir in list_agent_dirs(agents_dir):
        if (agent_dir / "agent.md").is_file():
            records.append(load_agent(agent_dir))
    return records


def get_agent(agents_dir: Path, name: str) -> AgentRecord:
    """Load a single agent by directory name."""
    agent_dir = agents_dir / name
    if not agent_dir.is_dir() or not (agent_dir / "agent.md").is_file():
        raise AgentNotFoundError(f"Agent '{name}' not found in {agents_dir}")
    return load_agent(agent_dir)


def _atomic_write_text(target: Path, content: str) -> None:
    """Atomically write text to target using a sibling temp file and os.replace."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".agent-",
        suffix=".md.tmp",
        dir=str(target.parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def create_agent(
    agents_dir: Path,
    name: str,
    frontmatter: dict[str, Any],
    body: str,
) -> AgentRecord:
    """Validate and create a new agent directory with agent.md."""
    agent_dir = agents_dir / name
    if agent_dir.exists():
        raise AgentExistsError(f"Agent '{name}' already exists at {agent_dir}")

    fm = dict(frontmatter)
    fm["name"] = name
    raw = serialize_agent_markdown(fm, body)
    result = validate_agent_data(name, fm, body, raw=raw)
    if not result.valid:
        raise AgentValidationError(result)

    agent_file = agent_dir / "agent.md"
    _atomic_write_text(agent_file, raw)
    return AgentRecord(
        name=name,
        path=agent_file,
        frontmatter=fm,
        body=body.strip("\r\n") + "\n",
        raw=raw,
    )


def update_agent(
    agents_dir: Path,
    name: str,
    frontmatter: dict[str, Any],
    body: str,
) -> AgentRecord:
    """Validate and atomically update an existing agent.md."""
    agent_dir = agents_dir / name
    agent_file = agent_dir / "agent.md"
    if not agent_file.is_file():
        raise AgentNotFoundError(f"Agent '{name}' not found in {agents_dir}")

    fm = dict(frontmatter)
    raw = serialize_agent_markdown(fm, body)
    result = validate_agent_data(name, fm, body, raw=raw)
    if not result.valid:
        raise AgentValidationError(result)

    _atomic_write_text(agent_file, raw)
    return AgentRecord(
        name=name,
        path=agent_file,
        frontmatter=fm,
        body=body.strip("\r\n") + "\n",
        raw=raw,
    )


def delete_agent(agents_dir: Path, name: str) -> Path:
    """Delete an existing agent directory and return its path."""
    agent_dir = agents_dir / name
    if not agent_dir.is_dir():
        raise AgentNotFoundError(f"Agent '{name}' not found in {agents_dir}")
    shutil.rmtree(agent_dir)
    return agent_dir
