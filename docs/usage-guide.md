# chip-verify-assistant 使用指南（公司本地 · 真实项目）

> 基准：仓库 main `01765fd`（2026-12-16，预算分档阶段 1–6 + PR #12 修复 + ci.yml 六模块进门禁之后）。
> 面向场景：在公司研发网本地，用真实项目的规格 / RTL / testbench 跑，不跑 OpenTitan。
> OpenTitan 只是云端公开语料替身；云端验证 ≠ 现场验收，公司材料不喂任何云端 API。
> 文中标注「现场待确认」的三项（Python 版本、vLLM 参数、harness 自动记忆形态）需到现场核对后回填。

---

## 1. 定位与原理

### 1.1 这是什么

面向本地模型 `qwen4-35b-A3B`（MoE，约 3B 激活参数，vLLM 部署、上下文上限 512K、两张 Nvidia Pro 6000D）的芯片验证助手。它做三件事：**查规格、定位相关 RTL/testbench、调试失败并给出下一步建议**。终极目标是设计—验证—调试闭环先跑稳定，后端综合后置；当前形态是助手 + 多轮 debug 任务状态，不是全自动闭环代理：不编写完整 testbench、不自动跑回归、不自动修 bug、不把原始波形送进模型。

核心机制：分层检索 + 验证记忆，把规格书、RTL、testbench、失败日志压进有限的上下文预算包，每条材料带 `path:start-end` 引用，再由 harness（Claude Code / DeepSeek Harness）把包发给本地模型。打包服务本身不调用任何模型、不访问外网、不做云端 embedding。

### 1.2 为什么要预算分档（不直接用满 512K）

512K 是模型上限，不是每请求的合理用量，三个原因：

1. **并发 KV 账**：KV cache 是团队共享的。单请求 128K 约占 32K 的 4 倍 KV；团队并发时，人人拉满窗口等于把并发人数砍到零头。预算分档本质是并发配额的表达方式。
2. **质量非单调**：本地小模型上下文越长，检索噪声和注意力稀释越严重。阶段 0 实验（公开 OpenTitan 语料）里 32K/64K/128K 要点命中同为 100%（天花板效应，locate/debug 增益未验证而非不成立），但大档成本是 lookup 的 1.8–2.5 倍、引用反而更粗。带行号引用的小包可验证，大包不可。
3. **引用可验证**：每条打包材料带路径+行号，答案的每条事实能落回原文核对。这是防编造的第一道线（第二道是归档 claim_check，见 6.4）。

预算是**打包上限，不是填充目标**：桶是天花板，材料不够就空着如实报告，不拿无关材料填。首包不够时用分步跟进包（stepwise），一次送一个，**绝不拼接**成更大的窗口。

### 1.3 三档表

| 档位 | 输入预算 | 检索桶 | 验证记忆桶 | 指令桶 | 失败日志桶 | 输出预留 | 适用 |
|---|---|---|---|---|---|---|---|
| `lookup`（默认） | 32K | 20K | 6K | 6K | — | 8K | 查规格、单点问题 |
| `locate` | 64K | 44K | 10K | 10K | — | 8K | 跨文件定位 RTL/testbench |
| `debug` | 128K | 64K | 16K | 16K | 32K | 16K | 调试失败，带结构化日志 |

硬规则：

- **单请求输入硬顶 128K**，写死在代码里，任何配置不能突破。debug 最坏 128K 输入 + 16K 输出 = 144K，离 512K 很远，余量留给并发。
- **裸 `--budget` / `input_budget` 上限 64K**。突破 64K 必须显式声明 `--tier debug`（或 MCP `tier="debug"`），防止随手把预算拉满吃并发。`--tier` 与 `--budget` 同时给时，`--budget` 是该档总量的上限，桶按比例缩放（指令桶有 4K 地板）。
- 超出档位/上限的请求**钳制并标记**，不静默：summary 里 `budget_clamped`、`tier_capped`（见第 4 节）。
- **任务级限停默认开启**（A5）：轮次（debug 20/locate 10）、同签名连续 3 轮、总 token 2M、sim 连续 timeout 3 次到限即在轮次边界优雅停，pack/sim 拒绝新一轮并给出停止摘要；阈值在 `configs/budget.toml` 的 `[stop]` 段可调，现场校准期可关（`VERIF_STOP_ENABLED=off` 回到只计账）。判定是确定性代码，模型不判停、也没有续跑工具——续跑是人工带外动作（6.3）。
- 组装顺序固定为稳定前缀优先：**系统提示 → 验证记忆 → 检索材料 → 失败日志（仅 debug）→ 用户问题最后**，配合 vLLM prefix caching 复用前缀。内容与引用不变，只规定拼接顺序。

---

## 2. 环境准备

### 2.1 Python 与依赖

- **现场待确认：Python 版本**。先跑 `python3 --version`。
  - ≥3.11：`configs/budget.toml` 用标准库 `tomllib` 解析。
  - <3.11：自动走内置降级解析器，只支持扁平 `key = "value"` 写法，超出范围明确报错。现场配置文件保持扁平写法即可两边兼容。
  - CI 用 3.12；代码其余部分是标准库实现，MCP 服务**不需要安装 MCP SDK**。
- 唯一第三方依赖是 `beautifulsoup4`，且仅在导入 HTML/HTM 规格时需要（`src/ingest/htmlspec.py`）。只导 Markdown + SystemVerilog 可不装。离线环境提前把 wheel 拷入，不要现场联网 pip。
- 所有命令在仓库根目录执行，统一带 `PYTHONPATH=src`（MCP 包装脚本 `scripts/verif-mcp` 已处理）。

### 2.2 模型环境变量（harness 侧）

```bash
export QWEN_BASE_URL=http://127.0.0.1:8000/v1   # 现场 vLLM 的 OpenAI 兼容地址，换成实际内网地址
export QWEN_MODEL=qwen4-35b-A3B                  # 必须精确等于这个值
```

这两个变量配在 harness 侧，指向本地 vLLM；MCP 服务本身不需要。**不要**把 harness 指向 `api.deepseek.com`、DashScope 或任何云端网关——公司材料一出研发网就违规，且云端结果不能结转成本地验收。

