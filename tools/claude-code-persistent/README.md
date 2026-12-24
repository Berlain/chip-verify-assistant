# Claude Code 持久会话运行环境

单个持久主会话贯穿一个芯片设计-验证任务：主会话模型自己决策、
分派子代理（designer / tb-writer / sva-writer / repairer）、自己
调用 MCP（verif-assistant），失败后同会话补充增量证据追问。
判定权归确定性门禁（gen_gate + 变异 kill），模型自报不算数。

这是 A0–C 确定性约束的 harness 侧：仓库侧策略在 `src/gen/`
（actor_binding / actor_auth / persistent_*），本目录是把它们
接到 Claude Code 的接线（MCP 桥接、子代理定义、hook、入口）。

## 前置条件

- Python 3.12（与 CI 一致；3.10+ 大概率可跑，未验证）
- Claude Code 已安装（`claude` 在 PATH，或设 `CLAUDE_BIN`）
- tmux（入口用 tmux pty 驱动 TUI）
- EDA 工具在 PATH：iverilog、yosys、verilator（gen_gate / sim
  阶段要用；不在 PATH 时设 `PERSISTENT_EDA_BIN=<bin目录>`）
- 模型端点二选一：
  - Claude Code 正常登录（什么都不设）；或
  - Anthropic 兼容端点，例如本地 qwen / DashScope：

    ```sh
    export ANTHROPIC_BASE_URL=https://dashscope.aliyuncs.com/apps/anthropic
    export ANTHROPIC_API_KEY=<你的key>   # 只放 shell 环境，勿写进仓库
    export PERSISTENT_MODEL=qwen4-35b-a3b
    ```

  本地 vLLM 同理，把 BASE_URL 指向你的 Anthropic 兼容网关、
  MODEL 设本地模型名。上下文上限在 `~/.claude/settings.json`
  里按本地部署设（如 512K），harness 不替你设。

## 快速开始（先探针，后正式）

在仓库根目录：

```sh
# 1) 接线探针：只验 MCP 通路（sim_doctor + gen_spec_check），不写产物
python3 tools/claude-code-persistent/run_persistent.py --probe

# 2) 正式跑哨兵题 crc_packet_parser_v1（单题单样本，形态验证）
python3 tools/claude-code-persistent/run_persistent.py
```

探针结果写 `probe-result*.json`，正式结果写
`results-persistent-loop.json`（都在本目录，已 gitignore）；
运行工作区在 `work/`（正式）或 `probe/`（探针），含生成的
`mcp-config.json`、`persistent-settings.json`（开 hook 时）、
hook 日志和最终 TUI 面板文本。进度打在终端并追加 `progress.log`。

注意：正式跑是长任务（存档实测约 1 小时量级，轮墙钟硬杀
1800s、最多 3 轮追问、non_cache 上限 1M）。先探针确认
MCP 与模型都通，再开正式跑。

## 约束开关（默认全关 = B0 基线）

| 开关 | 作用 | 接线 |
|---|---|---|
| `--a1` | 主会话禁轮询（Glob/ListAgents 调用时拒绝，子代理放行） | PreToolUse hook `polling_hook.py` |
| `--a2a` | gen_gate 返回有界摘要 + next_actions | `mcp_bridge.py` 拦截回复 |
| `--a2b` | 主会话读范围限制（产物/规格全文读拒绝，有界取段放行） | PreToolUse hook `read_scope_hook.py` |
| `--b` | 轮末 checkpoint + 台账投影进追问 | `src/gen/persistent_checkpoint.py` |

例：`python3 tools/claude-code-persistent/run_persistent.py --a1 --a2a --a2b --b`
探针同样可组合，如 `--probe --a1` 只验 hook 拦截与子代理放行。

开关是消融臂定义：一次只开一项才能归因；全开是形态演示，
不是对照结论。正式对照（C2）与消融的预注册在项目文档里，
跑之前先冻结口径，不要拿演示跑当正式分数。

## 文件说明

- `run_persistent.py` — 入口：建工作区、生成 MCP/hook 配置、
  tmux 驱动 TUI、门禁+kill 判定、计量审计（主/子代理峰值
  上下文、轮询计数、MCP 调用、压缩事件）。
- `launch_persistent.py` — Claude Code 启动参数（工具面、
  agents、MCP、settings）；模型与端点只读环境变量。
- `agents.json` — 四个子代理定义（工具面 Write/Read/Edit/Glob/Grep）。
- `mcp_bridge.py` — Claude Code 逐行 JSON 与 verif_mcp
  Content-Length 帧之间的桥；gen_gate 前同步产物目录，
  A2a 时把门禁回复换成摘要。
- `polling_hook.py` / `read_scope_hook.py` — PreToolUse hook
  shim，策略在仓库 `src/gen/persistent_wait.py` /
  `persistent_read_scope.py`（有单测）；hook 内部失败
  fail-open 并记日志，审计仍计数尝试。
- `helpers.py` — 提示词规则、门禁根搭建、变异 kill、
  证据提取、冻结题集加载（自包含，不依赖仓库外路径）。
- `mcp-config.example.json` / `persistent-settings.example.json`
  — 生成配置的形状示例（占位符需替换；正常运行由入口自动
  生成，不用手改）。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `CLAUDE_BIN` | PATH 中的 `claude` | Claude Code 可执行文件 |
| `PERSISTENT_MODEL` | 不设（Claude Code 默认） | `--model` 值，如 `qwen4-35b-a3b` |
| `ANTHROPIC_BASE_URL` / `ANTHROPIC_API_KEY` | 不设（正常登录） | Anthropic 兼容端点；key 只进环境 |
| `PERSISTENT_EDA_BIN` | 不设（用 PATH） | iverilog/yosys/verilator 所在 bin 目录 |
| `PERSISTENT_REPO` | 本目录上两级 | 仓库根（题集/规格/金 TB 来源） |
| `PERSISTENT_REPO_SRC` | `<repo>/src` | hook 策略模块来源 |

## 边界与未验证

- 只跑冻结题集哨兵题 crc_packet_parser_v1（公开语料）；
  换题/真实项目需改入口的 SPEC_ID 与题集来源，未做通用化。
- 会话内 Bash/WebSearch/WebFetch/ScheduleWakeup 禁用；
  仿真只经 MCP 门禁。模型思考/采样参数 harness 不设，
  与本地 vLLM 对齐需在端点侧配。
- actor 认证（C1）仓库侧已落地，但真实 harness/MCP 签名
  接线未做：密钥与 human 令牌绝不能进模型进程环境。
- 单题结果只作形态/接线验证，不作成功率宣称，不与正式
  分数合并。
