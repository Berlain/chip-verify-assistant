# OpenCode ACP 持久会话运行环境

用 OpenCode CLI 的 ACP（Agent Client Protocol）接口，把命名持久会话接到本仓库。
传输是 stdio 上的换行分隔 JSON-RPC 2.0（`protocolVersion: 1`），命令为
`opencode acp`。本目录是运行时适配器：会话命名、回合/计量 JSONL、权限策略、
预算告警，以及可选的 `verif-assistant` MCP 挂接。

判定与打包预算仍归仓库 MCP / 门禁；本适配器不调用模型，也不改锁定的
32K 默认 / 64K 上限。

## 前置条件

- Python 3.12（与 CI 一致；仅标准库）
- 真实跑会话时需要 OpenCode CLI 在 PATH（或设 `OPENCODE_BIN`）。
  适配器按 OpenCode v2 ACP 形状编写（文档与任务口径对照 v2.6.7：
  `loadSession: true`，`mcpCapabilities.http: true` / `sse: false`，
  `sessionCapabilities` 含 `resume` / `fork` / `close`）。
- 模型与登录只走 OpenCode 自己的配置，密钥不要写进本仓库。

仓库 CI **不安装、不启动** OpenCode，也不跑真实 MCP/GPU 接线。

## 快速开始

在仓库根目录：

```sh
# 新建或续上命名会话，并发送一轮提示
python3 tools/opencode-acp-persistent/run_acp.py prompt \
  --name demo --text "只根据 pack_context 材料查规格"

# 列出本地命名会话
python3 tools/opencode-acp-persistent/run_acp.py list
```

默认续接方式是 `--reattach resume`（`session/resume`，不回放历史）。
需要回放时用 `--reattach load`（`session/load`）。两种场景都支持。

分叉与关闭：

```sh
python3 tools/opencode-acp-persistent/run_acp.py fork --name demo --as-name demo-fork
python3 tools/opencode-acp-persistent/run_acp.py close --name demo
```

状态与日志在 `tools/opencode-acp-persistent/state/`（已 gitignore）：
`sessions.json`、`turns.jsonl`、`telemetry.jsonl`、`events.jsonl`。
计量行包含 `inputTokens`、`outputTokens`、`totalTokens`、
`cachedReadTokens`、`cachedWriteTokens`、`thoughtTokens`。

## 两种 MCP 挂接

`verif-assistant` 本身是 stdio MCP（Content-Length 帧）。OpenCode ACP
同时接受 stdio 与 HTTP MCP。

| `--mcp` | 行为 |
|---|---|
| `off`（默认） | 不挂 MCP |
| `stdio` | `session/new` 等请求里传入 `scripts/verif-mcp` |
| `http` | 本机 `127.0.0.1` 拉起 `mcp_http.py`，把同一 stdio 服务转到 HTTP JSON-RPC，再以 `type: http` 挂上 |

```sh
python3 tools/opencode-acp-persistent/run_acp.py prompt \
  --name demo --mcp stdio --text "调用 pack_context 查规格"

python3 tools/opencode-acp-persistent/run_acp.py prompt \
  --name demo --mcp http --text "调用 pack_context 查规格"
```

HTTP 包装只绑定回环地址。已有 HTTP 服务时用 `--mcp-url`。

## 权限策略

ACP 客户端必须回答 `session/request_permission` 以及其它客户端方法。

| `--policy` | 行为 |
|---|---|
| `observe`（默认） | 只记录、不拦截：权限请求记入 `events.jsonl` 后 `allow_once`。与仓库「约束默认关 / 只观测」一致 |
| `read_only` | 显式打开：允许 read/search/think，拒绝 edit/execute 等写与执行 |

本客户端不托管 terminal，也不代写文件。`read_only` 下这类客户端请求直接拒绝。

## 预算

- 默认输入预算锁定 **32K**（32768）。不传 `--input-budget` 就是这个值。
- 裸上限 **64K**。显式传入更大的值会钳到 64K，并标 `budget_clamped`，不会悄悄抬默认。
- 提示词估算或回合 `usage.inputTokens` 达到预算 80%、超过当前预算、超过默认 32K、或超过 64K 上限时，打警告并写入事件日志。默认只观测，不中断回合。

官方更大的模型窗口不改变上述默认或上限。

## 选项

| 选项 | 默认 | 说明 |
|---|---|---|
| `--name` | （必填，list 除外） | 本地命名会话 |
| `--cwd` | 当前目录 | 传给 ACP 的绝对工作目录 |
| `--policy` | `observe` | `observe` 或 `read_only` |
| `--mcp` | `off` | `off` / `stdio` / `http` |
| `--mcp-url` | 不设 | 已有 HTTP MCP 地址 |
| `--reattach` | `resume` | `resume` 或 `load` |
| `--input-budget` | 不设（32K） | 显式预算；超过 64K 钳制 |
| `--timeout` | 1800 | 单次请求超时秒数 |
| `--agent-cmd` | `opencode acp` | 覆盖 ACP 进程（测试用 mock） |
| `--state-dir` | 本目录 `state/` | 会话登记与 JSONL |

环境变量：`OPENCODE_BIN`（默认 PATH 中的 `opencode`）、`OPENCODE_ACP_ARGS`。

## 文件

- `run_acp.py` — 入口：命名会话、prompt / load / resume / fork / close
- `acp_client.py` — stdio JSON-RPC ACP 客户端
- `policy.py` — 权限与客户端请求策略
- `budget.py` — 32K 默认 / 64K 上限，只告警不抬默认
- `session_store.py` — 命名会话登记与 JSONL
- `mcp_attach.py` — stdio / HTTP MCP 描述
- `mcp_http.py` — 回环 HTTP 包装，转发到 `scripts/verif-mcp`

## 验证状态

- 已做：`tests/test_opencode_acp_adapter.py` 用自包含 mock ACP stdio
  服务做单元测试（无网络、无 OpenCode、无模型）。覆盖 initialize、
  `session/new`、`session/prompt`、**load 与 resume 两种续接**、fork、
  close、observe / read_only 权限、用量字段、预算告警、命名会话跨进程
  续接，以及回环 HTTP MCP 包装的 `initialize` / `get_budget`。
- 未做：CI 与本适配器都还没有对真实 `opencode acp` 做过现场接线；
  真实 `verif-assistant` MCP 挂到 OpenCode、以及 GPU / 本地
  `qwen4-35b-A3B` 上的持久会话，都还没跑。单元测试通过不能当成
  现场验收，也不能当成已经测过的模型能力。
