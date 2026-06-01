"""Persistent token usage tracker for MiMo API.

Tracks input/output tokens and estimated cost across sessions.
Data is stored in ~/.config/clawdmeter-mcp/usage.json.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

USAGE_PATH = Path.home() / ".config" / "clawdmeter-mcp" / "usage.json"

# MiMo pricing (CNY per 1M tokens) — as of 2026-06
PRICING: dict[str, dict[str, float]] = {
    "mimo-v2.5-pro":  {"input": 3.00, "input_cache": 0.025, "output": 6.00},
    "mimo-v2.5":      {"input": 1.00, "input_cache": 0.02,  "output": 2.00},
    "mimo-v2-pro":    {"input": 3.00, "input_cache": 0.025, "output": 6.00},
    "mimo-v2-omni":   {"input": 1.00, "input_cache": 0.02,  "output": 2.00},
    "mimo-v2-flash":  {"input": 0.70, "input_cache": 0.07,  "output": 2.10},
}


def _default_data() -> dict[str, Any]:
    return {
        "session": {
            "start_ts": time.time(),
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "estimated_cost_cny": 0.0,
            "request_count": 0,
        },
        "daily": {},
        "total": {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "estimated_cost_cny": 0.0,
            "request_count": 0,
        },
    }


def _load() -> dict[str, Any]:
    try:
        data = json.loads(USAGE_PATH.read_text(encoding="utf-8"))
        if "session" in data and "total" in data:
            return data
    except (OSError, json.JSONDecodeError, KeyError):
        pass
    return _default_data()


def _save(data: dict[str, Any]) -> None:
    USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    USAGE_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _today_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def estimate_cost(model: str, input_tokens: int, output_tokens: int,
                  cache_read: int = 0) -> float:
    """Estimate cost in CNY for given token counts."""
    pricing = PRICING.get(model, PRICING.get("mimo-v2.5"))
    input_miss = max(0, input_tokens - cache_read)
    cost = (input_miss * pricing["input"]
            + cache_read * pricing["input_cache"]
            + output_tokens * pricing["output"]) / 1_000_000
    return round(cost, 6)


def record_usage(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> dict[str, Any]:
    """Record a single API call's token usage and return updated stats."""
    cost = estimate_cost(model, input_tokens, output_tokens, cache_read_tokens)
    today = _today_key()

    data = _load()

    # Session
    s = data["session"]
    s["input_tokens"] += input_tokens
    s["output_tokens"] += output_tokens
    s["cache_read_tokens"] += cache_read_tokens
    s["cache_write_tokens"] += cache_write_tokens
    s["estimated_cost_cny"] = round(s["estimated_cost_cny"] + cost, 6)
    s["request_count"] += 1

    # Daily
    if today not in data["daily"]:
        data["daily"][today] = {"input_tokens": 0, "output_tokens": 0,
                                "cache_read_tokens": 0, "estimated_cost_cny": 0.0,
                                "request_count": 0}
    d = data["daily"][today]
    d["input_tokens"] += input_tokens
    d["output_tokens"] += output_tokens
    d["cache_read_tokens"] += cache_read_tokens
    d["estimated_cost_cny"] = round(d["estimated_cost_cny"] + cost, 6)
    d["request_count"] += 1

    # Total
    t = data["total"]
    t["input_tokens"] += input_tokens
    t["output_tokens"] += output_tokens
    t["cache_read_tokens"] += cache_read_tokens
    t["cache_write_tokens"] += cache_write_tokens
    t["estimated_cost_cny"] = round(t["estimated_cost_cny"] + cost, 6)
    t["request_count"] += 1

    _save(data)
    return data


def reset_session() -> None:
    """Reset session counters (keeps daily and total)."""
    data = _load()
    data["session"] = {
        "start_ts": time.time(),
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "estimated_cost_cny": 0.0,
        "request_count": 0,
    }
    _save(data)


def get_usage() -> dict[str, Any]:
    """Get current usage stats."""
    return _load()


def format_summary(data: dict[str, Any] | None = None, symbol: str = "CNY") -> str:
    """Format a human-readable usage summary."""
    if data is None:
        data = _load()
    s = data["session"]
    t = data["total"]
    today = _today_key()
    d = data["daily"].get(today, {"input_tokens": 0, "output_tokens": 0,
                                   "estimated_cost_cny": 0.0, "request_count": 0})

    lines = [
        f"Session: {s['request_count']} calls, "
        f"{s['input_tokens'] + s['output_tokens']:,} tokens, "
        f"{symbol} {s['estimated_cost_cny']:.4f}",
        f"Today:   {d['request_count']} calls, "
        f"{d['input_tokens'] + d['output_tokens']:,} tokens, "
        f"{symbol} {d['estimated_cost_cny']:.4f}",
        f"Total:   {t['request_count']} calls, "
        f"{t['input_tokens'] + t['output_tokens']:,} tokens, "
        f"{symbol} {t['estimated_cost_cny']:.4f}",
    ]
    return "\n".join(lines)
