# Clawdmeter MCP Bridge

> 让 AI agent 通过 MCP 协议控制 [Clawdmeter](https://github.com/HermannBjorgvin/Clawdmeter) 像素动画宠物。

一个基于 [FastMCP](https://github.com/jlowin/fastmcp) + [bleak](https://github.com/hbldh/bleak) 的 MCP Server，通过 BLE GATT 将指令从 PC 发送到 Clawdmeter 设备。支持 Claude Code、Codex、opencode 等任意 MCP 客户端。

[Clawdmeter](https://github.com/HermannBjorgvin/Clawdmeter) 是一个像素风格的桌面宠物/动画角色项目。本 MCP Bridge 为其提供了 AI agent 控制接口——agent 可以发送消息、推送用量数据、切换动画表情，实现 AI 与物理设备的互动。

```
┌──────────────┐   stdio/MCP   ┌─────────────────┐   BLE GATT   ┌──────────────────┐
│  AI Agent    │ ────────────→ │  MCP Server     │ ───────────→ │  Clawdmeter 设备  │
│  (Claude等)  │               │  (本项目)        │              │  像素动画宠物      │
└──────────────┘               └─────────────────┘              └──────────────────┘
```

## 硬件支持

本项目通过 BLE 通信，理论上支持任何实现了 Clawdmeter GATT Service 的设备。目前已适配：

| 平台          | 状态      | 说明                                        |
| ------------- | --------- | ------------------------------------------- |
| ESP32-S3      | ✅ 已验证 | 基于 NimBLE 的手表固件                      |
| 其他 BLE 设备 | 🔧 可扩展 | 只要实现了相同的 GATT Service UUID 即可接入 |

GATT Service 规范见 [BLE 协议](#ble-协议) 章节。

## 功能

### 消息与用量

| 工具              | 说明                                     |
| ----------------- | ---------------------------------------- |
| `send_message`  | 在 Usage 页面显示 agent 消息             |
| `clear_message` | 清除消息                                 |
| `update_usage`  | 推送 session/weekly 用量百分比和重置时间 |

### 动画控制

| 工具                      | 说明                                                              |
| ------------------------- | ----------------------------------------------------------------- |
| `list_animation_groups` | 查看所有可用动画分组和名称                                        |
| `play_animation`        | **点名播放**指定动画（如 `dance djmix`、`work coding`） |
| `set_animation`         | 按分组切换（idle / active / heavy / extreme）或恢复自动           |

### 用量追踪

| 工具                    | 说明                                                       |
| ----------------------- | ---------------------------------------------------------- |
| `track_usage`         | 记录一次 API 调用的 token 用量（支持 MiMo 全系列模型定价） |
| `get_usage_stats`     | 查看 session / 今日 / 累计统计数据                         |
| `get_usage_summary`   | 查看格式化摘要                                             |
| `get_platform_usage`  | 查询真实平台额度（如 Codex/OpenAI 兼容平台）               |
| `push_usage_to_watch` | 把用量统计推送到设备显示，可选本地统计或真实平台额度       |
| `reset_usage_session` | 重置 session 计数器                                        |

### 设备管理

| 工具                        | 说明                        |
| --------------------------- | --------------------------- |
| `scan_clawdmeter_devices` | 扫描附近 BLE 设备           |
| `set_clawdmeter_target`   | 缓存目标设备地址            |
| `disconnect_ble`          | 断开持久 BLE 连接           |
| `send_raw_payload`        | 发送自定义 JSON payload     |

### Claude Code Hook 自动同步

通过 Claude Code [Hooks](https://docs.anthropic.com/en/docs/claude-code/hooks) 机制，agent 生命周期事件会自动同步到设备——无需手动调用 MCP 工具。

安装后，以下事件会自动推送到设备：

| Claude Code 事件    | 宠物状态    | Splash 动画           |
| ------------------- | ----------- | --------------------- |
| `UserPromptSubmit` | thinking    | `work think`        |
| `PreToolUse (Edit)`| editing     | `work coding`       |
| `PreToolUse (Bash)`| building    | `work coding`       |
| `PreToolUse (Agent)`| heavy      | heavy 动画组          |
| `Stop`              | done        | `expression wink`   |
| `PostToolUseFailure`| error      | `expression surprise`|
| `Elicitation`       | blocked     | blocked 动画组        |

特性：
- **持久 BLE 连接**：首次建连后持续复用，后续事件毫秒级送达，断开自动重连
- **事件防抖**：`PreToolUse` / `PostToolUse` 同一 activity 2 秒内只发一次，避免高频写入
- **自动推送用量**：每次事件附带 session 用量百分比，Usage 页面实时显示真实消耗
- **长消息滚动**：Usage 页面底部消息超出宽度时自动连续滚动，不截断

安装 / 卸载：

```powershell
# 安装（写入 ~/.claude/settings.json）
.venv\Scripts\python.exe hooks\install_hooks.py

# 卸载
.venv\Scripts\python.exe hooks\install_hooks.py --uninstall
```

详见 [hooks/README.md](hooks/README.md)。

## 可用动画列表

| 分类       | 动画名                                                                                    |
| ---------- | ----------------------------------------------------------------------------------------- |
| Idle       | `idle breathe`, `idle blink`, `idle look around`                                    |
| Expression | `expression wink`, `expression surprise`, `expression sleep`                        |
| Dance      | `dance bounce`, `dance sway`, `dance bounce dj`, `dance sway dj`, `dance djmix` |
| Work       | `work coding`, `work think`                                                           |

动画会根据 token 消耗速率自动切换：消耗慢时显示 idle/expression，消耗快时切换到 dance/work。也可以通过 `play_animation` 手动指定。

## 安装

```powershell
cd host/clawdmeter_mcp
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

## 配置 MCP 客户端

### Claude Code / Codex / opencode

```json
{
  "mcpServers": {
    "clawdmeter": {
      "command": "python",
      "args": [
        "host/clawdmeter_mcp/server.py"
      ],
      "env": {
        "CLAWDMETER_DEVICE_NAME": "ESP32S3-Watch"
      }
    }
  }
}
```

### 环境变量

| 变量                        | 默认值            | 说明               |
| --------------------------- | ----------------- | ------------------ |
| `CLAWDMETER_DEVICE_NAME`  | `ESP32S3-Watch` | 目标设备广播名     |
| `CLAWDMETER_SCAN_TIMEOUT` | `8`             | BLE 扫描超时（秒） |
| `CLAWDMETER_CODEX_USAGE_BASE_URL` | `https://api.asxs.top` | Codex/OpenAI 平台用量查询根地址 |
| `CLAWDMETER_CODEX_API_KEY` | 空 | Codex/OpenAI 平台 API key；未设置时会尝试读取 `~/.codex/config.toml` |

## 使用示例

```
# 让 agent 显示消息
→ send_message("任务完成", agent="claude-code", level="info")

# 推送用量数据
→ update_usage(session_pct=42, session_reset_mins=180, weekly_pct=67)

# 播放指定动画
→ play_animation("dance djmix")

# 记录 API 用量并推送到设备
→ track_usage(model="mimo-v2.5-pro", input_tokens=15000, output_tokens=3000)
→ push_usage_to_watch()

# 查询 Codex/OpenAI 兼容平台的真实日额度并推送到设备
→ get_platform_usage(platform="codex")
→ push_usage_to_watch(platform="codex")

# 恢复自动动画切换
→ play_animation("auto")

# 断开持久 BLE 连接（通常不需要手动调用）
→ disconnect_ble()
```

## BLE 协议

- **Service UUID**: `4c41555a-4465-7669-6365-000000000001`
- **RX Characteristic** (`...0002`): Write / WriteNoResp — 接收 JSON 指令
- **TX Characteristic** (`...0003`): Read / Notify — 返回 ack/err 响应
- **REQ Characteristic** (`...0004`): Notify — 请求客户端刷新数据

JSON payload 最大 512 字节，压缩格式（无空格）。任何实现了上述 GATT Service 的设备均可接入。

### 持久连接

MCP Server 维护一条持久 BLE 连接，首次建连后持续复用——后续写入无需重新扫描、连接、发现服务。连接断开时自动重连，写入失败时自动重试一次。

## 设备 UI

### Usage 页面

- Session / Weekly 进度条显示用量百分比
- 底部消息栏：短文本居中显示，长文本自动连续滚动（不截断）
- 颜色含义：<font color="green">绿色</font>=正常，<font color="orange">橙色</font>=警告，<font color="red">红色</font>=错误

### Splash 页面

像素宠物动画会根据 agent 状态自动切换（idle → work think → work coding → expression wink 等）。

### Bluetooth 页面

显示 BLE 连接状态、设备名称和 MAC 地址。提供 Reset Bluetooth 按钮清除配对信息。

## 依赖

- Python 3.10+
- [fastmcp](https://github.com/jlowin/fastmcp) >= 2.0
- [bleak](https://github.com/hbldh/bleak) >= 0.22
- 设备端需实现 Clawdmeter GATT Service（参考 [Clawdmeter](https://github.com/HermannBjorgvin/Clawdmeter)）

## 相关项目

- [Clawdmeter](https://github.com/HermannBjorgvin/Clawdmeter) — 像素动画宠物原始项目
- [FastMCP](https://github.com/jlowin/fastmcp) — MCP Server 框架
- [bleak](https://github.com/hbldh/bleak) — 跨平台 BLE 库

![1780333394864](image/README/1780333394864.png)

![1780333406455](image/README/1780333406455.png)

## License

MIT
