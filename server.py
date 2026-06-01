from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Literal

from bleak import BleakClient, BleakScanner
from bleak.exc import BleakError
from fastmcp import FastMCP


mcp = FastMCP(name="Clawdmeter Bridge")

SERVICE_UUID = "4c41555a-4465-7669-6365-000000000001"
RX_CHAR_UUID = "4c41555a-4465-7669-6365-000000000002"

DEFAULT_NAMES = {
    "ESP32S3-Watch",
    "Claude Controller",
    "Clawdmeter",
    "Claudemeter",
}
DEVICE_NAME = os.getenv("CLAWDMETER_DEVICE_NAME", "ESP32S3-Watch")
SCAN_TIMEOUT = float(os.getenv("CLAWDMETER_SCAN_TIMEOUT", "8"))
CONFIG_PATH = Path.home() / ".config" / "clawdmeter-mcp" / "config.json"


def _config_read() -> dict[str, Any]:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _config_write(data: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _limit(value: str, max_len: int) -> str:
    value = value.replace("\r", " ").replace("\n", " ").strip()
    return value[:max_len]


def _norm_uuid(value: str) -> str:
    return value.lower()


def _match_device(name: str | None, service_uuids: list[str] | None) -> bool:
    names = set(DEFAULT_NAMES)
    if DEVICE_NAME:
        names.add(DEVICE_NAME)
    if name in names:
        return True
    return _norm_uuid(SERVICE_UUID) in {_norm_uuid(u) for u in service_uuids or []}


async def _discover(timeout: float) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    except TypeError:
        devices = await BleakScanner.discover(timeout=timeout)
        for dev in devices:
            records.append(
                {
                    "address": dev.address,
                    "name": dev.name,
                    "matched": _match_device(dev.name, None),
                    "service_uuids": [],
                }
            )
        return records

    for _addr, pair in found.items():
        dev, adv = pair
        service_uuids = list(getattr(adv, "service_uuids", []) or [])
        records.append(
            {
                "address": dev.address,
                "name": dev.name or getattr(adv, "local_name", None),
                "matched": _match_device(dev.name or getattr(adv, "local_name", None), service_uuids),
                "service_uuids": service_uuids,
                "rssi": getattr(adv, "rssi", None),
            }
        )
    return records


async def _resolve_target(target: str | None, timeout: float) -> str:
    if target:
        return target

    cfg = _config_read()
    cached = cfg.get("target")
    if isinstance(cached, str) and cached:
        return cached

    devices = await _discover(timeout)
    for dev in devices:
        if dev["matched"]:
            cfg["target"] = dev["address"]
            _config_write(cfg)
            return dev["address"]

    raise RuntimeError("No Clawdmeter device found. Enable Bluetooth advertising on the watch and retry.")


async def _write_payload(payload: dict[str, Any], target: str | None, timeout: float) -> dict[str, Any]:
    address = await _resolve_target(target, timeout)
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if len(encoded) > 512:
        raise ValueError(f"Payload is {len(encoded)} bytes; firmware limit is 512 bytes")

    try:
        async with BleakClient(address, timeout=timeout) as client:
            await client.write_gatt_char(RX_CHAR_UUID, encoded, response=False)
    except BleakError as exc:
        cfg = _config_read()
        if cfg.get("target") == address and target is None:
            cfg.pop("target", None)
            _config_write(cfg)
        raise RuntimeError(f"BLE write failed for {address}: {exc}") from exc

    return {"ok": True, "target": address, "bytes": len(encoded), "payload": payload}


@mcp.tool
async def scan_clawdmeter_devices(timeout: float = SCAN_TIMEOUT) -> list[dict[str, Any]]:
    """Scan for nearby Clawdmeter-compatible BLE devices."""
    return await _discover(timeout)


@mcp.tool
async def set_clawdmeter_target(address: str) -> dict[str, Any]:
    """Cache a BLE address for later Clawdmeter tool calls."""
    cfg = _config_read()
    cfg["target"] = address.strip()
    _config_write(cfg)
    return {"ok": True, "target": cfg["target"], "config": str(CONFIG_PATH)}


@mcp.tool
async def send_message(
    message: str,
    agent: Literal["codex", "claude-code", "opencode", "agent", "user"] = "agent",
    level: Literal["info", "warn", "error"] = "info",
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Show a short agent message on the Clawdmeter Usage page."""
    payload = {
        "agent": _limit(agent, 15),
        "msg": _limit(message, 95),
        "level": level,
        "ok": True,
    }
    return await _write_payload(payload, target=target, timeout=timeout)


@mcp.tool
async def clear_message(
    agent: Literal["codex", "claude-code", "opencode", "agent", "user"] = "agent",
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Clear the agent message line on the Clawdmeter Usage page."""
    return await _write_payload({"agent": _limit(agent, 15), "msg": "", "level": "info", "ok": True},
                                target=target, timeout=timeout)


@mcp.tool
async def update_usage(
    session_pct: float | None = None,
    session_reset_mins: int | None = None,
    weekly_pct: float | None = None,
    weekly_reset_mins: int | None = None,
    status: str = "allowed",
    agent: str = "agent",
    message: str = "",
    level: Literal["info", "warn", "error"] = "info",
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Push Claude-style usage metrics and an optional agent message."""
    payload: dict[str, Any] = {"st": _limit(status, 15), "ok": True}
    if session_pct is not None:
        payload["s"] = max(0, min(100, session_pct))
    if session_reset_mins is not None:
        payload["sr"] = session_reset_mins
    if weekly_pct is not None:
        payload["w"] = max(0, min(100, weekly_pct))
    if weekly_reset_mins is not None:
        payload["wr"] = weekly_reset_mins
    if message:
        payload["agent"] = _limit(agent, 15)
        payload["msg"] = _limit(message, 95)
        payload["level"] = level
    return await _write_payload(payload, target=target, timeout=timeout)


@mcp.tool
async def send_raw_payload(
    payload: dict[str, Any],
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Send a raw JSON payload to the Clawdmeter RX characteristic."""
    return await _write_payload(payload, target=target, timeout=timeout)


ANIM_GROUPS: dict[str | int, dict[str, Any]] = {
    0: {"name": "idle", "animations": ["expression sleep", "idle breathe", "idle blink", "expression wink"]},
    1: {"name": "active", "animations": ["idle look around", "work think", "work coding"]},
    2: {"name": "heavy", "animations": ["dance sway", "expression surprise", "dance bounce"]},
    3: {"name": "extreme", "animations": ["dance bounce dj", "dance sway dj", "dance djmix"]},
    "idle": {"name": "idle", "animations": ["expression sleep", "idle breathe", "idle blink", "expression wink"]},
    "active": {"name": "active", "animations": ["idle look around", "work think", "work coding"]},
    "heavy": {"name": "heavy", "animations": ["dance sway", "expression surprise", "dance bounce"]},
    "extreme": {"name": "extreme", "animations": ["dance bounce dj", "dance sway dj", "dance djmix"]},
}


ALL_ANIMATIONS = [
    "idle breathe", "idle blink", "idle look around",
    "expression wink", "expression surprise", "expression sleep",
    "dance bounce", "dance sway", "dance bounce dj", "dance sway dj", "dance djmix",
    "work coding", "work think",
]


@mcp.tool
async def list_animation_groups() -> dict[str, Any]:
    """List available animation groups on the Clawdmeter splash page."""
    return {
        "groups": {
            str(k): v for k, v in ANIM_GROUPS.items() if isinstance(k, int)
        },
        "all_animations": ALL_ANIMATIONS,
        "usage": "Call set_animation with group=0..3 or name=idle/active/heavy/extreme. Call play_animation with a specific name. Pass 'auto' to resume automatic rate-based switching.",
    }


@mcp.tool
async def play_animation(
    name: str,
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Play a specific animation by name on the Clawdmeter. Use list_animation_groups to see all names."""
    if name.strip().lower() == "auto":
        return await _write_payload({"ok": True, "anim": None, "anim_name": None}, target=target, timeout=timeout)

    matched = [a for a in ALL_ANIMATIONS if a == name.strip().lower()]
    if not matched:
        raise ValueError(f"Unknown animation '{name}'. Available: {', '.join(ALL_ANIMATIONS)}")

    return await _write_payload(
        {"ok": True, "anim_name": matched[0]},
        target=target, timeout=timeout,
    )


@mcp.tool
async def set_animation(
    group: str | int,
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Set the Clawdmeter splash animation group. Use 0..3, name like 'idle'/'active'/'heavy'/'extreme', or 'auto' to restore automatic switching."""
    if isinstance(group, str) and group.strip().lower() == "auto":
        anim_value = None
    elif isinstance(group, int) or (isinstance(group, str) and group.strip().isdigit()):
        g = int(group)
        if g < 0 or g > 3:
            raise ValueError(f"Group must be 0..3, got {g}")
        anim_value = g
    else:
        key = group.strip().lower()
        name_to_int = {v["name"]: k for k, v in ANIM_GROUPS.items() if isinstance(k, int)}
        if key not in name_to_int:
            raise ValueError(f"Unknown animation group '{group}'. Use 0..3, idle/active/heavy/extreme, or auto.")
        anim_value = name_to_int[key]

    payload: dict[str, Any] = {"ok": True}
    if anim_value is not None:
        payload["anim"] = anim_value
    else:
        payload["anim"] = None
    return await _write_payload(payload, target=target, timeout=timeout)


from usage_tracker import (
    record_usage as _record_usage,
    get_usage as _get_usage,
    reset_session as _reset_session,
    format_summary as _format_summary,
    estimate_cost as _estimate_cost,
)


@mcp.tool
async def track_usage(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> dict[str, Any]:
    """Record token usage from an API call. Call this after each MiMo API request to track cumulative usage."""
    data = _record_usage(model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens)
    s = data["session"]
    return {
        "recorded": True,
        "session_tokens": s["input_tokens"] + s["output_tokens"],
        "session_cost_cny": s["estimated_cost_cny"],
        "session_requests": s["request_count"],
    }


@mcp.tool
async def get_usage_stats() -> dict[str, Any]:
    """Get current usage statistics (session, daily, total)."""
    data = _get_usage()
    return data


@mcp.tool
async def get_usage_summary() -> str:
    """Get a human-readable usage summary for session, today, and total."""
    return _format_summary()


@mcp.tool
async def push_usage_to_watch(
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Push current session usage stats to the Clawdmeter watch display."""
    data = _get_usage()
    s = data["session"]
    total_tokens = s["input_tokens"] + s["output_tokens"]
    # Estimate a "session percentage" based on cost (rough: ¥10 = 100%)
    session_pct = min(100.0, s["estimated_cost_cny"] / 10.0 * 100.0)

    cost_str = f"CNY{s['estimated_cost_cny']:.2f}"
    token_str = f"{total_tokens // 1000}k" if total_tokens >= 1000 else str(total_tokens)
    msg = f"{s['request_count']}req {token_str}tok {cost_str}"

    payload = {
        "ok": True,
        "s": round(session_pct, 1),
        "sr": -1,
        "agent": "mimo-tracker",
        "msg": msg,
        "level": "info",
    }
    return await _write_payload(payload, target=target, timeout=timeout)


@mcp.tool
async def reset_usage_session() -> dict[str, Any]:
    """Reset session token counters (daily and total are preserved)."""
    _reset_session()
    return {"ok": True, "message": "Session counters reset"}


if __name__ == "__main__":
    mcp.run()
