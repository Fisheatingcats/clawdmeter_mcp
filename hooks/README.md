# Clawdmeter Claude Code Hooks

Automatically sync Claude Code lifecycle events to your ESP32 Clawdmeter device via BLE.

## Installation

```bash
cd D:\WorkSpace\esp32\esp32s3_axp2101\host\clawdmeter_mcp
.venv\Scripts\python.exe hooks\install_hooks.py
```

## Uninstallation

```bash
.venv\Scripts\python.exe hooks\install_hooks.py --uninstall
```

## Features

- **Persistent BLE connection**: First event establishes the connection; subsequent events reuse it for millisecond-level delivery. Reconnects automatically on disconnect.
- **Event debounce**: `PreToolUse` / `PostToolUse` events with the same activity are deduplicated within a 2-second window, preventing rapid-fire BLE writes during parallel tool calls.
- **Auto usage push**: Each event includes the current session usage percentage (based on `usage_tracker` cost data), so the Usage page shows real-time consumption instead of 0%.
- **Scrolling messages**: The Usage page bottom message bar auto-scrolls long text instead of truncating with "...".

## Event Mapping

| Claude Code Event   | Clawdmeter Activity | Animation        |
|---------------------|---------------------|------------------|
| SessionStart        | idle                | idle             |
| SessionEnd          | idle                | idle             |
| UserPromptSubmit    | thinking            | work think       |
| PreToolUse (Edit)   | editing             | work coding      |
| PreToolUse (Bash)   | building            | work coding      |
| PreToolUse (Agent)  | heavy               | heavy group      |
| PostToolUse         | building            | work coding      |
| PostToolUseFailure  | error               | expression surprise |
| Stop                | done                | expression wink  |
| StopFailure         | error               | expression surprise |
| SubagentStart       | heavy               | heavy group      |
| SubagentStop        | building            | work coding      |
| Notification        | idle                | idle             |
| Elicitation         | blocked             | blocked group    |
| PreCompact          | testing             | idle look around |
| PostCompact         | thinking            | work think       |
