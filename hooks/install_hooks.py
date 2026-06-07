#!/usr/bin/env python3
"""Install Clawdmeter hooks into Claude Code settings.json.

Adds hook entries that notify the ESP32 Clawdmeter device on
Claude Code lifecycle events (thinking, building, done, error, etc.).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SETTINGS_PATH = Path.home() / ".claude" / "settings.json"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
VENV_PYTHON = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
HOOK_SCRIPT = PROJECT_ROOT / "hooks" / "clawdmeter_hook.py"

EVENTS = [
    "SessionStart",
    "SessionEnd",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "Stop",
    "StopFailure",
    "SubagentStart",
    "SubagentStop",
    "Notification",
    "Elicitation",
    "PreCompact",
    "PostCompact",
]

MARKER = "clawdmeter_hook.py"


def _build_hook_command(event: str) -> str:
    python_path = str(VENV_PYTHON).replace("/", "\\")
    hook_path = str(HOOK_SCRIPT).replace("\\", "/")
    return f'& "{python_path}" "{hook_path}" {event}'


def _make_hook_entry(event: str) -> dict:
    return {
        "type": "command",
        "command": _build_hook_command(event),
        "shell": "powershell",
        "timeout": 5,
        "async": True,
    }


def _is_clawdmeter_hook(entry: dict) -> bool:
    hooks = entry.get("hooks", [])
    for h in hooks:
        if isinstance(h, dict) and MARKER in h.get("command", ""):
            return True
    return False


def install() -> None:
    if not SETTINGS_PATH.exists():
        print(f"Error: {SETTINGS_PATH} not found. Run Claude Code once first.")
        sys.exit(1)

    settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    hooks = settings.setdefault("hooks", {})
    added = 0

    for event in EVENTS:
        entries = hooks.get(event, [])
        # Remove existing clawdmeter hooks
        entries = [e for e in entries if not _is_clawdmeter_hook(e)]
        # Add new clawdmeter hook
        entries.append({
            "matcher": "",
            "hooks": [_make_hook_entry(event)],
        })
        hooks[event] = entries
        added += 1

    SETTINGS_PATH.write_text(
        json.dumps(settings, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Installed {added} Clawdmeter hooks into {SETTINGS_PATH}")


def uninstall() -> None:
    if not SETTINGS_PATH.exists():
        print("Settings file not found, nothing to remove.")
        return

    settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    hooks = settings.get("hooks", {})
    removed = 0

    for event in EVENTS:
        entries = hooks.get(event, [])
        filtered = [e for e in entries if not _is_clawdmeter_hook(e)]
        if len(filtered) < len(entries):
            removed += len(entries) - len(filtered)
        hooks[event] = filtered

    SETTINGS_PATH.write_text(
        json.dumps(settings, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Removed {removed} Clawdmeter hooks from {SETTINGS_PATH}")


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--uninstall":
        uninstall()
    else:
        install()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
