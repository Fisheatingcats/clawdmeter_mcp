from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Literal

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 compatibility
    tomllib = None  # type: ignore[assignment]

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
CODEX_CONFIG_PATH = Path.home() / ".codex" / "config.toml"
CODEX_USAGE_BASE_URL = os.getenv("CLAWDMETER_CODEX_USAGE_BASE_URL", "https://api.asxs.top")

# ── Persistent BLE connection cache ──────────────────────────────────
_ble_client: BleakClient | None = None
_ble_address: str | None = None
_ble_lock = asyncio.Lock()
_ble_disconnect_logged = False


def _on_ble_disconnect(client: BleakClient) -> None:
    """Callback fired when the BLE connection drops unexpectedly."""
    global _ble_client, _ble_address, _ble_disconnect_logged
    _ble_client = None
    _ble_address = None
    if not _ble_disconnect_logged:
        _ble_disconnect_logged = True


async def _get_ble_client(address: str, timeout: float) -> BleakClient:
    """Return a connected BleakClient, reusing the cached one if alive."""
    global _ble_client, _ble_address, _ble_disconnect_logged

    stale = None
    async with _ble_lock:
        if _ble_client is not None:
            try:
                if _ble_client.is_connected and _ble_address == address:
                    return _ble_client
            except Exception:
                pass
            stale = _ble_client
            _ble_client = None
            _ble_address = None

    # Close stale client outside the lock to avoid deadlock with disconnect callback
    if stale is not None:
        try:
            await stale.disconnect()
        except Exception:
            pass

    client = BleakClient(
        address,
        timeout=timeout,
        disconnected_callback=_on_ble_disconnect,
    )
    await client.connect(timeout=timeout)

    async with _ble_lock:
        _ble_client = client
        _ble_address = address
        _ble_disconnect_logged = False
    return client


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