### 2.3 离线自检：check-offline

```bash
cd /path/to/verif-assistant
./scripts/check-offline
```

它检查：预算配置合法性并报告 effective default/max tier、任务状态目录是本地路径、`QWEN_MODEL` 精确等于 `qwen4-35b-A3B`（未设或设错直接 FAIL，不再误报 PASS）、`QWEN_BASE_URL` 解析到回环/内网地址、代理变量不指向公网、环境里没有云端 API key（`DASHSCOPE_API_KEY` 等存在即 FAIL）、无指向公网的已建立 TCP 连接。可选参数：`--url` 覆盖地址检查、`--strict-no-default-route` 要求无默认路由、`--skip-connections` 跳过连接检查。

预期输出要点：每项一行 `OK`/`NOTE`/`FAIL`，最后一行 `RESULT PASS`，退出码 0。报告含内网信息，留在内网，不要贴到外网聊天。部署/验收时先跑它留证。

### 2.4 离线约束（贯穿全指南）

- 索引、打包、验证记忆、MCP 工具全部本机完成；无外网、无云端 embedding。
- 真实日志正文不带出研发网；原始波形（FSDB/VPD/VCD/WLF/FST 等）在记忆写入、日志桶、日志导入三条路径上都会被拒绝，永不进模型。
- 历史 qwen3.8-27b 联网评测结果只作对照，不得结转为本地 qwen4-35b-A3B 的通过。

---

## 3. 真实项目建索引

### 3.1 语料组织建议

把真实项目按 IP/模块组织成一个目录树，规格、RTL、testbench 放一起（引用路径以该根目录为基准，见 3.3）。导入器按后缀和路径分类，规则写死在 `src/ingest/cli.py` 的 `classify()`：

| 文件 | 分类 | 说明 |
|---|---|---|
| `.md` | spec | Markdown 规格/设计文档 |
| `.html` / `.htm` | spec | HTML 规格（需 beautifulsoup4；编码探测、目录页处理见仓库 `docs/html-ingest.md`） |
| `.sv` / `.v` / `.vh` / `.svh`，路径含 `dv`/`tb`/`tests` 目录段 | testbench | testbench、sequence、SVA |
| 其余 `.sv` / `.v` / `.vh` / `.svh` | rtl | RTL 正文 |
| 路径含 `data` 段的 `.hjson` / `.json` | spec | 文件名含 `testplan` 按 testplan 解析，其余按文本 |

不在表内的文件（如 `.py`、`.tcl`、`.f` 文件列表）会被跳过；以 `.` 开头的文件也跳过。真实项目若有大量 Python 参考模型或脚本需要进索引，目前不支持——先把关键结论写成 Markdown 进语料，或提需求扩展分类规则，不要改后缀硬塞（引用行号会失真）。

建议：

- **一个 IP 一个索引**（如 `data/index/<ip>_chunks.jsonl`），不要把全芯片语料塞一个索引：检索是词面匹配，语料越大噪声越多，debug 档检索桶每轮填满 64K 的成本直接由检索精度决定。
- 规格文档保留原始目录结构，寄存器表、时序图说明尽量有文本版；只有图片的规格模型读不到。
- testbench 目录命名带 `dv`/`tb`/`tests` 段，否则会被当 RTL，定位类问题的材料配比会偏。

### 3.2 导入命令

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli /path/to/project/<ip> \
  --out data/index/<ip>_chunks.jsonl \
  --query "<一个你知道答案的关键词>" --k 8
```

- 位置参数是语料根目录；`--out` 默认 `data/index/chunks.jsonl`，**真实项目务必显式指定**，别覆盖默认文件。
- `--query`/`--k` 是导入后的试检索（`--k` 默认 5）：当场验证索引能召回已知材料、引用路径和行号对不对。第一次建索引必带，抽查 2–3 个已知信号/寄存器。
- 输出：索引统计 JSON + `wrote <path>`，然后是试检索命中列表（分数、引用、token 数）。
- 索引文件是 JSONL，每行一个 chunk（文本、引用路径、起止行、分类、token 估算）。

### 3.3 引用路径口径

引用路径是**相对语料根目录**的路径，如 `rtl/<module>.sv:120-145`、`doc/<spec>.md:88-110`。所以语料根目录选在哪一层，决定引用长什么样、也决定 claim_check 能否在索引里找到引用（第 6.4 节）。选定后不要中途换根目录层级，否则旧验证记忆和归档结论里的引用全部对不上索引。记忆条目手写引用（`--path`）时也要用同一口径。

### 3.4 索引更新时机

导入是全量重建（覆盖 `--out` 文件），没有增量模式。真实项目语料量级下全量重建是秒到分钟级，策略简单：

- RTL/规格有实质变更（接口、寄存器、FSM 行为）后重建；纯注释改动可攒批。
- 每次 debug 任务开始前确认索引与当前代码版本一致——索引过期时引用行号真实但内容已变，是编造主张的温床。
- 索引文件不进版本管理（与 `data/tasks/`、`data/accounting/` 一样是本地产物）；团队共享靠各自重建或内网同步文件，同步时连同语料版本一起标注。

### 3.5 不接 harness 时的 CLI 打包（验证索引/预算用）

```bash
# lookup：查规格
PYTHONPATH=src python3 -m ingest.cli \
  --pack data/index/<ip>_chunks.jsonl \
  --query "<模块 信号 寄存器名>" --tier lookup

# locate：跨文件定位
PYTHONPATH=src python3 -m ingest.cli \
  --pack data/index/<ip>_chunks.jsonl \
  --query "<fsm 信号 fifo>" --tier locate

# debug：带失败日志（--log-file 可重复；--log-item-id 引用已有记忆条目）
PYTHONPATH=src python3 -m ingest.cli \
  --pack data/index/<ip>_chunks.jsonl \
  --query "<失败相关信号>" --tier debug \
  --log-file /path/to/sim_fail.log

# 首包不够：分步取证（跟进包同预算、一次一个、不拼接；--max-followups 默认 8）
PYTHONPATH=src python3 -m ingest.cli \
  --pack data/index/<ip>_chunks.jsonl \
  --query "<query>" --tier lookup --stepwise

