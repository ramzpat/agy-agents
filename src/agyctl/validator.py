"""Validation and live smoke-test utilities for agy agent definitions."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from typing import Any

NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
BOOL_FIELDS = (
    "mainAgent",
    "subagent",
    "hidden",
    "inheritCustomizations",
    "inheritMcp",
)
VALID_POLICIES = {"sandbox", "auto", "off", "ask"}

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private key block", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("GitHub fine-grained PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35,}\b")),
    ("AWS access key ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("OpenAI API key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
)


@dataclass
class ValidationResult:
    """Outcome of validating a single agent definition."""

    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


def scan_secrets(text: str) -> list[str]:
    """Return descriptions of any high-signal secret patterns found in text."""
    findings: list[str] = []
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            findings.append(f"Potential secret detected: {label}")
    return findings


def validate_agent_data(
    dir_name: str,
    frontmatter: Any,
    body: str,
    raw: str | None = None,
) -> ValidationResult:
    """Validate parsed agent frontmatter, body, and raw text for secrets."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(frontmatter, dict):
        return ValidationResult(
            valid=False,
            errors=["Frontmatter must be a YAML mapping."],
        )

    name = frontmatter.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("Frontmatter 'name' is required and must be a non-empty string.")
    else:
        if name != dir_name:
            errors.append(
                f"Frontmatter 'name' ({name!r}) must match directory name ({dir_name!r})."
            )
        if not NAME_PATTERN.match(name):
            errors.append(
                f"Frontmatter 'name' ({name!r}) must match ^[a-z0-9][a-z0-9-]*$."
            )

    description = frontmatter.get("description")
    if not isinstance(description, str) or not description.strip():
        errors.append("Frontmatter 'description' is required and must be a non-empty string.")

    if "tools" in frontmatter and frontmatter["tools"] is not None:
        tools = frontmatter["tools"]
        if not isinstance(tools, list) or any(
            not isinstance(item, str) or not item.strip() for item in tools
        ):
            errors.append("Frontmatter 'tools' must be a list of non-empty strings.")

    for field_name in BOOL_FIELDS:
        if field_name in frontmatter and frontmatter[field_name] is not None:
            if not isinstance(frontmatter[field_name], bool):
                errors.append(f"Frontmatter '{field_name}' must be a boolean.")

    if (
        "commandExecutionPolicy" in frontmatter
        and frontmatter["commandExecutionPolicy"] is not None
    ):
        policy = frontmatter["commandExecutionPolicy"]
        if not isinstance(policy, str) or policy not in VALID_POLICIES:
            allowed = ", ".join(sorted(VALID_POLICIES))
            errors.append(
                f"Frontmatter 'commandExecutionPolicy' must be one of: {allowed}."
            )

    if not isinstance(body, str) or not body.strip():
        errors.append("Markdown body must be non-empty.")

    scan_target = raw if raw is not None else body
    errors.extend(scan_secrets(scan_target))

    return ValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
    )


def run_live_smoke_test(
    name: str,
    prompt: str = "Reply with OK.",
    timeout: int = 60,
) -> tuple[bool, str]:
    """Run a non-destructive plan-mode smoke test via the agy CLI."""
    cmd = ["agy", "run", "--agent", name, "--mode", "plan", "--prompt", prompt]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return False, "'agy' binary not found in PATH."
    except subprocess.TimeoutExpired:
        return False, f"Live smoke test timed out after {timeout}s."

    output = (proc.stdout or proc.stderr or "").strip()
    if proc.returncode != 0:
        return False, output or f"agy exited with status {proc.returncode}."
    return True, output
