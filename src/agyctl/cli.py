"""Command-line interface for agyctl."""

from __future__ import annotations

import argparse
import importlib.resources as resources
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

from agyctl import __version__
from agyctl.store import (
    AgentExistsError,
    AgentNotFoundError,
    AgentParseError,
    AgentRecord,
    AgentValidationError,
    create_agent,
    delete_agent,
    get_agent,
    list_agent_dirs,
    load_agent,
    parse_agent_markdown,
    resolve_agents_dir,
    serialize_agent_markdown,
    update_agent,
)
from agyctl.validator import (
    BOOL_FIELDS,
    ValidationResult,
    run_live_smoke_test,
    validate_agent_data,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2


def _read_package_text(package: str, filename: str) -> str:
    return resources.files(package).joinpath(filename).read_text(encoding="utf-8")


def _emit_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def _emit_error(message: str, use_json: bool, code: int = EXIT_ERROR, details: Any = None) -> int:
    if use_json:
        err: dict[str, Any] = {"ok": False, "error": message}
        if details is not None:
            err["details"] = details
        _emit_json(err)
    else:
        print(f"Error: {message}", file=sys.stderr)
        if isinstance(details, list):
            for item in details:
                print(f"  - {item}", file=sys.stderr)
    return code


def _parse_bool_value(raw: str) -> bool:
    lowered = raw.strip().lower()
    if lowered in {"true", "1", "yes", "on"}:
        return True
    if lowered in {"false", "0", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean value: {raw!r} (expected true/false)")


def _parse_csv_list(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


def _cmd_doctor(args: argparse.Namespace) -> int:
    agents_dir = resolve_agents_dir(getattr(args, "dir", None))
    use_json = bool(getattr(args, "json", False))

    agy_bin = shutil.which("agy")
    dir_exists = agents_dir.is_dir()
    dir_writable = dir_exists and os.access(agents_dir, os.W_OK)

    valid_count = 0
    invalid_agents: list[dict[str, Any]] = []

    if dir_exists:
        for agent_dir in list_agent_dirs(agents_dir):
            agent_file = agent_dir / "agent.md"
            if not agent_file.is_file():
                invalid_agents.append(
                    {"name": agent_dir.name, "errors": ["Missing agent.md"]}
                )
                continue
            try:
                record = load_agent(agent_dir)
            except AgentParseError as exc:
                invalid_agents.append({"name": agent_dir.name, "errors": [str(exc)]})
                continue
            res = validate_agent_data(
                record.name, record.frontmatter, record.body, raw=record.raw
            )
            if res.valid:
                valid_count += 1
            else:
                invalid_agents.append({"name": agent_dir.name, "errors": res.errors})

    healthy = bool(agy_bin) and dir_exists and dir_writable and len(invalid_agents) == 0
    payload = {
        "ok": healthy,
        "version": __version__,
        "agy_binary": agy_bin,
        "agents_dir": str(agents_dir),
        "agents_dir_exists": dir_exists,
        "agents_dir_writable": dir_writable,
        "valid_agents": valid_count,
        "invalid_agents": len(invalid_agents),
        "issues": invalid_agents,
    }

    if use_json:
        _emit_json(payload)
    else:
        print(f"agy binary:       {agy_bin or 'NOT FOUND'}")
        print(f"agents dir:       {agents_dir}")
        print(f"dir exists:       {'yes' if dir_exists else 'no'}")
        print(f"dir writable:     {'yes' if dir_writable else 'no'}")
        print(f"valid agents:     {valid_count}")
        print(f"invalid agents:   {len(invalid_agents)}")
        for item in invalid_agents:
            print(f"  - {item['name']}: {'; '.join(item['errors'])}")

    return EXIT_OK if healthy else EXIT_ERROR


def _cmd_list(args: argparse.Namespace) -> int:
    agents_dir = resolve_agents_dir(getattr(args, "dir", None))
    use_json = bool(getattr(args, "json", False))

    records: list[AgentRecord] = []
    parse_errors: list[dict[str, str]] = []
    for agent_dir in list_agent_dirs(agents_dir):
        if not (agent_dir / "agent.md").is_file():
            continue
        try:
            records.append(load_agent(agent_dir))
        except AgentParseError as exc:
            parse_errors.append({"name": agent_dir.name, "error": str(exc)})

    filtered: list[AgentRecord] = []
    search = (args.search or "").strip().lower()
    for rec in records:
        fm = rec.frontmatter
        if args.subagent and not fm.get("subagent", False):
            continue
        if args.main_agent and not fm.get("mainAgent", False):
            continue
        if search:
            haystack = f"{rec.name} {fm.get('description', '')}".lower()
            if search not in haystack:
                continue
        filtered.append(rec)

    if use_json:
        _emit_json(
            {
                "agents_dir": str(agents_dir),
                "count": len(filtered),
                "agents": [
                    {
                        "name": r.name,
                        "description": r.frontmatter.get("description", ""),
                        "model": r.frontmatter.get("model"),
                        "policy": r.frontmatter.get("commandExecutionPolicy"),
                        "mainAgent": bool(r.frontmatter.get("mainAgent", False)),
                        "subagent": bool(r.frontmatter.get("subagent", False)),
                        "path": str(r.path),
                    }
                    for r in filtered
                ],
                "parse_errors": parse_errors,
            }
        )
    else:
        if not filtered:
            print(f"No matching agents found in {agents_dir}")
        else:
            for r in filtered:
                fm = r.frontmatter
                flags: list[str] = []
                if fm.get("mainAgent"):
                    flags.append("main")
                if fm.get("subagent"):
                    flags.append("sub")
                flag_str = f"[{','.join(flags)}]" if flags else "[-]"
                desc = str(fm.get("description", "")).strip()
                if len(desc) > 72:
                    desc = desc[:69] + "..."
                print(f"{r.name:<22} {flag_str:<12} {desc}")
        for err in parse_errors:
            print(f"Warning: skipped {err['name']}: {err['error']}", file=sys.stderr)

    return EXIT_OK


def _cmd_show(args: argparse.Namespace) -> int:
    agents_dir = resolve_agents_dir(getattr(args, "dir", None))
    use_json = bool(getattr(args, "json", False))

    try:
        record = get_agent(agents_dir, args.name)
    except AgentNotFoundError as exc:
        return _emit_error(str(exc), use_json, code=EXIT_USAGE)
    except AgentParseError as exc:
        return _emit_error(str(exc), use_json, code=EXIT_ERROR)

    section = args.section
    if use_json:
        payload: dict[str, Any] = {"name": record.name, "path": str(record.path)}
        if section in ("frontmatter", "all"):
            payload["frontmatter"] = record.frontmatter
        if section in ("body", "all"):
            payload["body"] = record.body
        _emit_json(payload)
    else:
        if section == "frontmatter":
            print(
                yaml.safe_dump(
                    record.frontmatter,
                    sort_keys=False,
                    default_flow_style=False,
                    allow_unicode=True,
                ).rstrip("\n")
            )
        elif section == "body":
            print(record.body.rstrip("\n"))
        else:
            print(record.raw.rstrip("\n"))
    return EXIT_OK


def _resolve_body_input(body: str | None, body_file: str | None) -> str | None:
    if body is not None and body_file is not None:
        raise ValueError("Specify only one of --body or --body-file.")
    if body_file is not None:
        path = Path(body_file).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"Body file not found: {path}")
        return path.read_text(encoding="utf-8")
    return body


def _cmd_add(args: argparse.Namespace) -> int:
    agents_dir = resolve_agents_dir(getattr(args, "dir", None))
    use_json = bool(getattr(args, "json", False))

    template_raw = _read_package_text("agyctl.templates", "agent.md")
    fm, body = parse_agent_markdown(template_raw)
    fm["name"] = args.name

    if args.description is not None:
        fm["description"] = args.description
    if args.model is not None:
        fm["model"] = args.model
    if args.policy is not None:
        fm["commandExecutionPolicy"] = args.policy
    if args.tools is not None:
        fm["tools"] = _parse_csv_list(args.tools)
    if args.main_agent is not None:
        fm["mainAgent"] = args.main_agent
    if args.subagent is not None:
        fm["subagent"] = args.subagent

    try:
        custom_body = _resolve_body_input(args.body, args.body_file)
    except (ValueError, FileNotFoundError) as exc:
        return _emit_error(str(exc), use_json, code=EXIT_USAGE)

    if custom_body is not None:
        body = custom_body

    try:
        record = create_agent(agents_dir, args.name, fm, body)
    except AgentExistsError as exc:
        return _emit_error(str(exc), use_json, code=EXIT_ERROR)
    except AgentValidationError as exc:
        return _emit_error(
            "Validation failed; agent not created.",
            use_json,
            code=EXIT_ERROR,
            details=exc.result.errors,
        )

    if use_json:
        _emit_json({"ok": True, "agent": record.to_dict(include_body=False)})
    else:
        print(f"Created agent '{record.name}' at {record.path}")
    return EXIT_OK


def _open_in_editor(initial_text: str) -> str:
    editor = os.environ.get("EDITOR") or os.environ.get("VISUAL") or "vi"
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".md", prefix="agyctl-edit-", delete=False, encoding="utf-8"
    ) as tmp:
        tmp.write(initial_text)
        tmp_path = Path(tmp.name)
    try:
        proc = subprocess.run([editor, str(tmp_path)], check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"Editor '{editor}' exited with status {proc.returncode}.")
        return tmp_path.read_text(encoding="utf-8")
    finally:
        tmp_path.unlink(missing_ok=True)


def _cmd_edit(args: argparse.Namespace) -> int:
    agents_dir = resolve_agents_dir(getattr(args, "dir", None))
    use_json = bool(getattr(args, "json", False))

    try:
        record = get_agent(agents_dir, args.name)
    except AgentNotFoundError as exc:
        return _emit_error(str(exc), use_json, code=EXIT_USAGE)
    except AgentParseError as exc:
        return _emit_error(str(exc), use_json, code=EXIT_ERROR)

    fm = dict(record.frontmatter)
    body = record.body

    if args.editor:
        try:
            edited_raw = _open_in_editor(record.raw)
            fm, body = parse_agent_markdown(edited_raw)
        except (RuntimeError, AgentParseError) as exc:
            return _emit_error(str(exc), use_json, code=EXIT_ERROR)
    else:
        for item in args.set or []:
            if "=" not in item:
                return _emit_error(
                    f"Invalid --set argument {item!r}; expected key=value.",
                    use_json,
                    code=EXIT_USAGE,
                )
            key, val = item.split("=", 1)
            key = key.strip()
            if key in BOOL_FIELDS:
                try:
                    fm[key] = _parse_bool_value(val)
                except ValueError as exc:
                    return _emit_error(str(exc), use_json, code=EXIT_USAGE)
            elif key == "tools":
                fm["tools"] = _parse_csv_list(val)
            else:
                fm[key] = val

        tools = list(fm.get("tools") or [])
        if not isinstance(tools, list):
            return _emit_error(
                "Existing 'tools' field is not a list.", use_json, code=EXIT_ERROR
            )
        for tool_name in args.add_tool or []:
            if tool_name and tool_name not in tools:
                tools.append(tool_name)
                fm["tools"] = tools
        for tool_name in args.remove_tool or []:
            if tool_name in tools:
                tools.remove(tool_name)
                fm["tools"] = tools

        try:
            custom_body = _resolve_body_input(args.body, args.body_file)
        except (ValueError, FileNotFoundError) as exc:
            return _emit_error(str(exc), use_json, code=EXIT_USAGE)
        if custom_body is not None:
            body = custom_body

    try:
        updated = update_agent(agents_dir, args.name, fm, body)
    except AgentValidationError as exc:
        return _emit_error(
            "Validation failed; existing agent.md was not modified.",
            use_json,
            code=EXIT_ERROR,
            details=exc.result.errors,
        )

    if use_json:
        _emit_json({"ok": True, "agent": updated.to_dict(include_body=False)})
    else:
        print(f"Updated agent '{updated.name}' at {updated.path}")
    return EXIT_OK


def _cmd_rm(args: argparse.Namespace) -> int:
    agents_dir = resolve_agents_dir(getattr(args, "dir", None))
    use_json = bool(getattr(args, "json", False))

    try:
        record = get_agent(agents_dir, args.name)
    except AgentNotFoundError as exc:
        return _emit_error(str(exc), use_json, code=EXIT_USAGE)
    except AgentParseError:
        agent_dir = agents_dir / args.name
        if not agent_dir.is_dir():
            return _emit_error(
                f"Agent '{args.name}' not found in {agents_dir}",
                use_json,
                code=EXIT_USAGE,
            )
        record = AgentRecord(
            name=args.name,
            path=agent_dir / "agent.md",
            frontmatter={},
            body="",
            raw="",
        )

    target_dir = record.path.parent
    if args.dry_run:
        if use_json:
            _emit_json(
                {
                    "ok": True,
                    "dry_run": True,
                    "name": args.name,
                    "target_dir": str(target_dir),
                }
            )
        else:
            print(f"[dry-run] Would remove directory: {target_dir}")
        return EXIT_OK

    if not args.force:
        return _emit_error(
            f"Refusing to remove '{args.name}' without --force (use --dry-run to preview).",
            use_json,
            code=EXIT_USAGE,
        )

    removed_dir = delete_agent(agents_dir, args.name)
    if use_json:
        _emit_json({"ok": True, "removed": args.name, "target_dir": str(removed_dir)})
    else:
        print(f"Removed agent '{args.name}' ({removed_dir})")
    return EXIT_OK


def _cmd_validate(args: argparse.Namespace) -> int:
    agents_dir = resolve_agents_dir(getattr(args, "dir", None))
    use_json = bool(getattr(args, "json", False))

    if args.name:
        agent_dir = agents_dir / args.name
        if not agent_dir.is_dir():
            return _emit_error(
                f"Agent '{args.name}' not found in {agents_dir}",
                use_json,
                code=EXIT_USAGE,
            )
        targets = [agent_dir]
    else:
        targets = list_agent_dirs(agents_dir)

    results: list[dict[str, Any]] = []
    all_valid = True

    for agent_dir in targets:
        name = agent_dir.name
        agent_file = agent_dir / "agent.md"
        if not agent_file.is_file():
            res = ValidationResult(valid=False, errors=["Missing agent.md"])
        else:
            try:
                record = load_agent(agent_dir)
                res = validate_agent_data(
                    record.name, record.frontmatter, record.body, raw=record.raw
                )
            except AgentParseError as exc:
                res = ValidationResult(valid=False, errors=[str(exc)])

        entry: dict[str, Any] = {"name": name, **res.to_dict()}

        if res.valid and args.live:
            live_ok, live_msg = run_live_smoke_test(name)
            entry["live"] = {"ok": live_ok, "output": live_msg}
            if not live_ok:
                entry["valid"] = False
                entry["errors"].append(f"Live smoke test failed: {live_msg}")

        if not entry["valid"]:
            all_valid = False
        results.append(entry)

    if use_json:
        _emit_json(
            {
                "ok": all_valid,
                "agents_dir": str(agents_dir),
                "count": len(results),
                "results": results,
            }
        )
    else:
        if not results:
            print(f"No agents found in {agents_dir}")
        for entry in results:
            status = "PASS" if entry["valid"] else "FAIL"
            print(f"[{status}] {entry['name']}")
            for err in entry["errors"]:
                print(f"  - {err}")

    return EXIT_OK if all_valid else EXIT_ERROR


def _cmd_run(args: argparse.Namespace) -> int:
    agents_dir = resolve_agents_dir(getattr(args, "dir", None))
    use_json = bool(getattr(args, "json", False))

    try:
        get_agent(agents_dir, args.name)
    except AgentNotFoundError as exc:
        return _emit_error(str(exc), use_json, code=EXIT_USAGE)
    except AgentParseError as exc:
        return _emit_error(str(exc), use_json, code=EXIT_ERROR)

    cmd = ["agy", "run", "--agent", args.name]
    if args.mode:
        cmd.extend(["--mode", args.mode])
    if args.model:
        cmd.extend(["--model", args.model])
    if args.effort:
        cmd.extend(["--effort", args.effort])
    cmd.extend(["--prompt", args.prompt])

    try:
        proc = subprocess.run(cmd, capture_output=use_json, text=True, check=False)
    except FileNotFoundError:
        return _emit_error("'agy' binary not found in PATH.", use_json, code=EXIT_ERROR)

    if use_json:
        _emit_json(
            {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
            }
        )
    return EXIT_OK if proc.returncode == 0 else EXIT_ERROR


def _cmd_skill_print(args: argparse.Namespace) -> int:
    use_json = bool(getattr(args, "json", False))
    content = _read_package_text("agyctl.skill", "SKILL.md")
    if use_json:
        _emit_json({"name": "agy-agent-manager", "content": content})
    else:
        print(content.rstrip("\n"))
    return EXIT_OK


def _cmd_skill_install(args: argparse.Namespace) -> int:
    use_json = bool(getattr(args, "json", False))
    content = _read_package_text("agyctl.skill", "SKILL.md")

    if args.target:
        raw_target = Path(args.target).expanduser()
        target_path = (
            raw_target if raw_target.suffix == ".md" else raw_target / "SKILL.md"
        )
    else:
        target_path = Path.home() / ".agents" / "skills" / "agy-agent-manager" / "SKILL.md"

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(content, encoding="utf-8")

    if use_json:
        _emit_json({"ok": True, "installed_to": str(target_path)})
    else:
        print(f"Installed SKILL.md to {target_path}")
    return EXIT_OK


def _cmd_help(args: argparse.Namespace, parser: argparse.ArgumentParser, subparser_map: dict[str, argparse.ArgumentParser]) -> int:
    target = getattr(args, "target_command", None)
    if not target:
        parser.print_help()
        return EXIT_OK
    sub = subparser_map.get(target)
    if sub is None:
        return _emit_error(f"Unknown command: {target}", bool(getattr(args, "json", False)), code=EXIT_USAGE)
    sub.print_help()
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    fmt = argparse.RawDescriptionHelpFormatter

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--dir",
        default=argparse.SUPPRESS,
        metavar="PATH",
        help="Override agents directory (default: AGY_AGENTS_DIR or ~/.gemini/config/agents).",
    )
    common.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Emit machine-readable JSON output.",
    )

    parser = argparse.ArgumentParser(
        prog="agyctl",
        formatter_class=fmt,
        description=(
            "Local-first CLI and Skill for managing agy agents.\n\n"
            "Grammar:\n"
            "  agyctl [GLOBAL OPTIONS] <command> [OPTIONS] [ARGS]"
        ),
        epilog=(
            "Quickstart:\n"
            "  agyctl doctor\n"
            "  agyctl list --subagent\n"
            "  agyctl add my-agent --description \"Code reviewer\" --policy sandbox\n"
            "  agyctl edit my-agent --set model=inherit --add-tool run_command\n\n"
            "Run 'agyctl <command> --help' (or 'agyctl help <command>') for detailed flags and examples."
        ),
        parents=[common],
    )
    parser.add_argument("-V", "--version", action="version", version=f"agyctl {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_doctor = subparsers.add_parser(
        "doctor",
        parents=[common],
        formatter_class=fmt,
        help="Check agy binary, agents dir, and agent health.",
        epilog=(
            "Examples:\n"
            "  agyctl doctor\n"
            "  agyctl doctor --json"
        ),
    )
    p_doctor.set_defaults(func=_cmd_doctor)

    p_list = subparsers.add_parser(
        "list",
        parents=[common],
        formatter_class=fmt,
        help="List local agents.",
        epilog=(
            "Examples:\n"
            "  agyctl list\n"
            "  agyctl list --subagent --search review\n"
            "  agyctl list --main-agent --json"
        ),
    )
    p_list.add_argument("--subagent", action="store_true", help="Only show subagents (subagent: true).")
    p_list.add_argument("--main-agent", action="store_true", help="Only show main agents (mainAgent: true).")
    p_list.add_argument("--search", metavar="TEXT", help="Filter by case-insensitive substring in name or description.")
    p_list.set_defaults(func=_cmd_list)

    p_show = subparsers.add_parser(
        "show",
        parents=[common],
        formatter_class=fmt,
        help="Show an agent's frontmatter and/or body.",
        epilog=(
            "Examples:\n"
            "  agyctl show my-agent\n"
            "  agyctl show my-agent --section frontmatter --json"
        ),
    )
    p_show.add_argument("name", help="Agent directory name.")
    p_show.add_argument(
        "--section",
        choices=("frontmatter", "body", "all"),
        default="all",
        help="Which section to display (default: all).",
    )
    p_show.set_defaults(func=_cmd_show)

    p_add = subparsers.add_parser(
        "add",
        parents=[common],
        formatter_class=fmt,
        help="Create a new agent from the bundled template.",
        epilog=(
            "Examples:\n"
            "  # Read-only research agent\n"
            "  agyctl add repo-reader --description \"Read-only codebase explorer\" \\\n"
            "    --policy off --tools view_file,grep_search,find_by_name\n\n"
            "  # Coding agent with sandboxed command execution\n"
            "  agyctl add code-worker --description \"Implements features and runs tests\" \\\n"
            "    --model inherit --policy sandbox \\\n"
            "    --tools view_file,grep_search,replace_file_content,write_to_file,run_command"
        ),
    )
    p_add.add_argument("name", help="Agent name (lowercase alphanumeric + hyphens, e.g. my-agent).")
    p_add.add_argument("--description", help="Agent description (shown in agent listings and routing).")
    p_add.add_argument("--model", metavar="MODEL", help="Model identifier or 'inherit' (default: inherit).")
    p_add.add_argument(
        "--policy",
        choices=("sandbox", "auto", "off", "ask"),
        help=(
            "commandExecutionPolicy value: "
            "sandbox = run commands in sandbox [default]; "
            "auto = auto-approve commands; "
            "ask = prompt before running; "
            "off = disable command execution."
        ),
    )
    p_add.add_argument(
        "--tools",
        metavar="TOOL[,TOOL...]",
        help=(
            "Comma-separated list of allowed tools, e.g. "
            "view_file,grep_search,replace_file_content,write_to_file,run_command "
            "(pass \"\" for none)."
        ),
    )
    p_add.add_argument(
        "--main-agent",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Set mainAgent boolean (default: true).",
    )
    p_add.add_argument(
        "--subagent",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Set subagent boolean (default: true).",
    )
    p_add.add_argument("--body", help="Markdown body text (system prompt).")
    p_add.add_argument("--body-file", metavar="PATH", help="Path to Markdown body file.")
    p_add.set_defaults(func=_cmd_add)

    p_edit = subparsers.add_parser(
        "edit",
        parents=[common],
        formatter_class=fmt,
        help="Edit an existing agent.",
        epilog=(
            "Examples:\n"
            "  agyctl edit my-agent --set model=inherit --set commandExecutionPolicy=sandbox\n"
            "  agyctl edit my-agent --add-tool run_command --remove-tool write_to_file\n"
            "  agyctl edit my-agent --editor"
        ),
    )
    p_edit.add_argument("name", help="Agent directory name.")
    p_edit.add_argument(
        "--set",
        action="append",
        metavar="KEY=VAL",
        help=(
            "Set a frontmatter field (repeatable). Valid keys: description, model, "
            "commandExecutionPolicy (sandbox|auto|off|ask), mainAgent, subagent, hidden, "
            "inheritCustomizations, inheritMcp (booleans: true|false), tools (comma-separated)."
        ),
    )
    p_edit.add_argument(
        "--add-tool",
        action="append",
        metavar="TOOL",
        help="Add a tool to frontmatter.tools (repeatable, e.g. run_command).",
    )
    p_edit.add_argument(
        "--remove-tool",
        action="append",
        metavar="TOOL",
        help="Remove a tool from frontmatter.tools (repeatable, e.g. run_command).",
    )
    p_edit.add_argument("--body", help="Replace Markdown body text.")
    p_edit.add_argument("--body-file", metavar="PATH", help="Replace Markdown body from file.")
    p_edit.add_argument(
        "--editor", action="store_true", help="Open agent.md in $EDITOR."
    )
    p_edit.set_defaults(func=_cmd_edit)

    p_rm = subparsers.add_parser(
        "rm",
        parents=[common],
        formatter_class=fmt,
        help="Remove an agent directory.",
        epilog=(
            "Examples:\n"
            "  agyctl rm my-agent --dry-run\n"
            "  agyctl rm my-agent --force"
        ),
    )
    p_rm.add_argument("name", help="Agent directory name.")
    p_rm.add_argument(
        "--force", action="store_true", help="Confirm deletion of the agent directory."
    )
    p_rm.add_argument(
        "--dry-run", action="store_true", help="Preview deletion without removing files."
    )
    p_rm.set_defaults(func=_cmd_rm)

    p_validate = subparsers.add_parser(
        "validate",
        parents=[common],
        formatter_class=fmt,
        help="Validate one or all local agents.",
        epilog=(
            "Examples:\n"
            "  agyctl validate\n"
            "  agyctl validate my-agent --live"
        ),
    )
    p_validate.add_argument("name", nargs="?", help="Optional single agent name (omit to validate all).")
    p_validate.add_argument(
        "--live",
        action="store_true",
        help="Run a live plan-mode smoke test via agy run.",
    )
    p_validate.set_defaults(func=_cmd_validate)

    p_run = subparsers.add_parser(
        "run",
        parents=[common],
        formatter_class=fmt,
        help="Run an agent via agy run.",
        epilog=(
            "Examples:\n"
            "  agyctl run my-agent --prompt \"Summarize this repo\" --mode plan\n"
            "  agyctl run my-agent --prompt \"Fix failing tests\" --mode accept-edits --effort high"
        ),
    )
    p_run.add_argument("name", help="Agent directory name.")
    p_run.add_argument("--prompt", required=True, help="Prompt to pass to agy run.")
    p_run.add_argument(
        "--mode",
        choices=("plan", "accept-edits", "auto"),
        help="Execution mode (plan, accept-edits, or auto).",
    )
    p_run.add_argument("--model", metavar="MODEL", help="Override model.")
    p_run.add_argument(
        "--effort",
        choices=("none", "low", "medium", "high", "xhigh", "max"),
        help="Override reasoning effort level.",
    )
    p_run.set_defaults(func=_cmd_run)

    p_skill = subparsers.add_parser(
        "skill",
        parents=[common],
        formatter_class=fmt,
        help="Print or install the bundled SKILL.md.",
        epilog=(
            "Examples:\n"
            "  agyctl skill print\n"
            "  agyctl skill install"
        ),
    )
    skill_sub = p_skill.add_subparsers(dest="skill_command", required=True)

    p_skill_print = skill_sub.add_parser(
        "print", parents=[common], formatter_class=fmt, help="Print the bundled SKILL.md."
    )
    p_skill_print.set_defaults(func=_cmd_skill_print)

    p_skill_install = skill_sub.add_parser(
        "install", parents=[common], formatter_class=fmt, help="Install the bundled SKILL.md."
    )
    p_skill_install.add_argument(
        "--target",
        metavar="PATH",
        help="Destination file or directory (default: ~/.agents/skills/agy-agent-manager/SKILL.md).",
    )
    p_skill_install.set_defaults(func=_cmd_skill_install)

    subparser_map: dict[str, argparse.ArgumentParser] = {
        "doctor": p_doctor,
        "list": p_list,
        "show": p_show,
        "add": p_add,
        "edit": p_edit,
        "rm": p_rm,
        "validate": p_validate,
        "run": p_run,
        "skill": p_skill,
    }

    p_help = subparsers.add_parser(
        "help",
        parents=[common],
        formatter_class=fmt,
        help="Show help for agyctl or a specific command.",
    )
    p_help.add_argument(
        "target_command",
        nargs="?",
        metavar="COMMAND",
        choices=tuple(subparser_map.keys()),
        help="Command to show help for.",
    )
    p_help.set_defaults(
        func=lambda a: _cmd_help(a, parser, subparser_map)
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