# 写出带全文的打包 JSON 供检查
PYTHONPATH=src python3 -m ingest.cli \
  --pack data/index/<ip>_chunks.jsonl \
  --query "<query>" --pack-out /tmp/packed.json
```

要点：`--pack` 必须配 `--query` 或 `--chunks`（逗号分隔的 chunk id，精确指定材料）；打包模式 `--k` 是检索候选池大小（默认 128），不是返回条数；`data/memory/verif_memory.jsonl` 存在时自动填记忆桶，`--memory PATH` 指定、`--no-memory` 跳过、`--memory-k` 调记忆候选池；`--retrieved-budget`/`--memory-budget`/`--instruction-budget` 可单独覆盖桶（日常别用，破坏分档口径）。输出先是 summary JSON（档位、钳制/封顶标记、各桶预算与实际用量、丢弃计数），然后逐条列打包条目与引用——**先看 summary 再看材料**，习惯养成后 MCP 结果也一样读。

query 写法：短、用模块名+关键字+信号/寄存器名（如 `quad SPI command segment SPEED Dual`），不要把整段问题当 query。词面检索吃标识符，不吃自然语言长句。

---

## 4. 配置：档位与现场上限

### 4.1 配置文件与环境变量

只暴露**档位名**与 **A5 限停阈值**（`[stop]` 段），分桶比例不开放配置（桶比例是设计决策，不是现场旋钮）。`configs/budget.toml` 出厂字段全注释，零配置即参考阈值默认启用限停：

```toml
# default_tier = "lookup"   # lookup | locate | debug
# max_tier = "debug"        # 现场上限；更高申请降档并标 tier_capped，不拒绝
[stop]                      # A5 限停阈值，改阈值只改这里不改代码
# enabled = true            # false = 只计账（阶段 6），校准期开关
# debug_rounds = 20         # locate_rounds = 10，lookup 默认不限
# no_progress_rounds = 3    # 同签名连续轮次
# total_tokens = 2000000    # harness 总账口径（见 6.3）
# sim_consecutive_timeouts = 3
# sim_runs_per_round = 8    # 单轮上限；regress.toml [limits] 优先
# sim_seconds_total = 1800
# tool_calls_per_round = 64
```

取消注释即团队级设置；**现场差异走环境变量，不要改文件**（避免每台机器一份分叉配置）：

```bash
export VERIF_BUDGET_TIER=lookup        # 默认档
export VERIF_BUDGET_MAX_TIER=locate    # 现场上限，例如高峰期封顶 locate
# export VERIF_BUDGET_CONFIG=/path/to/budget.toml   # 显式指定配置文件路径（文件不存在直接报错）
```

配置文件发现顺序：`VERIF_BUDGET_CONFIG` 显式路径 > 当前目录 `./configs/budget.toml` > 仓库根 `configs/budget.toml`。

### 4.2 优先级

低 → 高：**代码默认 < `configs/budget.toml` < 环境变量 `VERIF_BUDGET_TIER`/`VERIF_BUDGET_MAX_TIER` < CLI `--tier` / MCP `tier` 参数**。

### 4.3 非法配置与封顶语义

- 非法档位名、未知字段、类型错误、TOML 解析失败：**直接报错并点名字段**，不静默回退。`check-offline` 也会校验同一套配置。
- 申请档位超过 `max_tier`：**降档执行、不中断任务**，summary 标 `tier_capped: true`，同时保留 `requested_tier`。看到这个标记要如实告知使用者，不要换个写法重试绕过——封顶通常是高峰期并发保护。
  - 例外细节：debug 被封顶降档时日志桶不存在，日志段会进丢弃清单并注明 `no log bucket at this tier`，打包本身成功。
- 裸 `--budget` 超过 64K：钳到 64K 并标 `budget_clamped: true`（含 `requested_input_budget`）。
- 高峰期控流手段就是临时 `VERIF_BUDGET_MAX_TIER=locate`；仓库不实现限流器（第 8 节）。

---

## 5. 接入 harness（MCP）

### 5.1 服务本体

本地 stdio MCP 服务，标准库实现，Content-Length 帧 JSON-RPC，日志只走 stderr，不调用模型、不访问外网。

```bash
cd /path/to/verif-assistant
./scripts/verif-mcp
# 或
PYTHONPATH=src python3 -m verif_mcp
```

环境变量（均可选）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `VERIF_ROOT` | 仓库根 | 服务根目录 |
| `VERIF_INDEX` | `data/index/i2c_chunks.jsonl` | **真实项目必须改**，指向 3.2 建的索引 |
| `VERIF_MEMORY` | `data/memory/verif_memory.jsonl` | 验证记忆文件 |
| `VERIF_TASKS_DIR` | `data/tasks` | 任务状态目录，不进版本管理 |
| `VERIF_PACK_DIR` | 未设 | 设为模型可读的工作区目录时，pack 正文写成分块文件、结果只回统计+引用+路径（见 5.3） |
| `VERIF_BUDGET_TIER` / `VERIF_BUDGET_MAX_TIER` | 未设 | 见第 4 节 |
| `VERIF_STOP_ENABLED` | 开 | `off` 关限停回到只计账（校准期）；阈值在 `[stop]` 段 |
| `VERIF_ACCOUNTING` / `VERIF_ACCOUNTING_PATH` | 开 / `data/accounting/pack_usage.jsonl` | 见第 8 节 |

不接 harness 的冒烟（不调用模型）：`PYTHONPATH=src python3 -m verif_mcp.smoke`。注意它用的是仓库自带样例索引/日志验证工具链，真实项目接线后还要用真实索引各调一次 `get_budget` 和 `pack_context` 确认。

### 5.2 Claude Code

仓库根已有项目级 `.mcp.json`，在仓库目录启动 Claude Code 即应出现 `verif-assistant` stdio 服务。手动添加：

```bash
claude mcp add --transport stdio --scope project verif-assistant -- ./scripts/verif-mcp
```

harness 工作目录不是仓库时，`args` 换成 `scripts/verif-mcp` 绝对路径，并在 env 里设 `VERIF_ROOT` 与 `VERIF_INDEX`（指向真实项目索引）。Claude Desktop 示例见仓库 `configs/mcp/claude_desktop_config.snippet.json`。服务不需要 Anthropic API key；要配的是 harness 的**模型**指向本地 qwen4-35b-A3B，而不是云端 Claude 端点。项目 skill 在 `.agents/skills/verif-assistant/SKILL.md`（Claude Code 经 `.claude/skills` 读同一份），里面是给模型的调用纪律与组装模板，不要删改其预算约束段。

### 5.3 DeepSeek Harness / dsh

**协议坑先说清**：dsh 0.2.2-rc.5 自带 MCP 客户端在 stdio 上用换行分隔 JSON（NDJSON），本服务是 Content-Length。直接注册 `scripts/verif-mcp` 会 initialize 超时、工具不出现。必须注册桥接脚本 `scripts/dsh-mcp-ndjson-bridge.py`（只转帧格，不改服务、不访问网络）。Claude Code 仍直连 `scripts/verif-mcp`，不要改桥。以后某版 dsh 若改 Content-Length，再指回直连。

注册方式（详见仓库 `docs/dsh-deploy.md`）：把 `configs/mcp/deepseek-harness.cordis.patch.yml` 里的 `/ABSOLUTE/PATH/TO/verif-assistant` 换成实际路径，写入 `~/.dsh/cordis.patch.yml` 或项目 `.dsh/cordis.patch.yml`，重启 dsh。样例核心：

```yaml
- insert:
    - id: mcp-verif-assistant
      name: "@deepseek-ai/dsh-mcp-client"   # 版本必须与 dsh --version 对齐，不要混用
      config:
        serverName: verif-assistant
        transport: stdio
        command: python3
        args:
          - /ABSOLUTE/PATH/TO/verif-assistant/scripts/dsh-mcp-ndjson-bridge.py
        cwd: /ABSOLUTE/PATH/TO/verif-assistant
        env:
          VERIF_ROOT: /ABSOLUTE/PATH/TO/verif-assistant
          VERIF_INDEX: /ABSOLUTE/PATH/TO/verif-assistant/data/index/<ip>_chunks.jsonl
          VERIF_PACK_DIR: /ABSOLUTE/PATH/TO/workspace/pack   # 模型可读目录，见下
        failOnStartupError: true
        startupTimeoutMs: 30000
        toolCallTimeoutMs: 180000
