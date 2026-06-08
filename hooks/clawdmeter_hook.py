#!/usr/bin/env python3
"""Claude Code hook script for Clawdmeter ESP32 device.

Reads event JSON from stdin, maps Claude Code lifecycle events to
clawdmeter activities, and sends state via BLE.

Usage: python clawdmeter_hook.py <EventName>
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time

# Resolve project root (parent of hooks/)
PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))

# Debounce: skip rapid-fire PreToolUse/PostToolUse for the same activity
_DEBOUNCE_SECS = 2.0
_DEBOUNCE_FILE = os.path.join(PROJECT_ROOT, ".hook_last_state")

# Claude Code event → clawdmeter activity mapping
# Follows clawd-on-desk conventions (see hooks/clawd-hook.js EVENT_TO_STATE)
EVENT_ACTIVITY = {
    "SessionStart": "idle",
    "SessionEnd": "sleeping",
    "UserPromptSubmit": "thinking",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "PostToolUseFailure": "error",
    "Stop": "attention",
    "StopFailure": "error",
    "SubagentStart": "juggling",
    "SubagentStop": "working",
    "Notification": "notification",
    "Elicitation": "notification",
    "PreCompact": "sweeping",
    # PostCompact: auto-compact → thinking (work resumes), manual /compact → idle
    "PostCompact": "thinking",
}

TOOL_ACTIVITY = {
    "Edit": "working",
    "Write": "working",
    "MultiEdit": "working",
    "NotebookEdit": "working",
    "Bash": "working",
    "Agent": "juggling",
    "Task": "juggling",
}


def _read_stdin_json() -> dict:
    """Read JSON from stdin (non-blocking, returns empty dict on failure)."""
    try:
        data = sys.stdin.read()
        return json.loads(data) if data.strip() else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _should_debounce(activity: str) -> bool:
    """Return True if this activity was already sent within the debounce window."""
    try:
        now = time.monotonic()
        if os.path.exists(_DEBOUNCE_FILE):
            with open(_DEBOUNCE_FILE, "r") as f:
                data = json.loads(f.read())
            if data.get("activity") == activity and (now - data.get("ts", 0)) < _DEBOUNCE_SECS:
                return True
        with open(_DEBOUNCE_FILE, "w") as f:
            f.write(json.dumps({"activity": activity, "ts": now}))
    except (OSError, json.JSONDecodeError):
        pass
    return False


def _get_transcript_usage(transcript_path: str) -> tuple[float | None, str]:
    """Parse Claude Code transcript JSONL for real cumulative token usage.

    Returns (session_pct, summary_str).
    session_pct: 0-100 percentage based on estimated cost (¥10 = 100%).
    summary_str: human-readable summary like "5req 80k CNY0.12".
    """
    try:
        import importlib
        sys.path.insert(0, PROJECT_ROOT)
        usage_tracker = importlib.import_module("usage_tracker")
        pricing = usage_tracker.PRICING

        total_input = 0
        total_output = 0
        total_cache_read = 0
        request_count = 0
        model = "mimo-v2.5"

        path = os.path.expanduser(transcript_path)
        if not os.path.exists(path):
            return None, ""

        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    entry = json.loads(line.strip())
                    if entry.get("type") != "assistant":
                        continue
                    msg = entry.get("message", {})
                    usage = msg.get("usage", {})
                    inp = usage.get("input_tokens", 0)
                    out = usage.get("output_tokens", 0)
                    if inp == 0 and out == 0:
                        continue
                    total_input += inp
                    total_output += out
                    total_cache_read += usage.get("cache_read_input_tokens", 0)
                    request_count += 1
                    m = msg.get("model", "")
                    if m:
                        model = m
                except (json.JSONDecodeError, AttributeError):
                    continue

        if request_count == 0:
            return None, ""

        cost = usage_tracker.estimate_cost(model, total_input, total_output, total_cache_read)
        session_pct = min(100.0, cost / 10.0 * 100.0)
        total_tokens = total_input + total_output
        tok_str = f"{total_tokens // 1000}k" if total_tokens >= 1000 else str(total_tokens)
        summary = f"{request_count}req {tok_str} CNY{cost:.2f}"
        return session_pct, summary
    except Exception:
        return None, ""


def _build_args(event: str, payload: dict) -> list[str] | None:
    """Map Claude Code event to set_pet_state arguments.

    Follows clawd-on-desk conventions with special-case handling for:
    - Task tool → juggling (synthetic SubagentStart)
    - PostCompact: manual → idle, auto → thinking
    - SessionEnd + source="clear" → sweeping (not sleeping)
    Returns None if the event should be skipped.
    """
    activity = EVENT_ACTIVITY.get(event)
    if activity is None:
        return None

    tool_name = payload.get("tool_name", "")
    source = payload.get("source", payload.get("reason", ""))

    # ── Special-case state resolution (mirrors clawd-hook.js buildStateBody) ──

    # PreToolUse(Task) → juggling (synthetic SubagentStart)
    if event == "PreToolUse" and tool_name == "Task":
        activity = "juggling"
    # Normal tool refinement
    elif event in ("PreToolUse", "PostToolUse") and tool_name:
        activity = TOOL_ACTIVITY.get(tool_name, activity)

    # PostCompact: manual /compact → idle, auto-compact → thinking
    if event == "PostCompact":
        trigger = payload.get("trigger", "")
        activity = "idle" if trigger == "manual" else "thinking"

    # SessionEnd + source="clear" → sweeping (clearing context, not sleeping)
    if event == "SessionEnd" and source == "clear":
        activity = "sweeping"

    # ── Build message ──
    if activity == "thinking":
        prompt = payload.get("prompt", "")
        if isinstance(prompt, str) and prompt.strip():
            message = prompt.strip().split("\n")[0][:40]
        else:
            message = "Thinking"
    elif activity == "working" and tool_name:
        message = f"Running {tool_name}"
    elif activity == "juggling":
        message = "Multi-tasking"
    elif activity == "attention":
        message = "Task complete"
    elif activity == "error":
        message = "Error occurred"
    elif activity == "notification":
        message = "Waiting for input"
    elif activity == "sweeping":
        message = "Compacting context"
    elif activity == "carrying":
        message = "Creating worktree"
    elif activity == "sleeping":
        message = "Zzz..."
    elif activity == "waking":
        message = "Waking up"
    else:
        message = ""

    # ── Mood ──
    mood_map = {
        "idle": "",
        "thinking": "focused",
        "working": "focused",
        "juggling": "focused",
        "attention": "happy",
        "error": "stressed",
        "notification": "",
        "sweeping": "",
        "carrying": "focused",
        "sleeping": "",
        "waking": "",
    }
    mood = mood_map.get(activity, "")

    # ── Level ──
    if activity == "error":
        level = "error"
    elif activity in {"notification", "carrying", "juggling", "sweeping"}:
        level = "warn"
    else:
        level = "info"

    args = ["state", activity]
    if mood:
        args.extend(["--mood", mood])
    args.extend(["--agent", "claude-code"])
    if message:
        args.extend(["--message", message])
    args.extend(["--level", level])
    return args


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    if not event or event not in EVENT_ACTIVITY:
        return 0

    payload = _read_stdin_json()
    args = _build_args(event, payload)
    if args is None:
        return 0

    activity = args[1]  # "idle", "thinking", etc.

    # Debounce rapid-fire PreToolUse/PostToolUse for the same activity
    if event in ("PreToolUse", "PostToolUse") and _should_debounce(activity):
        return 0

    # Parse remaining args
    mood = ""
    agent = "claude-code"
    message = ""
    level = "info"

    i = 2
    while i < len(args):
        if args[i] == "--mood" and i + 1 < len(args):
            mood = args[i + 1]
            i += 2
        elif args[i] == "--agent" and i + 1 < len(args):
            agent = args[i + 1]
            i += 2
        elif args[i] == "--message" and i + 1 < len(args):
            message = args[i + 1]
            i += 2
        elif args[i] == "--level" and i + 1 < len(args):
            level = args[i + 1]
            i += 2
        else:
            i += 1

    # Read real usage from transcript JSONL (most accurate source)
    transcript_path = payload.get("transcript_path", "")
    session_pct = None
    usage_summary = ""
    if transcript_path:
        session_pct, usage_summary = _get_transcript_usage(transcript_path)

    # Import server module from project root
    sys.path.insert(0, PROJECT_ROOT)
    try:
        import server
    except Exception:
        return 0

    try:
        kwargs: dict = {
            "activity": activity,
            "mood": mood,
            "agent": agent,
            "message": message,
            "level": level,
        }
        if session_pct is not None:
            kwargs["session_pct"] = session_pct
        # Enrich attention (Stop) message with real usage summary
        if activity == "attention" and usage_summary:
            kwargs["message"] = f"Done | {usage_summary}"

        result = asyncio.run(server.set_pet_state(**kwargs))
        ok = result.get("ok", False) if isinstance(result, dict) else False
        if not ok:
            print(
                json.dumps({"hook": "clawdmeter", "ok": False, "result": result}),
                file=sys.stderr,
            )
    except Exception as exc:
        print(
            json.dumps({"hook": "clawdmeter", "ok": False, "error": str(exc)}),
            file=sys.stderr,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