def _minutes_until(reset_text: str | None) -> int | None:
    if not reset_text:
        return None
    try:
        from datetime import datetime, timezone

        prefix = "重置时间："
        value = reset_text.split(prefix, 1)[1] if prefix in reset_text else reset_text
        value = value.strip()
        if value.endswith(" UTC"):
            value = value[:-4] + "+00:00"
        reset_at = datetime.fromisoformat(value)
        if reset_at.tzinfo is None:
            reset_at = reset_at.replace(tzinfo=timezone.utc)
        seconds = (reset_at - datetime.now(timezone.utc)).total_seconds()
        return max(0, int(seconds // 60))
    except (IndexError, ValueError):
        return None


def _read_codex_api_key() -> str | None:
    for key in ("CLAWDMETER_CODEX_API_KEY", "CODEX_API_KEY", "OPENAI_API_KEY"):
        value = os.getenv(key)
        if value:
            return value

    try:
        text = CODEX_CONFIG_PATH.read_text(encoding="utf-8")
    except OSError:
        return None

    if tomllib is not None:
        try:
            data = tomllib.loads(text)
            provider_name = data.get("model_provider")
            providers = data.get("model_providers", {})
            if isinstance(provider_name, str) and isinstance(providers, dict):
                provider = providers.get(provider_name, {})
                if isinstance(provider, dict):
                    token = provider.get("experimental_bearer_token")
                    if isinstance(token, str) and token:
                        return token
        except tomllib.TOMLDecodeError:
            pass

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("experimental_bearer_token"):
            _, value = stripped.split("=", 1)
            return value.strip().strip("\"'")
    return None


def _request_json(url: str, api_key: str, timeout: float = 10) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "cc-switch/1.0",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Usage request failed with HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Usage request failed: {exc.reason}") from exc
    return json.loads(body)


def _normalize_codex_usage(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, list):
        message = raw.get("error", "Query failed") if isinstance(raw, dict) else "Query failed"
        raise RuntimeError(str(message))

    daily = None
    balance = None
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("planName", ""))
        if "每日" in name or "日额度" in name:
            daily = item
        elif "余额" in name:
            balance = item

    if daily is None:
        raise RuntimeError("Usage response does not contain a daily quota entry")

    total = float(daily.get("total", 0) or 0)
    used = float(daily.get("used", 0) or 0)
    remaining = float(daily.get("remaining", 0) or 0)
    pct = (used / total * 100) if total > 0 else 0.0
    reset_mins = _minutes_until(daily.get("extra"))
    status = "allowed"
    if total > 0 and remaining / total <= 0.1:
        status = "warn"
    if remaining <= 0:
        status = "blocked"

    return {
        "platform": "codex",
        "provider": "openai",
        "raw": raw,
        "daily": {
            "planName": daily.get("planName"),
            "total_usd": total,
            "used_usd": used,
            "remaining_usd": remaining,
            "used_pct": round(pct, 2),
            "reset_text": daily.get("extra"),
            "reset_mins": reset_mins,
            "unit": daily.get("unit", "USD"),
            "isValid": daily.get("isValid", True),
        },
        "balance": balance,
        "status": status,
    }


async def _get_platform_usage(platform: str, timeout: float = 10) -> dict[str, Any]:
    name = platform.strip().lower()
    if name in {"codex", "openai"}:
        api_key = _read_codex_api_key()
        if not api_key:
            raise RuntimeError(
                "No Codex API key found. Set CLAWDMETER_CODEX_API_KEY or configure Codex credentials."
            )
        base_url = CODEX_USAGE_BASE_URL.rstrip("/")
        raw = await asyncio.to_thread(_request_json, f"{base_url}/api/usage", api_key, timeout)
        return _normalize_codex_usage(raw)
    if name in {"local", "mimo", "tracker"}:
        return {"platform": "local", "usage": _get_usage(), "summary": _format_summary()}
    raise ValueError("Unsupported platform. Use 'codex'/'openai' or 'local'.")


def _norm_uuid(value: str) -> str:
    return value.lower()


def _match_device(name: str | None, service_uuids: list[str] | None) -> bool:
    names = set(DEFAULT_NAMES)
    if DEVICE_NAME:
        names.add(DEVICE_NAME)
    device_name = (name or "").strip()
    if device_name in names:
        return True
    if device_name.startswith("Clawdmeter"):
        return True
    return _norm_uuid(SERVICE_UUID) in {_norm_uuid(u) for u in service_uuids or []}


def _match_rank(device: dict[str, Any]) -> int:
    name = str(device.get("name") or "").strip()
    service_uuids = device.get("service_uuids")
    uuid_matches = _norm_uuid(SERVICE_UUID) in {
        _norm_uuid(u) for u in service_uuids or []
    }
    if uuid_matches:
        return 0
    if name.startswith("Clawdmeter"):
        return 1
    return 2


def _rssi_rank(device: dict[str, Any]) -> int:
    rssi = device.get("rssi")
    if isinstance(rssi, int):
        return -rssi
    return 999


def _rank_devices(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranked = sorted(
        devices,
        key=lambda dev: (
            0 if dev.get("matched") else 1,
            _match_rank(dev),
            _rssi_rank(dev),
            str(dev.get("name") or ""),
            str(dev.get("address") or ""),
        ),
    )
    selected = _config_read().get("target")
    result: list[dict[str, Any]] = []
    for index, dev in enumerate(ranked, start=1):
        item = dict(dev)
        item["index"] = index
        item["selected"] = bool(selected and item.get("address") == selected)
        result.append(item)
    return result


def _mark_selected(devices: list[dict[str, Any]], selected: str | None) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for dev in devices:
        item = dict(dev)
        item["selected"] = bool(selected and item.get("address") == selected)
        result.append(item)
    return result


def _store_scan(devices: list[dict[str, Any]]) -> None:
    cfg = _config_read()
    cfg["last_scan"] = devices
    _config_write(cfg)


async def _scan_and_store(timeout: float) -> list[dict[str, Any]]:
    devices = _rank_devices(await _discover(timeout))
    _store_scan(devices)
    return devices


def _select_from_devices(devices: list[dict[str, Any]], selection: str) -> dict[str, Any] | None:
    choice = selection.strip()
    if not choice:
        return None

    if choice.isdigit():
        index = int(choice)
        for dev in devices:
            if dev.get("index") == index:
                return dev

    choice_lower = choice.lower()
    for dev in devices:
        address = str(dev.get("address") or "").lower()
        name = str(dev.get("name") or "").lower()
        if choice_lower in {address, name}:
            return dev
    return None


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

    devices = await _scan_and_store(timeout)
    matched = [dev for dev in devices if dev["matched"]]
    if matched:
        dev = matched[0]
        cfg["target"] = dev["address"]
        _config_write(cfg)
        return dev["address"]

    raise RuntimeError("No Clawdmeter device found. Enable Bluetooth advertising on the watch and retry.")


async def _write_payload(payload: dict[str, Any], target: str | None, timeout: float) -> dict[str, Any]:
    global _ble_client, _ble_address
    address = await _resolve_target(target, timeout)
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    if len(encoded) > 512:
        raise ValueError(f"Payload is {len(encoded)} bytes; firmware limit is 512 bytes")

    for attempt in range(2):
        try:
            client = await _get_ble_client(address, timeout)
            await client.write_gatt_char(RX_CHAR_UUID, encoded, response=False)
            return {"ok": True, "target": address, "bytes": len(encoded), "payload": payload}
        except BleakError as exc:
            # Invalidate cached client so next attempt reconnects
            stale = None
            async with _ble_lock:
                stale = _ble_client
                _ble_client = None
                _ble_address = None
            if stale is not None:
                try:
                    await stale.disconnect()
                except Exception:
                    pass

            if attempt == 0:
                continue  # Retry once with fresh connection

            # Final failure — clear cached target if auto-resolved
            cfg = _config_read()
            if cfg.get("target") == address and target is None:
                cfg.pop("target", None)
                _config_write(cfg)
            raise RuntimeError(f"BLE write failed for {address}: {exc}") from exc

    return {"ok": False, "target": address}  # unreachable, satisfies type checker


@mcp.tool
async def scan_clawdmeter_devices(timeout: float = SCAN_TIMEOUT) -> list[dict[str, Any]]:
    """Scan nearby BLE devices and return a numbered list for selection."""
    return await _scan_and_store(timeout)


@mcp.tool
async def select_clawdmeter_device(selection: str, timeout: float = SCAN_TIMEOUT) -> dict[str, Any]:
    """Select a Clawdmeter target by scan index, BLE address, or exact device name."""
    cfg = _config_read()
    devices = cfg.get("last_scan")
    if not isinstance(devices, list) or not devices:
        devices = await _scan_and_store(timeout)

    dev = _select_from_devices(devices, selection)
    if dev is None:
        devices = await _scan_and_store(timeout)
        dev = _select_from_devices(devices, selection)
    if dev is None:
        raise RuntimeError("Selection not found. Run scan_clawdmeter_devices and choose an index or address.")

    dev = dict(dev)
    dev["selected"] = True
    cfg = _config_read()
    cfg["target"] = dev["address"]
    cfg["last_scan"] = _mark_selected(devices, dev["address"])
    _config_write(cfg)
    return {"ok": True, "target": dev["address"], "device": dev, "config": str(CONFIG_PATH)}


@mcp.tool
async def get_clawdmeter_target() -> dict[str, Any]:
    """Show the currently cached Clawdmeter BLE target."""
    cfg = _config_read()
    return {"target": cfg.get("target"), "config": str(CONFIG_PATH)}


@mcp.tool
async def clear_clawdmeter_target() -> dict[str, Any]:
    """Clear the cached Clawdmeter BLE target address."""
    cfg = _config_read()
    cfg.pop("target", None)
    _config_write(cfg)
    return {"ok": True, "config": str(CONFIG_PATH)}


@mcp.tool
async def set_clawdmeter_target(address: str) -> dict[str, Any]:
    """Cache a BLE address for later Clawdmeter tool calls."""
    cfg = _config_read()
    cfg["target"] = address.strip()
    _config_write(cfg)
    return {"ok": True, "target": cfg["target"], "config": str(CONFIG_PATH)}


@mcp.tool
async def disconnect_ble() -> dict[str, Any]:
    """Disconnect the persistent BLE connection to the Clawdmeter device."""
    global _ble_client, _ble_address
    stale = None
    async with _ble_lock:
        stale = _ble_client
        _ble_client = None
        _ble_address = None
    if stale is not None:
        try:
            await stale.disconnect()
        except Exception:
            pass
        return {"ok": True, "message": "BLE disconnected"}
    return {"ok": True, "message": "No active BLE connection"}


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

PET_ACTIVITY_GROUPS = {
    # ── clawd-on-desk compatible states ──
    "idle": 0,
    "thinking": 1,
    "working": 1,
    "juggling": 3,
    "attention": 0,
    "error": 3,
    "notification": 2,
    "sweeping": 1,
    "carrying": 2,
    "sleeping": 0,
    "yawning": 0,
    "dozing": 0,
    "collapsing": 0,
    "waking": 0,
    # ── backward-compat aliases ──
    "editing": 1,
    "building": 1,
    "testing": 1,
    "done": 0,
    "blocked": 2,
    "heavy": 2,
    "extreme": 3,
}

# Higher number = higher priority. Multi-session state resolution picks the
# highest-priority active state (mirrors clawd-on-desk state-priority.js).
STATE_PRIORITY: dict[str, int] = {
    "error": 8, "notification": 7, "sweeping": 6,
    "attention": 5, "carrying": 4, "juggling": 4,
    "working": 3, "thinking": 2, "idle": 1, "sleeping": 0,
}

# One-shot states auto-return to idle after a timeout (seconds).
ONESHOT_TIMEOUT: dict[str, float] = {
    "attention": 4, "error": 5, "sweeping": 5,
    "notification": 5, "carrying": 3,
}

_oneshot_task: asyncio.Task | None = None
_sleep_state: str | None = None  # tracks sleep sequence position

PET_ACTIVITY_ANIMATIONS = {
    # ── clawd-on-desk states ──
    "thinking": "work think",
    "working": "work coding",
    "juggling": "dance djmix",
    "attention": "expression wink",
    "notification": "expression surprise",
    "sweeping": "idle look around",
    "carrying": "dance sway",
    "sleeping": "expression sleep",
    "yawning": "expression sleep",
    "dozing": "expression sleep",
    "collapsing": "expression sleep",
    "waking": "expression sleep",
    # ── backward-compat aliases ──
    "editing": "work coding",
    "building": "work coding",
    "testing": "idle look around",
    "done": "expression wink",
    "blocked": "expression surprise",
    "error": "expression surprise",
}

PET_MOOD_ANIMATIONS = {
    "focused": "work think",
    "happy": "expression wink",
    "stressed": "expression surprise",
    "tired": "expression sleep",
    "sleepy": "expression sleep",
}

PET_ACTIVITY_MESSAGES = {
    # ── clawd-on-desk states ──
    "idle": "Idle",
    "thinking": "Thinking",
    "working": "Working",
    "juggling": "Multi-tasking",
    "attention": "Task complete",
    "error": "Error occurred",
    "notification": "Notification",
    "sweeping": "Compacting context",
    "carrying": "Creating worktree",
    "sleeping": "Zzz...",
    "yawning": "Yawning...",
    "dozing": "Dozing...",
    "collapsing": "Falling asleep...",
    "waking": "Waking up",
    # ── backward-compat aliases ──
    "editing": "Editing",
    "building": "Building",
    "testing": "Testing",
    "done": "Done",
    "blocked": "Blocked",
    "heavy": "High usage",
    "extreme": "Usage spike",
}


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


@mcp.tool
async def set_pet_state(
    activity: Literal[
        "idle", "thinking", "working", "juggling",
        "attention", "error", "notification",
        "sweeping", "carrying", "sleeping",
        "yawning", "dozing", "collapsing", "waking",
        # backward-compat
        "editing", "building", "testing", "done", "blocked", "heavy", "extreme",
    ] = "idle",
    mood: str = "",
    agent: str = "agent",
    message: str = "",
    level: Literal["info", "warn", "error"] = "info",
    session_pct: float | None = None,
    session_reset_mins: int | None = None,
    weekly_pct: float | None = None,
    weekly_reset_mins: int | None = None,
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Push an agent lifecycle state, optional usage metrics, and a matching pet animation.

    States follow clawd-on-desk conventions:
    idle → thinking → working → attention (done)
    SubagentStart → juggling
    PreCompact → sweeping, Elicitation → notification
    SessionEnd → sleeping, SessionStart while sleeping → waking
    One-shot states (attention/error/sweeping/notification/carrying) auto-return to idle.
    """
    global _oneshot_task, _sleep_state

    activity_key = activity.strip().lower()
    if activity_key not in PET_ACTIVITY_GROUPS:
        valid = ", ".join(PET_ACTIVITY_GROUPS)
        raise ValueError(f"Unknown activity '{activity}'. Available: {valid}")

    # ── Sleep sequence ──
    # SessionEnd → sleeping; SessionStart while sleeping → waking → idle
    if activity_key == "sleeping":
        _sleep_state = "sleeping"
    elif activity_key == "waking":
        _sleep_state = "waking"
    elif activity_key == "idle" and _sleep_state == "sleeping":
        activity_key = "waking"
        _sleep_state = "waking"
    elif activity_key not in {"yawning", "dozing", "collapsing", "waking", "sleeping"}:
        _sleep_state = None  # any real work event clears sleep state

    mood_key = mood.strip().lower()
    level_value = level
    warn_states = {"notification", "blocked", "carrying", "juggling", "heavy", "extreme", "sweeping"}
    if activity_key in warn_states and level_value == "info":
        level_value = "warn"
    if activity_key == "error":
        level_value = "error"

    default_msg = PET_ACTIVITY_MESSAGES.get(activity_key, activity_key.title())
    if mood_key and not message:
        display_msg = f"{mood_key}: {default_msg}"
    else:
        display_msg = message or default_msg

    ok_states = {"blocked", "error", "notification"}
    payload: dict[str, Any] = {
        "ok": activity_key not in ok_states and level_value != "error",
        "st": _limit(activity_key, 15),
        "agent": _limit(agent, 15),
        "msg": _limit(display_msg, 95),
        "level": level_value,
    }

    if session_pct is not None:
        payload["s"] = max(0, min(100, session_pct))
    if session_reset_mins is not None:
        payload["sr"] = session_reset_mins
    if weekly_pct is not None:
        payload["w"] = max(0, min(100, weekly_pct))
    if weekly_reset_mins is not None:
        payload["wr"] = weekly_reset_mins

    anim_name = PET_ACTIVITY_ANIMATIONS.get(activity_key)
    if not anim_name and activity_key == "idle":
        anim_name = PET_MOOD_ANIMATIONS.get(mood_key)
    if anim_name:
        payload["anim_name"] = anim_name
    else:
        payload["anim"] = PET_ACTIVITY_GROUPS[activity_key]

    result = await _write_payload(payload, target=target, timeout=timeout)

    # ── One-shot auto-return to idle ──
    timeout_s = ONESHOT_TIMEOUT.get(activity_key)
    if timeout_s is not None:
        if _oneshot_task and not _oneshot_task.done():
            _oneshot_task.cancel()
        _oneshot_task = asyncio.create_task(_oneshot_return(timeout_s, target, timeout))

    # ── Waking auto-return to idle ──
    if activity_key == "waking":
        if _oneshot_task and not _oneshot_task.done():
            _oneshot_task.cancel()
        _oneshot_task = asyncio.create_task(_oneshot_return(1.5, target, timeout))

    return result


async def _oneshot_return(delay: float, target: str | None, timeout: float) -> None:
    """After *delay* seconds, send an idle state to return the pet to rest."""
    await asyncio.sleep(delay)
    try:
        idle_msg = PET_ACTIVITY_MESSAGES["idle"]
        payload: dict[str, Any] = {
            "ok": True,
            "st": "idle",
            "agent": "system",
            "msg": idle_msg,
            "level": "info",
        }
        await _write_payload(payload, target=target, timeout=timeout)
    except Exception:
        pass  # best-effort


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
async def get_platform_usage(
    platform: Literal["codex", "openai", "local", "mimo", "tracker"] = "codex",
    timeout: float = 10,
) -> dict[str, Any]:
    """Get real platform usage. 'codex'/'openai' queries the provider usage endpoint."""
    return await _get_platform_usage(platform, timeout=timeout)


@mcp.tool
async def push_usage_to_watch(
    platform: Literal["local", "mimo", "tracker", "codex", "openai"] = "local",
    target: str | None = None,
    timeout: float = SCAN_TIMEOUT,
) -> dict[str, Any]:
    """Push usage stats to the Clawdmeter watch display."""
    if platform in {"codex", "openai"}:
        usage = await _get_platform_usage(platform, timeout=10)
        daily = usage["daily"]
        pct = float(daily["used_pct"])
        remaining = float(daily["remaining_usd"])
        total = float(daily["total_usd"])
        used = float(daily["used_usd"])
        reset_mins = daily.get("reset_mins")
        msg = f"${used:.2f}/${total:.0f} rem ${remaining:.2f}"
        payload = {
            "ok": True,
            "st": usage["status"],
            "s": round(pct, 1),
            "sr": reset_mins if isinstance(reset_mins, int) else -1,
            "agent": "codex",
            "msg": _limit(msg, 95),
            "level": "warn" if usage["status"] != "allowed" else "info",
        }
        result = await _write_payload(payload, target=target, timeout=timeout)
        result["usage"] = usage
        return result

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