```

- 前置：Node ≥22.19；离线网不要现场访问公网 npm，Node 与 `@deepseek-ai/dsh`、`@deepseek-ai/dsh-mcp-client`（与 `dsh --version` 同版本）制品提前拷入。
- 模型在 dsh **Settings → Models** 配成本地 qwen4-35b-A3B 的 OpenAI 兼容接口；禁止 `api.deepseek.com`。密钥只放环境变量或 dsh 安全配置，不写进仓库/patch。
- 工具名通常是 `mcp__verif-assistant__pack_context` 形态。
- **`VERIF_PACK_DIR` 为什么要设**：dsh 会截断超长工具结果（`--json` 日志约 8192 字符；内联上限 `spill-policy.maxInlineTokens` 默认 12500），`retrieved_text` 塞在一条巨型 JSON 里模型往往读不到中段。设了 `VERIF_PACK_DIR` 后，pack 正文写成折行分块的工作区文件，结果只回统计、完整引用列表和文件路径；模型作答前必须用 read 读完列出的每个文件（单次不够用 offset/limit 续读）。这些文件是**同一份首包**，不是新检索，不要因此再调一次 pack、不要把多个分步包拼进同一窗口。不要指向 `/tmp/dsh-spill`。
- 无界面冒烟：`dsh --profile headless --patch <patch文件> --json -` 后给一句只调一次 `pack_context` 的指令（模板见仓库 SKILL「DeepSeek Harness 接线检查」段，把 query 换成真实项目已知关键词）。`--session-id` 只用于恢复会话，新冒烟不要加。

### 5.4 工具清单

| 工具 | 用途 | 关键参数 |
|---|---|---|
| `get_budget` | 看三档表、生效 default/max tier 及来源、硬顶 128K、计账状态 | 无参看全表；`tier` 看该档分桶 |
| `search_chunks` | 索引词面检索（不打包） | `query` 必填，`k` 默认 8 |
| `pack_context` | 检索+记忆（+debug 日志）按档打包 | `query` 必填；`tier`、`k`（候选池默认 128）、`include_memory`、`include_text`、`log_file`/`log_files`/`log_text`/`log_item_ids`/`log_kind`、`task_id` |
| `pack_context_stepwise` | 首包 + 由引用推导的跟进包 | 同上 + `max_followups` 默认 8；`task_id` 只计首包一轮 |
| `memory_search` / `memory_list` | 查验证记忆 | `query`/`k`；list 可按 `memory_type` 过滤 |
| `memory_write` | 写一条带引用记忆 | `memory_type` 必填；`text`+`path`+`start_line`+`end_line`，或 `from_file` |
| `memory_ingest_log` | VCS/Verdi 文本日志解析成带引用 `tool_result` | `from_file` 必填，`log_kind` 默认 auto |
| `memory_search_similar` | 按失败类/指纹召回相似历史失败 | `query` 和/或 `from_file`，`k` 默认 8 |
| `task_create` / `task_get` / `task_list` | 建/读/列任务状态 | create 必填 `goal`；list 可按 `status` 过滤 |
| `task_update` | 结构化增量回写一轮结果 | `task_id` 必填；见 6.3 |
| `task_check_stop` | 轮次边界限停判定（确定性代码判，harness 执行停） | `task_id` 必填；返回 continue/stop+原因+停止摘要 |
| `task_archive` | done 任务归档为带引用 conclusion（含 claim_check） | `task_id`+`path`+`start_line`+`end_line` 必填 |

`log_kind` 取值：`auto`（默认，自动识别）/`vcs_compile`/`vcs_sim`/`verdi_text`。

---

## 6. 日常三类任务（完整示例）

通用纪律（仓库 SKILL 已写给模型，人也要守）：query 短、带标识符；不传 `tier` 即 lookup/现场默认档，确需大档才显式申请，不要用裸 `input_budget` 拉满；组装顺序系统提示→验证记忆→检索→失败日志→问题最后；答案每条事实带材料内引用，材料没有的写 Gaps，不编造；`temperature=0` 建议值；输出预留别被推理 token 挤掉。

### 6.1 lookup 查规格

场景：确认某寄存器/时序行为。harness 里直接问即可，模型应调：

```json
// pack_context
{"query": "<模块> <寄存器名> <信号名>", "tier": "lookup"}
```

预期输出要点：`packed_retrieved_tokens` ≤20000、`packed_items` 条数、`retrieved_citations`/`memory_citations` 每条有 `path:start-end`、`dropped_retrieved` 计数。记忆桶空时如实为空，不补写。答案三小节（查规格/定位代码/下一步建议）+ Gaps；抽查 2–3 条引用回原文对内容，不只看行号存在。

CLI 等价见 3.5。首包缺关键切片时用 `pack_context_stepwise` 或换更具体 query 再 pack，不要拼包。

### 6.2 locate 跨文件定位

场景：某行为散在 FSM、数据通路、testbench 多处，lookup 材料不够。

```json
// pack_context
{"query": "<fsm名> <关键信号> <fifo/队列名>", "tier": "locate"}
```

预期：检索桶上限 44000，条数明显多于 lookup。locate 是显式申请的大档，用完回 lookup，不要把默认档改成 locate 图省事——并发账和噪声都算在团队头上。若 locate 仍缺材料，优先 stepwise 分步取证，而不是想办法突破 64K（突破只有 debug，且 debug 是为带日志调试设计的）。

### 6.3 debug 多轮闭环

场景：仿真失败，要多轮假设—验证。流程：建任务 → 每轮开始 `task_check_stop` 查判定 → pack 带日志+task_id → 模型给假设/下一步 → 人跑仿真 → task_update 回写 → 下一轮 → 解决后归档。

**第 0 步：日志先入记忆（可选但推荐）**，让失败可被后续任务召回：

```json
// memory_ingest_log
{"from_file": "/path/to/sim_fail.log", "log_kind": "auto"}
```

或 CLI：`PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log --from-file /path/to/sim_fail.log`。解析与 debug 日志桶同一路径：结构化头、fatal/error/warning 事件±2 行窗口优先，余下行 40 行分块，每段带 `path:start-end` 引用。波形文件直接拒绝。

**第 1 步：建任务**

```json
// task_create
{"goal": "<一句话目标，如：定位 <test名> 超时根因>", "tier": "debug",
 "next_step": "首轮带失败日志打包"}
