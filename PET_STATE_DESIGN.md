# Clawdmeter Pet State Sync

This bridge treats Clawdmeter as a small ambient companion for an AI coding
session. The MCP server is the transport bridge. It cannot know every IDE or
agent state by itself, so the MCP client, wrapper, or hook should call the MCP
tools when work state or usage data changes.

## Data Flow

1. Agent or editor detects a lifecycle event.
2. Agent calls `set_pet_state`, `update_usage`, `send_message`, or
   `push_usage_to_watch`.
3. MCP writes a compact JSON payload to the BLE RX characteristic.
4. Firmware stores the payload in `cm_usage_data_t`.
5. Usage page refreshes text and quota bars from the latest generation.
6. Splash page consumes `anim` or `anim_name` and changes the pixel pet
   expression.

## Payload Contract

The firmware accepts compact JSON up to 512 bytes:

| Field | Meaning |
| --- | --- |
| `st` | Short status, for example `thinking`, `building`, `blocked`. |
| `agent` | Source label such as `codex`, `claude-code`, or `opencode`. |
| `msg` | Short message shown on the Usage page. |
| `level` | `info`, `warn`, or `error`. |
| `ok` | Boolean health flag. `false` is treated as an error state. |
| `s` | Current session usage percent, 0 to 100. |
| `sr` | Minutes until session reset, or `-1` when unknown. |
| `w` | Weekly usage percent, 0 to 100. |
| `wr` | Minutes until weekly reset, or `-1` when unknown. |
| `anim` | Animation group override: `0` idle, `1` active, `2` heavy, `3` extreme, or `null` for auto. |
| `anim_name` | Exact animation name, for example `work coding` or `expression wink`. |

Use `set_pet_state` for normal lifecycle updates. Use `send_raw_payload` only
for protocol testing or new firmware fields.

## Lifecycle Mapping

Recommended state events:

| Event | Mood | Animation | Usage page |
| --- | --- | --- | --- |
| `idle` | neutral, tired | idle group or sleep expression | `Idle` |
| `thinking` | focused | `work think` | current reasoning task |
| `editing` | focused | `work coding` | file or feature being changed |
| `building` | focused | `work coding` | build command or target |
| `testing` | focused | `idle look around` | test suite or result |
| `done` | happy | `expression wink` | concise completion note |
| `blocked` | stressed | `expression surprise` | blocker summary |
| `error` | stressed | `expression surprise` | failing command or exception |
| `heavy` | stressed | heavy group | high usage warning |
| `extreme` | stressed | extreme group | quota or burn-rate alarm |

The MCP tool currently sends exact animations for high-signal states and falls
back to animation groups for broad activity levels.

## Usage Sync

Usage should be pushed when one of these conditions is true:

- Session or weekly percentage changes by at least 1 point.
- Lifecycle state changes.
- A build, test, or agent turn completes.
- A quota state changes between allowed, warning, and blocked.
- At least 30 to 60 seconds passed since the last push during long-running
  work.

Avoid sending every token increment. The BLE payload is small and the UI is an
ambient display, so milestone updates are more useful than noisy streaming.

## Integration Pattern

For a coding agent integration:

```text
turn_start        -> set_pet_state(activity="thinking", ...)
file_edit         -> set_pet_state(activity="editing", ...)
build_start       -> set_pet_state(activity="building", ...)
test_start        -> set_pet_state(activity="testing", ...)
quota_update      -> set_pet_state(..., session_pct=..., weekly_pct=...)
error_or_blocker  -> set_pet_state(activity="blocked" or "error", ...)
turn_done         -> set_pet_state(activity="done", ...)
idle_timeout      -> set_pet_state(activity="idle", ...)
```

The client should keep the message short and specific. The device UI truncates
long text, so put the most useful information at the front.
