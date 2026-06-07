# Automation

MCP tools only run when a client calls them. For full automation, use two
paths:

- Run a small background process for periodic real usage sync.
- Call the state CLI from agent hooks, task wrappers, or build/test scripts
  when the coding lifecycle changes.

> **Claude Code 用户推荐**：直接安装 [hooks](hooks/) 即可自动同步，无需手动配置。
> `\.venv\Scripts\python.exe hooks\install_hooks.py`

## Periodic Usage Sync

Run once:

```powershell
.\.venv\Scripts\python.exe .\auto_sync.py usage --platform codex --once
```

Run continuously in the current terminal:

```powershell
.\.venv\Scripts\python.exe .\auto_sync.py usage --platform codex --interval 60
```

Start a hidden background process on Windows:

```powershell
Start-Process -FilePath ".\.venv\Scripts\python.exe" `
  -ArgumentList ".\auto_sync.py usage --platform codex --interval 60" `
  -WorkingDirectory (Get-Location).Path `
  -WindowStyle Hidden
```

This periodically calls `push_usage_to_watch(platform="codex")`, which fetches
real usage and writes it to the selected Clawdmeter device.

## Coding State Events

Usage sync can run on a timer. Coding expressions need an event source. The
event source can be an agent integration, an editor command, a shell wrapper, or
a CI/build script. Each event calls `auto_sync.py state ...` or the MCP tool
`set_pet_state`.

Push a coding expression:

```powershell
.\.venv\Scripts\python.exe .\auto_sync.py state thinking --agent codex --message "Thinking"
.\.venv\Scripts\python.exe .\auto_sync.py state editing --agent codex --message "Writing code"
```

Wrap a build or test command so the pet changes automatically before and after
the command:

```powershell
.\.venv\Scripts\python.exe .\auto_sync.py run `
  --activity building `
  --message "Building firmware" `
  --success-message "Build passed" `
  --failure-message "Build failed" `
  --shell -- powershell -NoProfile -ExecutionPolicy Bypass -Command ".\project\build_and_uart_download.ps1 -SkipDownload"
```

Wrap tests:

```powershell
.\.venv\Scripts\python.exe .\auto_sync.py run `
  --activity testing `
  --message "Running tests" `
  --success-message "Tests passed" `
  --failure-message "Tests failed" `
  -- python -m pytest
```

Recommended mapping:

| Event | Command |
| --- | --- |
| Agent starts thinking | `auto_sync.py state thinking --agent codex --message "Thinking"` |
| Files are being edited | `auto_sync.py state editing --agent codex --message "Writing code"` |
| Build starts | `auto_sync.py state building --agent codex --message "Building"` |
| Tests start | `auto_sync.py state testing --agent codex --message "Testing"` |
| Work completes | `auto_sync.py state done --agent codex --message "Done"` |
| Work is blocked | `auto_sync.py state blocked --agent codex --level warn --message "Blocked"` |
| Command fails | `auto_sync.py state error --agent codex --level error --message "Failed"` |

## Expression Mapping

The CLI calls `set_pet_state`, which maps states to firmware animation names:

| State | Animation |
| --- | --- |
| `thinking` | `work think` |
| `editing` | `work coding` |
| `building` | `work coding` |
| `testing` | `idle look around` |
| `done` | `expression wink` |
| `blocked` | `expression surprise` |
| `error` | `expression surprise` |

## Practical Limits

The background usage sync can be fully automatic. Coding state sync is only as
automatic as the client integration that emits events. Codex, Claude Code, or an
editor wrapper needs to call `auto_sync.py state ...` or the MCP tool
`set_pet_state` at each lifecycle transition.