```

返回 `task_id`，状态落 `data/tasks/<task_id>.json`（不进版本管理）。CLI 等价：`--task-create --task-goal "..." --tier debug`。

**第 2 步：每轮打包（带日志 + task_id）**

```json
// pack_context
{"query": "<失败相关信号/断言名>", "tier": "debug", "task_id": "<task_id>",
 "log_file": "/path/to/sim_fail.log", "log_kind": "auto"}
```

日志来源三选一可组合：`log_file`/`log_files`（路径）、`log_text`（文本）、`log_item_ids`（已有记忆条目 id）。预期输出要点：

- `reserved_log_tokens`=32000、`packed_log_tokens`/`unused_log_tokens`、`packed_log_items`、`log_citations`；超桶时 `log_truncated: true` + `dropped_log_items` 清单——**日志不完整要如实知道**，被截掉的段在清单里，必要时换更聚焦的日志切片重 pack。
- `task_summary_text`：有界任务摘要（≤指令桶 1/3，全部否决原因保留），放进指令桶；本轮自动计入任务轮次（stepwise 只计首包）。
- debug 无日志输入时桶为空如实报告（packed 0 / unused 32000），不拿检索材料填。
- 非 debug 档传日志直接报错；查规格/定位时日志走验证记忆（第 0 步）。

CLI 等价：`--pack <索引> --query "..." --tier debug --log-file <日志> --task-id <id>`（或 `--task-state data/tasks/<id>.json`）。

**第 3 步：每轮结束回写（task_update）**

```json
// task_update —— tried/rejected 传对象，不要传 JSON 编码字符串
{"task_id": "<task_id>", "result": "fail",
 "tried": {"approach": "<本轮假设/改动>", "result": "fail"},
 "rejected": {"approach": "<被否决方案>", "reason": "<否决原因，必填>"},
 "tool": "vcs", "failure_class": "<失败类>", "key_error": "<关键错误/断言>",
 "path": "rtl/<module>.sv",
 "next_step": "<下一轮做什么>"}
