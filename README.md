# Clawdmeter MCP Bridge

FastMCP-based host bridge for Codex, Claude Code, opencode, and any other MCP client.

The MCP server exposes tools that agents can call. Each tool forwards a compact JSON payload to the watch over the Clawdmeter BLE GATT service:

- Service: `4c41555a-4465-7669-6365-000000000001`
- RX characteristic: `4c41555a-4465-7669-6365-000000000002`

## Install

```powershell
cd D:\WorkSpace\esp32\esp32s3_axp2101\host\clawdmeter_mcp
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

## Run Manually

```powershell
.\.venv\Scripts\python .\server.py
```

For MCP clients, use stdio with:

```text
command = D:\WorkSpace\esp32\esp32s3_axp2101\host\clawdmeter_mcp\.venv\Scripts\python.exe
args    = D:\WorkSpace\esp32\esp32s3_axp2101\host\clawdmeter_mcp\server.py
```

`mcp.json.example` shows the same shape as JSON. Most clients let you paste that under their MCP server configuration.

## Tools

- `scan_clawdmeter_devices`: list nearby devices matching the Clawdmeter service or known names.
- `set_clawdmeter_target`: cache a device address so later calls do not need a full scan.
- `send_message`: show a short agent message on the Usage page.
- `clear_message`: clear the agent message line.
- `update_usage`: push session and weekly usage numbers.
- `send_raw_payload`: send a custom JSON payload for experimentation.

## Environment

- `CLAWDMETER_DEVICE_NAME`: preferred advertised name. Defaults to `ESP32S3-Watch`.
- `CLAWDMETER_SCAN_TIMEOUT`: BLE scan timeout in seconds. Defaults to `8`.
