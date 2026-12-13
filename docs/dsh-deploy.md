# DeepSeek Harness 部署说明

本文说明如何安装 DeepSeek Harness（DSH），把它接到本仓库的本地 MCP 服务，并做一次真实的 `pack_context` 调用。离线环境的网络隔离、无外网证明和分层验收仍以 [offline-deploy.md](offline-deploy.md) 为准。MCP 工具列表和 Claude Code 接法见 [mcp.md](mcp.md)。

官方仓库：[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（默认分支是 `master`）。

**锁定口径：** 公司离线环境里，DSH 的模型必须指向本地部署的 qwen4-35b-A3B（MoE，名称所示约 3B 激活参数；官方上下文 1M，不改变锁定的 32K 默认和 64K 上限），禁止指向 `api.deepseek.com` 或其他云端网关。此前 qwen3.8-27b 的结果，包括已冻结的 DSH 云端替身，只作历史对照，不得结转。可联网开发机上的接线试验不能代替离线实装冒烟。MCP 服务本身不访问网络，也不调用模型。

## 1. 前置条件

- Node.js ≥ 22.19（曾在 Node v24 上验证过安装和实呼）。
- 本仓库已就位，并且 I2C 索引可用于 `pack_context` 冒烟（默认 `data/index/i2c_chunks.jsonl`）。
- 离线验收还需要本机可访问的 OpenAI 兼容接口，模型名为 `qwen4-35b-A3B`。示例环境变量见 `configs/mcp/qwen.env.example`（地址用 `http://127.0.0.1:8000/v1` 这类本机占位，不要写入密钥或内网主机名）。这些变量配在 **harness 侧**，不是 MCP 服务的必填项。

离线网不要在现场机器直接访问公网 npm。应事先把 Node 和 `@deepseek-ai/dsh`（以及与 `dsh --version` 对齐的 `@deepseek-ai/dsh-mcp-client`）制品拷入。

## 2. 安装

任选一种官方方式。

**Web UI（官方 README 的启动方式）：**

```bash
npx @deepseek-ai/dsh web --no-open
```

默认界面在 `http://127.0.0.1:3080`。`--no-open` 只是不自动打开浏览器，不改变监听地址。

**全局 CLI：**

```bash
npm install -g @deepseek-ai/dsh
dsh --version
```

曾在 `0.2.2-rc.5` 上做过一次真实 MCP 调用。若安装前缀不在默认 `PATH` 里（例如用户目录下的 `~/.local/bin`），把该目录加进 `PATH` 后再执行 `dsh`。

MCP 插件包 `@deepseek-ai/dsh-mcp-client` 必须与 `dsh --version` 使用同一版本，不要混用。

安装过程中若出现部分可选脚本未执行的警告（例如与 `node-pty` 等相关），不一定会挡住无界面的 MCP 调用；若 Web UI 或交互式终端异常，再单独检查这些可选依赖。

## 3. 把模型指到本地 Qwen

启动后打开 **Settings → Models**，把模型配成本地 qwen4-35b-A3B 的 OpenAI 兼容接口。字段名以现场 DSH 为准，官方指南见 [Configure models](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/providers.md)。换到这个模型后，先按 [offline-deploy.md](offline-deploy.md) 第 6 节核对分词器、思考模式默认值、工具调用格式与 MCP 兼容、对话模板，以及离线硬件上的 prefill 延迟和显存。

不要填写 `api.deepseek.com` 或其他云端地址。密钥只放在环境变量或 DSH 自己的安全配置里，不要写进本仓库、聊天记录或配置样例。

然后把本仓库选为工作区。

## 4. 注册本仓库的 MCP 服务

### 4.1 协议差异（必须先看）

在 DSH **0.2.2-rc.5** 上，自带的 MCP 客户端（`@modelcontextprotocol/client` 2.2.0）在 stdio 上使用 **换行分隔的 JSON**（NDJSON）。本仓库的 `scripts/verif-mcp` 仍使用经典的 **Content-Length** 帧。

如果把 DSH 直接指向 `scripts/verif-mcp`，初始化会超时，工具不会出现。此时应注册本仓库的桥接脚本 `scripts/dsh-mcp-ndjson-bridge.py`：它把 DSH 的 NDJSON 转成 Content-Length，再交给 `verif-mcp`，并把响应转回 NDJSON。桥接不改变 MCP 服务本身的协议，也不访问网络。

若以后某一版 DSH 客户端改为 Content-Length，可以把 `command` / `args` 改回 `scripts/verif-mcp`，不再经过桥接。

Claude Code 和本仓库根目录的 `.mcp.json` 仍直接调用 `scripts/verif-mcp`，不要改成桥接。

### 4.2 用 Cordis 插件行注册（曾验证可行）

按 `dsh --version` 安装对齐版本的 `@deepseek-ai/dsh-mcp-client`，把 `configs/mcp/deepseek-harness.cordis.patch.yml` 里的 `/ABSOLUTE/PATH/TO/verif-assistant` 换成实际路径，写入 `~/.dsh/cordis.patch.yml` 或项目 `.dsh/cordis.patch.yml`，然后重启 DSH。

样例里的 `command` 是 `python3`，`args` 指向 `scripts/dsh-mcp-ndjson-bridge.py`，并设置 `cwd` 和 `VERIF_ROOT`。工具名通常为 `mcp__verif-assistant__pack_context`。

如果现场 schema 不同，只改包装字段，保持 `command` / `args` / `cwd` / `env` 仍指向上述桥接脚本。

### 4.3 导入 MCP JSON

部分 DSH 版本可以导入与 Claude Code 相同结构的 JSON，或读取 `.mcp.json` / `.dsh/mcp.json`。DSH 专用样例是 `configs/mcp/deepseek-harness.mcp.json`，其中的命令同样指向桥接脚本，不要误用根目录给 Claude Code 的 `.mcp.json`。

## 5. 实装冒烟

先确认不启动 harness 的基线仍然通过（不调用模型，也不能代替下面的 DSH 实呼）：

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m verif_mcp.smoke
```

冒烟实际调用了哪些工具，以当前 `src/verif_mcp/smoke.py` 和 [offline-deploy.md](offline-deploy.md) 第 3.3 节为准。它会检查 `tools/list` 里有 `pack_context_stepwise` 和 `memory_ingest_log`，但不会去调用 `pack_context_stepwise`、`memory_search_similar` 或 `get_budget`。

如何调用 `pack_context`、以及如何用系统提示词和问答模板组装送给模型的消息，见项目 skill [.agents/skills/verif-assistant/SKILL.md](../.agents/skills/verif-assistant/SKILL.md)（Claude Code 通过 `.claude/skills` 看到同一份文件）。跟进包仍须一步一步送，不要拼成更大的窗口。下面的实呼只检查工具是否接通，不作答。

然后在 **已指向本地 Qwen** 的 DSH 会话中，调用一次 `mcp__verif-assistant__pack_context`，查询恰好为：

```text
target clock stretching
```

其余参数保持默认。通过标准：工具返回成功，打包结果带 path:line 引用。在默认 20K 检索预算下，结果里会有接近预算上限的 `packed_retrieved_tokens`，以及若干带引用的检索条目和记忆条目。

离线环境的这一次运行还必须按 [offline-deploy.md](offline-deploy.md) 第 3.8 节证明没有外网请求。MCP 进程不应出现指向公网的 ESTABLISHED 连接；模型进程只应连接本地 Qwen。

### 5.1 无界面调用示例

有 `dsh` CLI 时，也可以不用 Web UI。先把样例 patch 里的路径改成实际路径，再在一个工作目录中执行：

```bash
dsh --profile headless \
  --patch /path/to/verif-assistant/configs/mcp/deepseek-harness.cordis.patch.yml \
  --json \
  - <<'EOF'
调用 mcp__verif-assistant__pack_context 一次，query 恰好为 target clock stretching，其余参数保持默认。
调用结束后只汇报是否成功，以及 packed_retrieved_tokens、packed_items，和若干 path:start-end 引用。不要粘贴 retrieved_text 或 memory_text 全文。
EOF
```

注意：

- `--session-id` 只用于恢复已有会话，新的一次冒烟不要加这个参数。
- `--json` 输出里，单条 `tool_result` 可能会在约 8192 字符处截断。截断前的 `packed_retrieved_tokens`、`packed_items` 和已出现的 citation 仍然可用，不要把截断当成调用失败。
- 权限模式按现场策略选择。接线试验里若默认模式不允许调用 MCP 工具，才需要放宽，不要把过宽的权限写进仓库默认配置。
- 若要减少 harness 自己的外发，可按现场 DSH 文档关闭遥测或会话日志；不要把密钥写进 patch 文件。

## DSH 工具结果截断与 `VERIF_PACK_DIR`

DeepSeek Harness 0.2.2-rc.5 会把超过 `spill-policy.maxInlineTokens`（默认 12500）的工具结果做成头尾保留，中间写入 `/tmp/dsh-spill-*`。`--json` 日志还会把 `tool_result` 截在约 8192 字符，那只影响日志。`read` 工具对单行约 2000 字符、单次约 50KiB / 2000 行封顶，因此把 `retrieved_text` 塞进一条巨型 JSON 字符串时，模型往往读不到首包中段。

在 DSH 的 MCP `env` 里设置 `VERIF_PACK_DIR` 为工作区内、模型可读的目录（不要指向 `/tmp/dsh-spill`）。此时 `pack_context` 仍按默认 32K 预算打包（不提高 20K 检索 / 6K 记忆），但把正文写成折行、分块的工作区文件，工具结果只返回统计、完整的 `path:start-end` 引用列表，以及这些路径。模型应在作答前用 `read` 读完列出的文件；这些文件就是这一次首包，不是新的检索。未设置该变量时，行为与原来相同（正文仍内联在 JSON 里）。

## 6. 和离线验收的关系

- 本节的安装、注册和一次 `pack_context` 实呼，是 B4 的接线内容。
- 离线 B4 必须在研发网完成：模型指向本地 qwen4-35b-A3B，并用 [offline-deploy.md](offline-deploy.md) 第 3.8 节证明本次运行没有外网请求。qwen3.8-27b 上的旧结果不得结转。
- 用云端 OpenAI 兼容接口做的联网接线，即使查询相同、引用看起来正常，也不能算离线验收通过。