```

- `tried` 是 `{approach, result}`，`rejected` 是 `{approach, reason}`，也可传对象数组。**传对象，不要传 JSON 字符串**（服务端会容错解析 JSON 字符串、纯文本转结构，坏 JSON 报错点名字段——容错是兜底，不是规范写法）。被否决方案不要重复提议，否决原因全程保留在任务摘要里就是为这个。
- **失败签名** = 工具 + 失败类 + 关键错误/断言 + 路径，行号/时间戳/十六进制地址会被剥掉：同一失败换 seed、换时间重跑签名不变，真有进展签名才变。`result: "pass"` 清除连续同签名计数。
- **限停判定（A5）**：同签名连续 3 轮、轮次到参考值（debug 20 / locate 10）、harness 总 token 到 2M、sim 连续 timeout 3 次，任一到限即停——停在轮次边界，`task_check_stop` 返回 `action: "stop"` 与停止摘要（目标/已试/否决/当前签名/续跑记录/下一步，标 `unresolved`，不是成功结论）；pack/sim 对已停任务返回 `budget_exhausted` 拒绝新一轮。到达限额的那一轮 pack 结果带 `task_stop_summary`。不要为消标记改签名凑数。标记出现在 `task_usage`（pack 结果和 `task_get` 都有）。
- **两本账口径（M1）**：总 token 判定读任务状态里的 harness 总账（轮次边界由确定性代码/harness 写入），pack 计账 JSONL 只作审计与校准样本，不作判定源。harness 若有 pack 之外的 token（模型输出/工具调用），在轮次边界用 CLI 写累计值：`--task-harness-total <累计token> --task-id <id>`（仅 CLI，模型改不了自己的总量）。旧任务有轮次但没写过总账时 `task_check_stop` 会明确报错，不拿 pack 账冒充——按提示补写即可。
- **续跑（人工带外，模型无此工具）**：停下后由人决定是否加额度：`--task-resume --task-id <id> --resume-by <发起者> --resume-reason "<原因>" --grant-rounds N / --grant-tokens N / --grant-no-progress-rounds N / --grant-sim-timeouts N`。发起者、次数、原因进任务状态与停止摘要；**不重置同签名计数**，只抬限额——无进展停必须显式给 `--grant-no-progress-rounds`，之后同签名继续从原计数累加。
- 模型只产结构化增量，**不直接编辑 `data/tasks/` 状态文件**。状态文件损坏、task_id 非法/不存在都明确报错，不静默覆盖；写入是原子写（临时文件+重命名）。
- CLI 等价：`--task-update --task-id <id> --result fail --failure-tool vcs --failure-class ... --key-error ... --tried "..." --rejected "..." --rejected-reason "..." --next-step "..."`（`--tried`/`--rejected` 接受纯文本或 JSON 对象/数组字符串）。

**第 4 步：解决与归档**

```json
// 先置 done
{"task_id": "<task_id>", "status": "done", "result": "pass", "next_step": "归档"}
// task_archive —— 必须带引用
{"task_id": "<task_id>", "path": "rtl/<module>.sv", "start_line": 120, "end_line": 145,
 "conclusion": "<根因与修复结论，标识符写全>", "title": "<标题>"}
```

归档把结论作为带引用的 `conclusion` 写进验证记忆、回填任务 `memory_refs`，状态文件保留可清理。CLI 等价：`--task-archive --task-id <id> --path ... --start-line ... --end-line ...`。

### 6.4 claim_check 怎么看（归档纪律）

来源教训：云端闭环测试里模型编造了根因主张，引用行号真实、内容主张不成立，归档结论成了合成叙事。PR #12 后 `task_archive` 自动跑确定性抽查，结果以 `claim_check` 写进归档条目和任务状态，**只标记不阻断**：

- 核查内容：引用路径在索引中存在、行号在索引范围内、主张标识符（信号类优先）在引用行中的重叠比例（<50% 警告）、缺失类主张（"缺少/lacks/missing"等）与引用行矛盾（标识符其实存在）警告；结论内联的 `path:start-end` 引用一并核查。
- `claim_check.status`：`ok`（通过）/ 有警告时 `claim_unverified: true` + `warnings` 列表 / 无索引可用时 `unchecked` 并说明原因（此时同样标 `claim_unverified`）。
- **纪律**：归档前人工抽查主张对引用原文——引用存在 ≠ 主张成立，确定性抽查只能抓低级编造，抓不了"行号对、解读错"。`claim_unverified` 的条目被后续任务引用前必须人工复核原文，不得当已验证结论引用。`unchecked` 先查索引路径配置（`VERIF_INDEX`）再归档，别带着未核查标记入库。
- 现场第一次真实归档时人工核对标记口径：警告是否过敏或漏报，记下来供校准。

---

## 7. 验证记忆

### 7.1 三类条目

默认存储 `data/memory/verif_memory.jsonl`，只存带引用的文本：

| 类型 | 内容 | 例 |
|---|---|---|
| `conclusion` | 已确认结论 | 寄存器行为、根因与修复（任务归档产出此类） |
| `failing_case` | 失败用例 | 触发条件、签名、相关引用 |
| `tool_result` | 工具检查结果 | VCS 编译/仿真日志、Verdi 导出的文本失败说明（经解析结构化） |

原始波形（FSDB/VPD/VCD/WLF/FST/SHM/TRN/DSN 及波形目录标记）写入时拒绝。完整日志原文不进记忆——`memory_ingest_log` 只抽结构化证据段。

### 7.2 常用操作

```bash
# 写结论（--text 必须带引用三件套）
PYTHONPATH=src python3 -m ingest.cli --memory-write \
  --memory-type conclusion \
  --title "<标题>" --text "<结论正文>" \
  --path rtl/<module>.sv --start-line 120 --end-line 145 \
  --tags "<逗号分隔>" --symbols "<信号名,逗号分隔>"

# 从文本日志写 tool_result（推荐走 ingest-log 解析版）
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file /path/to/sim_fail.log

