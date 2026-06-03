from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from typing import Any

import server


ACTIVITIES = (
    "idle",
    "thinking",
    "editing",
    "building",
    "testing",
    "done",
    "blocked",
    "error",
    "heavy",
    "extreme",
)


def _usage_summary(result: dict[str, Any]) -> dict[str, Any]:
    usage = result.get("usage")
    if not isinstance(usage, dict):
        return {}

    daily = usage.get("daily")
    if not isinstance(daily, dict):
        return {"status": usage.get("status")}

    return {
        "status": usage.get("status"),
        "used_pct": daily.get("used_pct"),
        "used_usd": daily.get("used_usd"),
        "remaining_usd": daily.get("remaining_usd"),
        "total_usd": daily.get("total_usd"),
        "reset_mins": daily.get("reset_mins"),
    }


def _print_result(kind: str, result: dict[str, Any]) -> None:
    event: dict[str, Any] = {
        "kind": kind,
        "ok": bool(result.get("ok")),
        "target": result.get("target"),
        "bytes": result.get("bytes"),
    }
    payload = result.get("payload")
    if isinstance(payload, dict):
        event["payload"] = payload

    usage = _usage_summary(result)
    if usage:
        event["usage"] = usage

    print(json.dumps(event, ensure_ascii=False, separators=(",", ":")), flush=True)


