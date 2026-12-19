#!/usr/bin/env python3
"""Deterministic validator for agy-agents repo (policy, schema, secrets, optional live test)."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, ValidationError

ROOT = Path(__file__).resolve().parent.parent
ID_RE = re.compile(r"^(ops|dev|pm|media)-[a-z0-9-]+$")
VALID_MODES = {"plan", "accept-edits", "auto"}
VALID_EFFORTS = {"none", "low", "medium", "high", "xhigh", "max"}
REQUIRED_SECTIONS = ["## Role", "## Output Contract"]

# High-signal secret patterns blocked in public repo files
SECRET_PATTERNS: dict[str, re.Pattern[str]] = {
    "private_key": re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    "github_token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b"),
    "github_pat": re.compile(r"\bgithub_pat_[A-Za-z0-9_]{80,}\b"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "openai_or_sk_key": re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    "slack_token": re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
}


def scan_text_for_secrets(rel_path: Path, text: str) -> list[str]:
    hits: list[str] = []
    for name, pattern in SECRET_PATTERNS.items():
        if pattern.search(text):
            hits.append(f"{rel_path}: potential secret detected ({name})")
    return hits


def _extract_json(text: str) -> object:
    raw = text.strip()
    if raw.startswith("```"):
        parts = raw.split("```")
        if len(parts) >= 2:
            raw = parts[1].removeprefix("json").strip()
    return json.loads(raw)


def validate_output_schema(
    agent_dir: Path, aid: str, cfg: dict, live_stdout: str | None
) -> list[str]:
    errors: list[str] = []
    schema_rel = cfg.get("output_schema")
    if not schema_rel:
        return [f"{aid}: missing output_schema in config.yaml"]

    schema_path = agent_dir / schema_rel
    if not schema_path.exists():
        return [f"{aid}: output_schema file not found: {schema_rel}"]

    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    except Exception as exc:
        return [f"{aid}: invalid JSON Schema in {schema_rel}: {exc}"]

    if live_stdout is not None:
        try:
            payload = _extract_json(live_stdout)
            Draft202012Validator(schema).validate(payload)
        except (json.JSONDecodeError, ValidationError) as exc:
            errors.append(f"{aid}: live output failed schema validation: {exc}")

    return errors


def validate_agent_dir(agent_dir: Path, run_live: bool = False) -> list[str]:
    errors: list[str] = []
    cfg_path = agent_dir / "config.yaml"
    md_path = agent_dir / "AGENT.md"

    if not cfg_path.exists():
        return [f"{agent_dir.name}: missing config.yaml"]
    if not md_path.exists():
        return [f"{agent_dir.name}: missing AGENT.md"]

    cfg_text = cfg_path.read_text(encoding="utf-8")
    md = md_path.read_text(encoding="utf-8")
    errors.extend(scan_text_for_secrets(cfg_path.relative_to(ROOT), cfg_text))
    errors.extend(scan_text_for_secrets(md_path.relative_to(ROOT), md))

    cfg = yaml.safe_load(cfg_text) or {}

    aid = cfg.get("id", "")
    if not ID_RE.match(aid):
        errors.append(f"{agent_dir.name}: invalid id '{aid}' (must match {ID_RE.pattern})")
    if aid != agent_dir.name and not agent_dir.name.startswith("_"):
        errors.append(f"{agent_dir.name}: id '{aid}' must match directory name")

    mode = cfg.get("mode")
    if mode not in VALID_MODES:
        errors.append(f"{aid}: invalid mode '{mode}' (allowed: {sorted(VALID_MODES)})")

    effort = cfg.get("effort")
    if effort is not None and effort not in VALID_EFFORTS:
        errors.append(f"{aid}: invalid effort '{effort}'")

    timeout = cfg.get("timeout_sec", 180)
    if not isinstance(timeout, int) or not (5 <= timeout <= 900):
        errors.append(f"{aid}: timeout_sec must be int in [5, 900], got {timeout}")

    if mode == "plan" and not cfg.get("check_quota", False):
        errors.append(f"{aid}: check_quota should be true for scheduled/plan agents")

    for section in cfg.get("required_sections", REQUIRED_SECTIONS):
        if section not in md:
            errors.append(f"{aid}: AGENT.md missing required section '{section}'")

    smoke = cfg.get("smoke_test") or {}
    if not smoke.get("prompt") or not smoke.get("must_contain"):
        errors.append(f"{aid}: smoke_test.prompt and smoke_test.must_contain are required")

    errors.extend(validate_output_schema(agent_dir, aid, cfg, live_stdout=None))

    if run_live and not errors:
        cmd = [
            "agy",
            "run",
            "--agent",
            aid,
            "--mode",
            mode,
            "--prompt",
            smoke["prompt"],
        ]
        try:
            res = subprocess.run(
                cmd, capture_output=True, text=True, timeout=min(timeout, 120), check=False
            )
            if res.returncode != 0:
                errors.append(
                    f"{aid}: live smoke_test failed (rc={res.returncode}): {res.stderr.strip()[:200]}"
                )
            else:
                for token in smoke["must_contain"]:
                    if token not in res.stdout:
                        errors.append(f"{aid}: smoke_test output missing '{token}'")
                errors.extend(validate_output_schema(agent_dir, aid, cfg, live_stdout=res.stdout))
        except subprocess.TimeoutExpired:
            errors.append(f"{aid}: live smoke_test timed out")
        except FileNotFoundError:
            errors.append(f"{aid}: 'agy' binary not found in PATH")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Run smoke_test via agy CLI")
    args = parser.parse_args()

    all_errors: list[str] = []

    # Validate _templates/ as well so starter contracts stay healthy
    templates_dir = ROOT / "_templates"
    if templates_dir.is_dir():
        all_errors.extend(validate_agent_dir(templates_dir, run_live=False))

    checked = 0
    for child in sorted(ROOT.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")) or child.name == "scripts":
            continue
        checked += 1
        all_errors.extend(validate_agent_dir(child, run_live=args.live))

    if all_errors:
        print("VALIDATION FAILED:")
        for e in all_errors:
            print(f"  - {e}")
        return 1

    print(
        f"OK: templates + {checked} agent(s) validated"
        + (" (live)" if args.live else " (static)")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