# 检索 / 列出 / 相似失败召回
PYTHONPATH=src python3 -m ingest.cli --memory-search --query "<关键词>" --k 8
PYTHONPATH=src python3 -m ingest.cli --memory-list --memory-type conclusion
PYTHONPATH=src python3 -m ingest.cli --memory-similar --from-file /path/to/new_fail.log
```

`--memory PATH` 指定非默认记忆文件（多 IP 可分文件，与 `VERIF_MEMORY` 对齐）；`--item-id` 给稳定 id（默认按类型/路径/行号/标题哈希，重复写同 id 是 upsert）。MCP 侧对应 `memory_write`/`memory_ingest_log`/`memory_search`/`memory_list`/`memory_search_similar`。打包时记忆自动按 query 召回填 6K/10K/16K 记忆桶；`--memory-seed-samples`/`--memory-seed-nack` 是 OpenTitan 样例条目，**真实项目不要跑**，样例条目（sample fixture）不是真实回归结果。

### 7.3 三层记忆分工

| 层 | 管什么 | 入口 |
|---|---|---|
| harness 通用层 | 会话、项目约定、个人偏好 | harness 自己的自动记忆 |
| **领域层（自建验证记忆）** | 带引用的结论/失败/工具结果 | **MCP 记忆工具是唯一入口** |
| 任务层 | 单任务目标/已试/否决/签名/下一步 | `task_*` 工具，状态在 `data/tasks/` |

三层不互相复制：领域材料不从 harness 自动记忆取（它没引用、不可验证、跨 harness 不可移植）；任务过程不进验证记忆（只有归档结论进）；原始波形和完整日志原文三层都不存。**现场待确认：harness 自动记忆形态**——Claude Code / dsh 现场自动记忆存什么、存哪，确认与上表不重复存储后再定团队约定。

---

## 8. 计账与校准

### 8.1 pack 计账（阶段 5）

每次打包（CLI/MCP/stepwise）向 `data/accounting/pack_usage.jsonl` 追加一条 JSONL：时间、入口（`cli`/`cli-stepwise`/`mcp`/`mcp-stepwise`/`library`）、申请/实际档位、`tier_capped`/`budget_clamped`、输入预算、各桶预算与实际用量、日志截断标记、任务 id。**只含计数与标记，不含问题/日志/记忆原文**，可以放心汇总。默认开启；`VERIF_ACCOUNTING=off` 或 CLI `--no-accounting` 关闭，`VERIF_ACCOUNTING_PATH` 改路径，非法值报错点名变量。计账写失败只在 summary 标 `accounting_warning`，不让打包失败——看到警告如实告知，不要为此重试打包。注意：多进程并发写同一 JSONL 无锁，团队共用工作目录时按人拆 `VERIF_ACCOUNTING_PATH`。

```bash
PYTHONPATH=src python3 -m ingest.cli --accounting-report
# 或指定文件：--accounting-report /path/to/pack_usage.jsonl
```

报告含：各档占比/总量/均值/峰值/利用率、`tier_capped`/`budget_clamped` 次数、日志桶截断率、按入口、按天汇总。`get_budget` 结果的 `accounting` 字段看当前计账状态。

### 8.2 两本账分开看

- **打包器账**：32K/64K/128K 预算与实际 packed token，`--accounting-report` 看这个。
- **harness 账**：模型实际消耗，含多步读 pack 文件往返、工具结果回灌。云端实测 debug 每轮 harness 总量约 170–200K，远超 pack 本身——debug 检索桶每轮填满约 64K，检索精度直接决定 harness 成本。两本账不是同一计数，汇报和校准时分开，别拿 harness token 去对打包预算。

### 8.3 两周观测后校准什么

参考阈值（提议值，未校准）：**debug 20 轮、locate 10 轮、同失败签名连续 3 轮无进展、任务总 token 2M**；lookup 无轮次参考值。观测约两周后：

1. 跑 `--accounting-report` 看档位配比（修正设计假设的 lookup:locate:debug = 7:2:1）、封顶/钳制频次、日志截断率。
2. 任务层看轮次分布、同签名无进展标记分布、总 token 分布，据此校准上面四个参考值。
3. **并发配额**：把同一时间窗的计账与 vLLM 指标对齐——running/waiting 请求数、KV cache 使用率、TTFT 分位数、prefix cache 命中率（指标名以现场 vLLM 版本为准）。用 KV 总块数与单请求占用估并发上限（×0.8 安全系数）。**现场待确认：vLLM 参数**（`--max-model-len` 是否 512K、量化精度、tensor parallel 是否跨两卡、`--enable-prefix-caching` 是否开、启动日志 KV 总块数与块大小）——组装顺序的 prefix 收益和并发账都依赖它。
4. 决定是否给 debug 设并发上限；限停已默认开启（A5），用计账与任务分布校准 `[stop]` 阈值，校准前不收紧，校准期可临时 `VERIF_STOP_ENABLED=off`。限停执行方是 harness 循环控制器（每轮开始前 `task_check_stop` 查判定、优雅停在轮次边界），MCP 只判定不终止循环。

---

## 9. 故障排查

| 现象 | 原因与处理 |
|---|---|
| `invalid tier` / 配置报错点名字段 | 档位名只接受 `lookup`/`locate`/`debug`；查 `--tier`、`VERIF_BUDGET_TIER`/`MAX_TIER`、`configs/budget.toml` 未知字段或类型。Python <3.11 时配置文件只支持扁平 `key = "value"`。跑 `./scripts/check-offline` 看它报告的 effective tier。 |
| 传了日志却报错 | 日志桶只在 debug 档。lookup/locate 传 `log_file`/`--log-file` 明确报错——改 `--tier debug`，或先 `memory_ingest_log` 入记忆再打包召回。 |
| 结果标 `tier_capped: true` | 申请档超过现场 `max_tier` 被降档（高峰封顶或配置）。看 `requested_tier` 确认；debug 降档时日志段进丢弃清单。不要绕过，如实告知；确需大档等高峰过或找管理员调 `VERIF_BUDGET_MAX_TIER`。 |
| 结果标 `budget_clamped: true` | 裸 `--budget`/`input_budget` 超 64K 被钳。突破 64K 显式用 debug 档，不要调大裸预算。 |
| `log_truncated: true` | 日志超 32K 桶，按重要性截断，丢弃段在 `dropped_log_items`。换更聚焦的日志（只留失败窗口）或拆多轮，不要假装日志完整。 |
| 波形文件被拒绝 | FSDB/VPD/VCD 等永不进记忆/日志桶。用 Verdi 导出文本失败说明，或给 VCS 文本日志。 |
| claim_check 是 `unchecked` | 无索引可用：多半 `VERIF_INDEX` 没指到真实索引，或归档引用路径口径与索引不一致（见 3.3）。修配置后重新归档核查，不要带未核查标记当结论用。 |
| claim_check 有 warnings | 主张与引用对不上（标识符重叠低、缺失类主张与原文矛盾、引用不存在/行号越界）。人工打开原文核对，修正结论或引用后再归档；标记不阻断，但纪律上不许带警告入库当已验证。 |
| MCP 工具不出现 / initialize 超时 | dsh 多半是帧格问题：确认注册的是 `scripts/dsh-mcp-ndjson-bridge.py` 不是 `scripts/verif-mcp`；`@deepseek-ai/dsh-mcp-client` 版本与 `dsh --version` 对齐；路径全绝对。Claude Code 反之直连 `scripts/verif-mcp`。先跑 `PYTHONPATH=src python3 -m verif_mcp.smoke` 分清是服务问题还是 harness 接线问题。 |
| pack 结果模型读不全 | dsh 截断工具结果。设 `VERIF_PACK_DIR` 到模型可读目录，让正文落分块文件，模型逐个 read 完再作答（5.3）。`--json` 日志 8192 字符截断只影响日志，别当调用失败。 |
| 检索召回差、引用对不上 | 先查索引是否过期（代码改了没重建）、语料根目录层级是否变过、query 是否太长/没带标识符。`search_chunks` 单独验召回；试检索（3.2）抽查已知信号。 |
| task_id 不存在 / 状态文件损坏 | 明确报错不静默覆盖。`task_list` 看现有任务；状态文件在 `data/tasks/`，损坏的不要手改凑数，废弃重建并在新任务 goal 里注明。 |
| `accounting_warning` 非空 | 计账没落盘（路径权限/磁盘）。打包结果有效，不要重试打包；修 `VERIF_ACCOUNTING_PATH` 指向可写位置。 |
| check-offline FAIL | 按行看：`QWEN_MODEL` 必须精确 `qwen4-35b-A3B`；`QWEN_BASE_URL` 须内网/回环；环境里有云端 API key 变量即 FAIL（离线验收不许带）；有公网已建立连接先断开再跑。 |

---

## 10. 现场验证顺序

按依赖排，前四项一次现场会话可做完。云端已验证的是接线与机制（dsh lookup 一轮、多轮 debug 三轮，公开 OpenTitan + 合成日志）；以下全部是云端替代不了的现场项，结论以本地模型 + vLLM 实测为准。

### 第一步：环境确认

- [ ] `python3 --version`（决定 tomllib 还是降级解析，见 2.1）
- [ ] `./scripts/check-offline` 全过，记录 effective default/max tier
- [ ] vLLM 参数记录：max-model-len、量化、TP 方式、prefix caching 开关、KV 总块数/块大小（**现场待确认**）
- [ ] harness 自动记忆形态确认，与三层分工不重复（**现场待确认**，见 7.3）
- [ ] 真实项目建索引（第 3 节），试检索抽查已知信号引用无误；`VERIF_INDEX` 指向真实索引
- [ ] harness 接线冒烟：`get_budget` 看档位表，真实 query 调一次 `pack_context` 看引用

### 第二步：真实题 lookup 回归

组装顺序（稳定前缀优先）是阶段 3 改的，内容与引用未变，但位置敏感性可能影响答案质量，云端未验。真实项目没有阶段 0 基线，不跑 OpenTitan L1–L3，改法：

- [ ] 自备 **3 道知道答案的 lookup 题**（规格行为、寄存器、时序各一），lookup 档在本地 qwen4-35b-A3B + vLLM 各跑一遍
- [ ] 核对：要点是否全命中、引用 path:line 内容是否真对应、有无编造、Gaps 是否诚实
- [ ] 同时看 vLLM prefix cache 命中（指标名以现场版本为准）——命中率是观测项，不预设结论
- 这验的是「能不能用」；严格对比组装顺序退化需 OpenTitan 基线，现场不做也不必做

### 第三步：debug 闭环试跑

- [ ] 选一个真实失败，走完整 6.3：日志入记忆 → task_create → debug pack 带日志 → 多轮 task_update → 归档
- [ ] 第一次归档人工核对 `claim_check` 标记口径（6.4），团队约定 `claim_unverified` 条目引用前必复核
- [ ] 记录每轮 pack 账与 harness 账（8.2），感受检索桶填满的成本

### 第四步：两周计账观测

- [ ] 确认计账开启、`data/accounting/pack_usage.jsonl` 正常落盘、`data/tasks/` 不进版本管理
- [ ] 记录团队并发规模（典型在线、峰值请求、有无排队网关）
- [ ] 两周后 `--accounting-report` + vLLM 指标对齐，校准参考阈值与并发配额，决定是否限停（8.3）

### 边界重申

- 公司规格/RTL/真实失败日志不喂云端 API（DashScope 等只用于公开语料实验），不带出研发网。
- 云端 OpenTitan 验证 ≠ 现场验收；现场通过标准是上面四步在本地模型上成立。
- 之后才考虑：更难的 v2 实验（真实长日志、无手工关键词、真实记忆、多轮取中位数）、限停与 harness 循环控制器、opensim 模块进 CI。

---

## 附：命令速查

```bash
# 环境
python3 --version
export QWEN_BASE_URL=http://127.0.0.1:8000/v1 QWEN_MODEL=qwen4-35b-A3B
./scripts/check-offline

