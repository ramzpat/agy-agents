#!/usr/bin/env python3
"""Validate first, then sync agent definitions to a target agy directory."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = Path.home() / ".config" / "agy" / "agents"


def main() -> int:
    rc = subprocess.call([sys.executable, str(ROOT / "scripts" / "validate_agents.py")])
    if rc != 0:
        return rc

    TARGET.mkdir(parents=True, exist_ok=True)
    synced = 0
    for child in sorted(ROOT.iterdir()):
        if not child.is_dir() or child.name.startswith((".", "_")) or child.name == "scripts":
            continue
        dest = TARGET / child.name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(child, dest, ignore=shutil.ignore_patterns("tests"))
        synced += 1

    print(f"SYNCED: {synced} agent(s) -> {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
