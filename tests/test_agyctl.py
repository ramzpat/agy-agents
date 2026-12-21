"""Comprehensive tests for agyctl store, validator, CLI, and bundled skill."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agyctl.cli import main
from agyctl.store import (
    AgentNotFoundError,
    AgentParseError,
    AgentValidationError,
    create_agent,
    delete_agent,
    get_agent,
    list_agents,
    parse_agent_markdown,
    resolve_agents_dir,
    serialize_agent_markdown,
    update_agent,
)
from agyctl.validator import validate_agent_data


def _sample_frontmatter(name: str = "demo-agent") -> dict:
    return {
        "name": name,
        "description": "Demo agent for unit testing.",
        "tools": ["view_file", "grep_search"],
        "mainAgent": True,
        "subagent": False,
        "model": "inherit",
        "commandExecutionPolicy": "sandbox",
    }


def test_resolve_agents_dir_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    override = tmp_path / "override"
    env_dir = tmp_path / "env"
    monkeypatch.setenv("AGY_AGENTS_DIR", str(env_dir))

    assert resolve_agents_dir(str(override)) == override
    assert resolve_agents_dir() == env_dir

    monkeypatch.delenv("AGY_AGENTS_DIR", raising=False)
    assert resolve_agents_dir() == Path.home() / ".gemini" / "config" / "agents"


def test_parse_and_serialize_roundtrip() -> None:
    fm = _sample_frontmatter("roundtrip-agent")
    body = "# Roundtrip\n\nFollow instructions carefully.\n"
    raw = serialize_agent_markdown(fm, body)
    parsed_fm, parsed_body = parse_agent_markdown(raw)

    assert parsed_fm == fm
    assert parsed_body.strip() == body.strip()
    assert list(parsed_fm.keys())[:4] == ["name", "description", "tools", "mainAgent"]


def test_parse_errors() -> None:
    with pytest.raises(AgentParseError):
        parse_agent_markdown("no frontmatter here")
    with pytest.raises(AgentParseError):
        parse_agent_markdown("---\nname: unclosed\n")
    with pytest.raises(AgentParseError):
        parse_agent_markdown("---\n- just a list\n---\nbody\n")


def test_crud_and_atomic_rollback(tmp_path: Path) -> None:
    agents_dir = tmp_path / "agents"
    created = create_agent(
        agents_dir,
        "alpha-agent",
        _sample_frontmatter("alpha-agent"),
        "# Alpha\n\nOriginal body.",
    )
    assert created.path.is_file()
    assert len(list_agents(agents_dir)) == 1

    fetched = get_agent(agents_dir, "alpha-agent")
    assert fetched.frontmatter["description"] == "Demo agent for unit testing."

    original_raw = fetched.path.read_text(encoding="utf-8")

    # Invalid update must fail validation and leave disk untouched.
    bad_fm = dict(fetched.frontmatter)
    bad_fm["commandExecutionPolicy"] = "invalid-policy"
    with pytest.raises(AgentValidationError):
        update_agent(agents_dir, "alpha-agent", bad_fm, fetched.body)

    assert fetched.path.read_text(encoding="utf-8") == original_raw

    # Valid update succeeds.
    good_fm = dict(fetched.frontmatter)
    good_fm["description"] = "Updated description."
    updated = update_agent(agents_dir, "alpha-agent", good_fm, "# Alpha\n\nUpdated body.")
    assert updated.frontmatter["description"] == "Updated description."

    delete_agent(agents_dir, "alpha-agent")
    with pytest.raises(AgentNotFoundError):
        get_agent(agents_dir, "alpha-agent")


@pytest.mark.parametrize(
    "secret_snippet",
    [
        "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
        "ghp_1234567890abcdefghijklmnop",
        "github_pat_1234567890abcdefghijklmnop",
        "AIzaSyDummyKeyValueForTesting1234567890123",
        "AKIAIOSFODNN7EXAMPLE",
        "sk-proj-abcdefghijklmnopqrstuvwxyz123456",
        "xoxb-1234567890-abcdefghij",
    ],
)
def test_secret_scanner_blocks_secrets(secret_snippet: str) -> None:
    fm = _sample_frontmatter("secret-test")
    body = f"# Instructions\n\nToken: {secret_snippet}\n"
    res = validate_agent_data("secret-test", fm, body, raw=body)
    assert not res.valid
    assert any("Potential secret detected" in err for err in res.errors)


def test_validator_checks_schema_fields() -> None:
    fm = {
        "name": "wrong-name",
        "description": " ",
        "tools": ["valid", ""],
        "mainAgent": "yes",
        "commandExecutionPolicy": "nope",
    }
    res = validate_agent_data("expected-name", fm, "   ")
    assert not res.valid
    assert len(res.errors) >= 5


def test_cli_end_to_end_json_and_rm_gates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agents_dir = tmp_path / "agents"
    agents_dir.mkdir()

    # add
    rc = main(
        [
            "--dir",
            str(agents_dir),
            "--json",
            "add",
            "helper-one",
            "--description",
            "Helper one agent",
            "--policy",
            "sandbox",
            "--tools",
            "view_file,grep_search",
            "--subagent",
            "--no-main-agent",
        ]
    )
    assert rc == 0
    add_out = json.loads(capsys.readouterr().out)
    assert add_out["ok"] is True
    assert add_out["agent"]["frontmatter"]["subagent"] is True
    assert add_out["agent"]["frontmatter"]["mainAgent"] is False

    # list --subagent --json
    rc = main(["--dir", str(agents_dir), "--json", "list", "--subagent"])
    assert rc == 0
    list_out = json.loads(capsys.readouterr().out)
    assert list_out["count"] == 1
    assert list_out["agents"][0]["name"] == "helper-one"

    # show --section frontmatter --json
    rc = main(["--dir", str(agents_dir), "--json", "show", "helper-one", "--section", "frontmatter"])
    assert rc == 0
    show_out = json.loads(capsys.readouterr().out)
    assert "body" not in show_out
    assert show_out["frontmatter"]["name"] == "helper-one"

    # edit valid
    rc = main(
        [
            "--dir",
            str(agents_dir),
            "--json",
            "edit",
            "helper-one",
            "--set",
            "model=pro",
            "--add-tool",
            "run_command",
            "--remove-tool",
            "grep_search",
        ]
    )
    assert rc == 0
    edit_out = json.loads(capsys.readouterr().out)
    assert edit_out["agent"]["frontmatter"]["model"] == "pro"
    assert edit_out["agent"]["frontmatter"]["tools"] == ["view_file", "run_command"]

    # edit invalid -> exit 1, file untouched
    before = (agents_dir / "helper-one" / "agent.md").read_text(encoding="utf-8")
    rc = main(
        [
            "--dir",
            str(agents_dir),
            "--json",
            "edit",
            "helper-one",
            "--set",
            "commandExecutionPolicy=bad",
        ]
    )
    assert rc == 1
    capsys.readouterr()
    assert (agents_dir / "helper-one" / "agent.md").read_text(encoding="utf-8") == before

    # validate --json
    rc = main(["--dir", str(agents_dir), "--json", "validate"])
    assert rc == 0
    val_out = json.loads(capsys.readouterr().out)
    assert val_out["ok"] is True
    assert val_out["count"] == 1

    # rm without --force or --dry-run -> exit 2
    rc = main(["--dir", str(agents_dir), "--json", "rm", "helper-one"])
    assert rc == 2
    capsys.readouterr()
    assert (agents_dir / "helper-one").is_dir()

    # rm --dry-run
    rc = main(["--dir", str(agents_dir), "--json", "rm", "helper-one", "--dry-run"])
    assert rc == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert dry_out["dry_run"] is True
    assert (agents_dir / "helper-one").is_dir()

    # rm --force
    rc = main(["--dir", str(agents_dir), "--json", "rm", "helper-one", "--force"])
    assert rc == 0
    rm_out = json.loads(capsys.readouterr().out)
    assert rm_out["removed"] == "helper-one"
    assert not (agents_dir / "helper-one").exists()


def test_skill_print_and_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = main(["--json", "skill", "print"])
    assert rc == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["name"] == "agy-agent-manager"
    assert "agyctl validate" in printed["content"]

    target = tmp_path / "skills" / "agy-agent-manager" / "SKILL.md"
    rc = main(["--json", "skill", "install", "--target", str(target)])
    assert rc == 0
    installed = json.loads(capsys.readouterr().out)
    assert installed["ok"] is True
    assert target.is_file()
    assert "agy-agent-manager" in target.read_text(encoding="utf-8")


def test_version_and_doctor_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    assert "0.1.0a1" in capsys.readouterr().out

    rc = main(["--dir", str(tmp_path), "--json", "doctor"])
    assert rc in (0, 1)
    doc_out = json.loads(capsys.readouterr().out)
    assert doc_out["version"] == "0.1.0a1"


def test_help_outputs_and_help_subcommand(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0
    root_help = capsys.readouterr().out
    assert "agyctl [GLOBAL OPTIONS] <command> [OPTIONS] [ARGS]" in root_help
    assert "agyctl help <command>" in root_help

    with pytest.raises(SystemExit) as exc_info:
        main(["add", "--help"])
    assert exc_info.value.code == 0
    add_help = capsys.readouterr().out
    add_help_norm = " ".join(add_help.split())
    assert "sandbox = run commands in sandbox [default]" in add_help_norm
    assert "view_file, grep_search,replace_file_content,write_to_file,run_command" in add_help_norm or "view_file,grep_search" in add_help
    assert "Examples:" in add_help

    with pytest.raises(SystemExit) as exc_info:
        main(["edit", "--help"])
    assert exc_info.value.code == 0
    edit_help = capsys.readouterr().out
    edit_help_norm = " ".join(edit_help.split())
    for key in (
        "description",
        "model",
        "commandExecutionPolicy",
        "mainAgent",
        "subagent",
        "hidden",
        "inheritCustomizations",
        "inheritMcp",
        "tools",
    ):
        assert key in edit_help_norm
    assert "Examples:" in edit_help

    rc = main(["help", "add"])
    assert rc == 0
    help_add_out = capsys.readouterr().out
    help_add_norm = " ".join(help_add_out.split())
    assert "sandbox = run commands in sandbox [default]" in help_add_norm
    assert "Examples:" in help_add_out