def _print_error(kind: str, exc: Exception) -> None:
    print(
        json.dumps(
            {"kind": kind, "ok": False, "error": str(exc)},
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        file=sys.stderr,
        flush=True,
    )


async def _run_usage(args: argparse.Namespace) -> int:
    while True:
        started_at = time.monotonic()
        try:
            result = await server.push_usage_to_watch(
                platform=args.platform,
                target=args.target,
                timeout=args.timeout,
            )
            _print_result("usage", result)
        except Exception as exc:  # Keep the background loop alive by default.
            _print_error("usage", exc)
            if args.fail_fast:
                return 1

        if args.once:
            return 0

        elapsed = time.monotonic() - started_at
        await asyncio.sleep(max(1.0, args.interval - elapsed))


async def _send_state(
    activity: str,
    mood: str,
    agent: str,
    message: str,
    level: str,
    session_pct: float | None,
    session_reset_mins: int | None,
    weekly_pct: float | None,
    weekly_reset_mins: int | None,
    target: str | None,
    timeout: float,
) -> dict[str, Any]:
    return await server.set_pet_state(
        activity=activity,  # type: ignore[arg-type]
        mood=mood,
        agent=agent,
        message=message,
        level=level,  # type: ignore[arg-type]
        session_pct=session_pct,
        session_reset_mins=session_reset_mins,
        weekly_pct=weekly_pct,
        weekly_reset_mins=weekly_reset_mins,
        target=target,
        timeout=timeout,
    )


async def _safe_send_state(kind: str, **kwargs: Any) -> bool:
    try:
        result = await _send_state(**kwargs)
        _print_result(kind, result)
        return True
    except Exception as exc:
        _print_error(kind, exc)
        return False


async def _run_state(args: argparse.Namespace) -> int:
    ok = await _safe_send_state(
        "state",
        activity=args.activity,
        mood=args.mood,
        agent=args.agent,
        message=args.message,
        level=args.level,
        session_pct=args.session_pct,
        session_reset_mins=args.session_reset_mins,
        weekly_pct=args.weekly_pct,
        weekly_reset_mins=args.weekly_reset_mins,
        target=args.target,
        timeout=args.timeout,
    )
    return 0 if ok else 1


async def _run_wrapped_command(args: argparse.Namespace) -> int:
    cmd = list(args.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print("run requires a command after --", file=sys.stderr)
        return 2

    await _safe_send_state(
        "state:start",
        activity=args.activity,
        mood=args.mood,
        agent=args.agent,
        message=args.message or "Running command",
        level=args.level,
        session_pct=None,
        session_reset_mins=None,
        weekly_pct=None,
        weekly_reset_mins=None,
        target=args.target,
        timeout=args.timeout,
    )

    if args.shell:
        proc = await asyncio.create_subprocess_shell(subprocess.list2cmdline(cmd))
    else:
        proc = await asyncio.create_subprocess_exec(*cmd)
    return_code = await proc.wait()

    if return_code == 0:
        await _safe_send_state(
            "state:success",
            activity=args.success_activity,
            mood="happy",
            agent=args.agent,
            message=args.success_message or "Command passed",
            level="info",
            session_pct=None,
            session_reset_mins=None,
            weekly_pct=None,
            weekly_reset_mins=None,
            target=args.target,
            timeout=args.timeout,
        )
    else:
        await _safe_send_state(
            "state:failure",
            activity=args.failure_activity,
            mood="stressed",
            agent=args.agent,
            message=args.failure_message or f"Command failed: {return_code}",
            level="error",
            session_pct=None,
            session_reset_mins=None,
            weekly_pct=None,
            weekly_reset_mins=None,
            target=args.target,
            timeout=args.timeout,
        )
    return return_code


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Automatically push Clawdmeter usage and coding state updates."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    usage = sub.add_parser("usage", help="Push usage once or on a timer.")
    usage.add_argument("--platform", choices=("local", "mimo", "tracker", "codex", "openai"), default="codex")
    usage.add_argument("--interval", type=float, default=60.0, help="Seconds between pushes.")
    usage.add_argument("--timeout", type=float, default=server.SCAN_TIMEOUT)
    usage.add_argument("--target", default=None, help="Optional BLE address override.")
    usage.add_argument("--once", action="store_true", help="Push once and exit.")
    usage.add_argument("--fail-fast", action="store_true", help="Exit after the first failed push.")

    state = sub.add_parser("state", help="Push one coding lifecycle state.")
    state.add_argument("activity", choices=ACTIVITIES)
    state.add_argument("--mood", default="")
    state.add_argument("--agent", default="agent")
    state.add_argument("--message", default="")
    state.add_argument("--level", choices=("info", "warn", "error"), default="info")
    state.add_argument("--session-pct", type=float, default=None)
    state.add_argument("--session-reset-mins", type=int, default=None)
    state.add_argument("--weekly-pct", type=float, default=None)
    state.add_argument("--weekly-reset-mins", type=int, default=None)
    state.add_argument("--timeout", type=float, default=server.SCAN_TIMEOUT)
    state.add_argument("--target", default=None, help="Optional BLE address override.")

    run = sub.add_parser("run", help="Send state before and after a command.")
    run.add_argument("--activity", choices=ACTIVITIES, default="building")
    run.add_argument("--success-activity", choices=ACTIVITIES, default="done")
    run.add_argument("--failure-activity", choices=ACTIVITIES, default="error")
    run.add_argument("--mood", default="")
    run.add_argument("--agent", default="agent")
    run.add_argument("--message", default="")
    run.add_argument("--success-message", default="")
    run.add_argument("--failure-message", default="")
    run.add_argument("--level", choices=("info", "warn", "error"), default="info")
    run.add_argument("--timeout", type=float, default=server.SCAN_TIMEOUT)
    run.add_argument("--target", default=None, help="Optional BLE address override.")
    run.add_argument("--shell", action="store_true", help="Run the command through the platform shell.")
    run.add_argument("cmd", nargs=argparse.REMAINDER)
    return parser


async def _main_async(argv: list[str]) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "usage":
        return await _run_usage(args)
    if args.command == "state":
        return await _run_state(args)
    if args.command == "run":
        return await _run_wrapped_command(args)
    raise ValueError(f"Unsupported command: {args.command}")


def main(argv: list[str] | None = None) -> int:
    try:
        return asyncio.run(_main_async(argv or sys.argv[1:]))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