# 建索引（真实项目）
PYTHONPATH=src python3 -m ingest.cli /path/to/project/<ip> \
  --out data/index/<ip>_chunks.jsonl --query "<已知关键词>" --k 8

# CLI 打包
PYTHONPATH=src python3 -m ingest.cli --pack data/index/<ip>_chunks.jsonl \
  --query "<query>" --tier lookup            # locate / debug 同理
PYTHONPATH=src python3 -m ingest.cli --pack data/index/<ip>_chunks.jsonl \
  --query "<query>" --tier debug --log-file /path/to/sim_fail.log --task-id <id>

# 记忆
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log --from-file /path/to/sim_fail.log
PYTHONPATH=src python3 -m ingest.cli --memory-search --query "<关键词>" --k 8
PYTHONPATH=src python3 -m ingest.cli --memory-list

# 任务（CLI 等价）
PYTHONPATH=src python3 -m ingest.cli --task-create --task-goal "<目标>" --tier debug
PYTHONPATH=src python3 -m ingest.cli --task-list
PYTHONPATH=src python3 -m ingest.cli --task-get --task-id <id>

# 计账 / 冒烟
PYTHONPATH=src python3 -m ingest.cli --accounting-report
PYTHONPATH=src python3 -m verif_mcp.smoke
./scripts/verif-mcp        # MCP 服务（Claude Code 直连；dsh 走 NDJSON 桥）
```

仓库内延伸阅读：`README.md`、`docs/mcp.md`、`docs/dsh-deploy.md`、`docs/budget-tiers-design.md`、`.agents/skills/verif-assistant/SKILL.md`、`docs/offline-deploy.md`、`docs/html-ingest.md`、`docs/log-ingest.md`。
