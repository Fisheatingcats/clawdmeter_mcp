# Clawdmeter MCP Bridge

> 让 AI agent 通过 MCP 协议控制 ESP32-S3 智能手表上的 Clawdmeter 像素动画宠物。

一个基于 [FastMCP](https://github.com/jlowin/fastmcp) + [bleak](https://github.com/hbldh/bleak) 的 MCP Server，通过 BLE GATT 将指令从 PC 发送到手表。支持 Claude Code、Codex、opencode 等任意 MCP 客户端。

```
┌──────────────┐   stdio/MCP   ┌─────────────────┐   BLE GATT   ┌──────────────────┐
│  AI Agent    │ ────────────→ │  MCP Server     │ ───────────→ │  ESP32-S3 Watch  │
│  (Claude等)  │               │  (本项目)        │              │  Clawdmeter 宠物  │
└──────────────┘               └─────────────────┘              └──────────────────┘
```

## 功能

### 消息与用量
| 工具 | 说明 |
|------|------|
| `send_message` | 在手表 Usage 页面显示 agent 消息 |
| `clear_message` | 清除消息 |
| `update_usage` | 推送 session/weekly 用量百分比和重置时间 |

### 动画控制
| 工具 | 说明 |
|------|------|
| `list_animation_groups` | 查看所有可用动画分组和名称 |
| `play_animation` | **点名播放**指定动画（如 `dance djmix`、`work coding`） |
| `set_animation` | 按分组切换（idle / active / heavy / extreme）或恢复自动 |

### 用量追踪
| 工具 | 说明 |
|------|------|
| `track_usage` | 记录一次 API 调用的 token 用量（支持 MiMo 全系列模型定价） |
| `get_usage_stats` | 查看 session / 今日 / 累计统计数据 |
| `get_usage_summary` | 查看格式化摘要 |
| `push_usage_to_watch` | 把用量统计推送到手表显示 |
| `reset_usage_session` | 重置 session 计数器 |

### 设备管理
| 工具 | 说明 |
|------|------|
| `scan_clawdmeter_devices` | 扫描附近 BLE 设备 |
| `set_clawdmeter_target` | 缓存目标设备地址 |
| `send_raw_payload` | 发送自定义 JSON payload |

## 可用动画列表

| 分类 | 动画名 |
|------|--------|
| Idle | `idle breathe`, `idle blink`, `idle look around` |
| Expression | `expression wink`, `expression surprise`, `expression sleep` |
| Dance | `dance bounce`, `dance sway`, `dance bounce dj`, `dance sway dj`, `dance djmix` |
| Work | `work coding`, `work think` |

动画会根据 token 消耗速率自动切换：消耗慢时显示 idle/expression，消耗快时切换到 dance/work。也可以通过 `play_animation` 手动指定。

## 安装

```powershell
cd D:\WorkSpace\esp32\esp32s3_axp2101\host\clawdmeter_mcp
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

## 配置 MCP 客户端

### Claude Code / Codex / opencode

```json
{
  "mcpServers": {
    "clawdmeter": {
      "command": "D:\\WorkSpace\\esp32\\esp32s3_axp2101\\host\\clawdmeter_mcp\\.venv\\Scripts\\python.exe",
      "args": [
        "D:\\WorkSpace\\esp32\\esp32s3_axp2101\\host\\clawdmeter_mcp\\server.py"
      ],
      "env": {
        "CLAWDMETER_DEVICE_NAME": "ESP32S3-Watch"
      }
    }
  }
}
```

### 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `CLAWDMETER_DEVICE_NAME` | `ESP32S3-Watch` | 目标设备广播名 |
| `CLAWDMETER_SCAN_TIMEOUT` | `8` | BLE 扫描超时（秒） |

## 使用示例

```
# 让 agent 显示消息
→ send_message("任务完成", agent="claude-code", level="info")

# 推送用量数据
→ update_usage(session_pct=42, session_reset_mins=180, weekly_pct=67)

# 播放指定动画
→ play_animation("dance djmix")

# 记录 API 用量并推送到手表
→ track_usage(model="mimo-v2.5-pro", input_tokens=15000, output_tokens=3000)
→ push_usage_to_watch()

# 恢复自动动画切换
→ play_animation("auto")
```

## BLE 协议

- **Service UUID**: `4c41555a-4465-7669-6365-000000000001`
- **RX Characteristic** (`...0002`): Write / WriteNoResp — 接收 JSON 指令
- **TX Characteristic** (`...0003`): Read / Notify — 返回 ack/err 响应
- **REQ Characteristic** (`...0004`): Notify — 请求客户端刷新数据

JSON payload 最大 512 字节，压缩格式（无空格）。

## 依赖

- Python 3.10+
- [fastmcp](https://github.com/jlowin/fastmcp) >= 2.0
- [bleak](https://github.com/hbldh/bleak) >= 0.22
- ESP32-S3 固件需包含 Clawdmeter GATT 服务

## License

MIT
