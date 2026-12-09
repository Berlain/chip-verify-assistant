# 离线环境部署与验收标准

本文对照当前仓库实现写成，供公司离线研发网部署和验收使用。验收标准已按产品侧锁定的六条，以及随后三点修订定稿。

安装命令和路径以本文件为准；MCP 注册细节也可对照 [mcp.md](mcp.md)。OpenTitan I2C 三题的题目与判定口径见 [acceptance-i2c.md](acceptance-i2c.md)。

本地模型的 base URL、密钥和内网地址不要写入本文、不要提交进仓库、不要发在群里。只放在本机环境变量，或到与技术侧的私聊里用加密表单提交。文档里的地址只用本机占位，例如 `http://127.0.0.1:8000/v1`。

## 模型口径（2026-12-10）

一期验收的本地运行时模型改为 `qwen4-35b-A3B`。它是 MoE，名称所示约 3B 激活参数，官方上下文 1M token。不再以 `qwen3.8-27b` 为运行时目标。

换模之后，线 A 的 4.1 与 4.2、C2，以及 RTL 评测，都必须在本地 `qwen4-35b-A3B` 上重新跑。此前 `qwen3.8-27b` 的结果只保留作历史对照，不得结转为本期通过。这包括已冻结的 DSH 云端替身结果：DashScope 上的联网评测（见 [acceptance-i2c.md](acceptance-i2c.md)），以及 opensim `closed-loop` 用云端 `qwen3.8-27b` 替身做过的 RTL 闭环（见 [opensim.md](opensim.md)）。4.1 仍须先完成，才能做一期收口。换模不放宽任何已锁定的验收要求，也不改锁定预算。

RTL 评测指：在打包上下文上定位并回答 RTL / testbench 问题。范围包括一期三题里的定位代码、4.2 的内部 RTL 检索与作答，以及上面已冻结的 RTL 闭环。这些旧结果都不能代替在新模型上的重跑。RTL 评测的重跑不改变「一期收口必须先完成 4.1」。opensim 闭环仍然不是线 A、C2 或 VCS/Verdi 的替代。

## 锁定的六条验收标准

1. 运行时完全离线：Claude Code / Deepseek 只指向本地 qwen4-35b-A3B，检索、打包、验证记忆都在研发网本地，全过程无外网、无云端模型调用。
2. harness 能通过本地 MCP 调用检索、按预算打包、验证记忆读写。
3. 能导入公司网页规格书和内部 Verilog，按条款、模块、信号建索引；VCS 编译和仿真日志可写入验证记忆；原始波形文件拒绝入库。
4. 每次总输入默认不超过 32K、上限 64K，检索约 20K、记忆约 6K、指令约 6K，每条材料都带路径和行号或条款引用。
5. 在一份裸拼会超过 64K 的公司内部模块上，用本地 qwen4-35b-A3B 跑通查规格、定位相关代码、给出下一步建议；答案必须能在打包上下文的引用里对上，不能编造未引用的事实。
6. 公司 RTL、规格书、日志和记忆数据都不出研发网。

第 5 条在公司项目对接（第 4.2 节）落实，作答模型为本地 `qwen4-35b-A3B`。一期收口（第 4.1 节）仍须先在离线本地模型上重跑与联网评测相同的 OpenTitan I2C 三题；只有离线环境拿不到这套索引时，才允许换题。4.1 和 4.2 的每次运行都必须能证明没有外网请求，方法见第 3.8 节。此前 `qwen3.8-27b` 的结果，包括已冻结的 DSH 云端替身结果，不得结转为 4.1、4.2、C2 或 RTL 评测的通过。

本阶段还有一项并行完成标准是 C2（第 4.3 节）：在研发网现场，用真实 VCS 编译/仿真日志和 Verdi 导出的失败文本，校准失败分类和同类召回。真实日志正文无法从公司内网带出，因此不要把日志拷到外网或助手侧电脑；现场只回报通过或不通过，以及需要改的钩子类型。仓库样例上的分类和同类召回只是预备，不能算 C2 完成。

## 1. 目标与边界

在完全离线的芯片研发环境中，把本助手作为本地工具层，挂进已有的 Claude Code 或 Deepseek Harness。运行时只指向本地部署的 qwen4-35b-A3B，不访问外网，不调用云端模型。

一期先做验证助手：查规格、定位相关代码、给出下一步建议。不做自动写完整 testbench、跑回归、自动修 bug。原始 Verdi 波形不进入模型；失败信息只用 VCS 日志和 Verdi 导出的文本。公司 RTL 只在内网使用，不得带出研发网。

## 2. 带进离线网的制品清单

通过内网 git、制品库或存储介质拷入，不要在离线机访问外网 GitHub 或公网 PyPI。

必须带入：

- 本仓库代码：`src/`、`scripts/`、`configs/mcp/`、根目录 `.mcp.json`、`docs/`。
- OpenTitan I2C 索引 `data/index/i2c_chunks.jsonl`（约 1.4M，4.1 验收必需）。若需重建索引，再带上 I2C 的规格 / RTL / testbench 本地副本（不要用外网去克隆）。
- 与联网评测相同的打包备份，便于对照：`notes/acceptance-packs/{stretch,scl,nack}-{retrieved,memory,stats}.*`。
- Python 3。导入 HTML 规格书时，再带上 `beautifulsoup4` 的离线 wheel（MCP 服务、打包器和记忆模块本身只需标准库）。

建议一并带入：

- `data/memory/verif_memory.jsonl`（若要用已有的验证记忆；其中的 OpenTitan 示例条目是样例模板，不是公司项目结论）。
- `scripts/verif-mcp`、`scripts/dsh-mcp-ndjson-bridge.py`、`scripts/check-offline`。

不要带入或不要当作离线验收脚本使用：

- `notes/acceptance-packs/dashscope-eval/run_eval.py`（该脚本指向公有云，只用于此前的联网评测）。
- 公司 RTL、规格书、VCS 日志、验证记忆中的公司数据。这些只在研发网内准备，不得拷到外网仓库。
- 任何云端 API key。

本地 qwen4-35b-A3B、Claude Code 和 Deepseek Harness 按现场已有部署使用，不必作为本仓库制品带入。

## 3. 部署步骤

下列路径以 `/opt/verif-assistant` 为例，换成实际目录即可。

### 3.1 放入工程并安装依赖

```bash
cd /opt/verif-assistant
# 导入 HTML / HTM 规格书时需要：
python3 -m pip install --no-index --find-links=/path/to/wheels beautifulsoup4
# 若内网有 PyPI 镜像，也可以走镜像，不要访问公网 PyPI
```

只导入 Markdown 和 Verilog / SystemVerilog 时，可以暂时不装 BeautifulSoup。MCP 服务本身无需安装 MCP SDK。

确认入口可执行：

```bash
test -x scripts/verif-mcp && test -x scripts/dsh-mcp-ndjson-bridge.py && test -x scripts/check-offline
PYTHONPATH=src python3 -c "import verif_mcp, ingest"
```

### 3.2 配置本地 Qwen 的 OpenAI 兼容接口

在 **harness** 侧（不是 MCP 服务的必填变量）把模型指到本地 OpenAI 兼容接口，至少支持 `POST /v1/chat/completions`：

```bash
export QWEN_BASE_URL=http://127.0.0.1:8000/v1
export QWEN_MODEL=qwen4-35b-A3B
```

模板见 `configs/mcp/qwen.env.example`。请按所用 Claude Code / Deepseek Harness 的「自定义 OpenAI 兼容后端」字段填写。地址必须是本机或研发网内网，禁止指向任何云端模型网关。若本地服务需要令牌，只放在本机环境变量（例如 `QWEN_API_KEY`），不要提交进仓库。

打包后的输入大约 28K–30K token，请把超时设得足够长（建议不少于 10 分钟），输出预留约 8K token。

`src/verif_mcp/qwen_client.py` 是可选、默认关闭的本地调用辅助，MCP 服务和默认冒烟测试都不会导入它。

### 3.3 向 Claude Code / Deepseek 注册本地 MCP

本仓库提供本地 stdio MCP 服务，工具包括：

- `search_chunks`：按已建索引检索（条款 / 模块 / 信号等关键词）
- `pack_context`：按锁定预算打包检索上下文，并附上相关验证记忆
- `pack_context_stepwise`：首个打包与 `pack_context` 相同，再从首包已有引用生成跟进包；每包仍遵守同一预算，不抬默认窗口，也不把多个跟进包拼在一起
- `memory_search` / `memory_write` / `memory_list`：验证记忆读写
- `memory_ingest_log`：解析 VCS 编译/仿真日志或 Verdi 导出失败文本，写入带引用的记忆
- `memory_search_similar`：按失败类别和指纹召回同类既往失败（样例上的预备不是 C2）
- `get_budget`：查看 32K / 64K 分桶和 8K 输出预留

服务只通过 stdin/stdout 通信，不访问网络，也不调用模型。由 harness 把 `pack_context` 的结果发给本地 qwen4-35b-A3B。

**Claude Code：** 在本仓库目录启动时，根目录 `.mcp.json` 会注册名为 `verif-assistant` 的 stdio 服务，命令为 `./scripts/verif-mcp`。工作目录不是本仓库时，使用绝对路径，并设置 `VERIF_ROOT`（必要时再设 `VERIF_INDEX`、`VERIF_MEMORY`），示例见 `configs/mcp/claude_desktop_config.snippet.json`。也可以执行：

```bash
claude mcp add --transport stdio --scope project verif-assistant -- /opt/verif-assistant/scripts/verif-mcp
```

**Deepseek Harness：** 若现场还没有 DSH，先按官方方式安装。需要 Node.js（官方要求 ≥ 22.19）。在能访问 npm 的机器上执行：

```bash
npx @deepseek-ai/dsh web --no-open
```

默认 Web UI 在 `http://127.0.0.1:3080`。官方说明见 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)。离线网不要在现场机器直接访问公网 npm，应事先把 Node 和 `@deepseek-ai/dsh` 制品拷入。

启动后打开 **Settings → Models**，把模型指到本地 qwen4-35b-A3B 的 OpenAI 兼容接口（字段以现场 DSH 的模型配置说明为准，官方指南见 [Configure models](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/guide/providers.md)）。禁止指向 `api.deepseek.com` 或其他云端网关。然后把本仓库选为工作区。

DSH 0.2.2-rc.5 自带的 MCP 客户端在 stdio 上使用换行分隔的 JSON，而 `scripts/verif-mcp` 仍使用 Content-Length。把 DSH 直接指到 `scripts/verif-mcp` 会使初始化超时。DSH 应注册 `scripts/dsh-mcp-ndjson-bridge.py`。Claude Code 和根目录 `.mcp.json` 仍直接调用 `scripts/verif-mcp`。完整的安装、桥接、注册和实呼步骤见 [dsh-deploy.md](dsh-deploy.md)。样例是 `configs/mcp/deepseek-harness.mcp.json` 与 `configs/mcp/deepseek-harness.cordis.patch.yml`，把其中的 `/ABSOLUTE/PATH/TO/verif-assistant` 换成实际路径。

实装冒烟：在已指向本地 Qwen 的 DSH 会话中调用 `mcp__verif-assistant__pack_context`，查询恰好为 `target clock stretching`，其余参数保持默认，确认返回带 path:line 引用的打包结果。本次运行须按第 3.8 节证明没有外网请求。可联网开发机上的接线试验不能代替这条离线冒烟，也不能代替下面的 `python3 -m verif_mcp.smoke`。

不启动 harness 的本地冒烟（需要 I2C 索引就位，不调用模型）：

```bash
cd /opt/verif-assistant
PYTHONPATH=src python3 -m verif_mcp.smoke
```

它会调用 `initialize`、`tools/list`（列表里必须有 `pack_context_stepwise` 和 `memory_ingest_log`，但冒烟不会去调用 `pack_context_stepwise`、`memory_search_similar` 或 `get_budget`）、`search_chunks`、`pack_context`（查询 `target clock stretching`）、一次 `memory_write` 结论、被拒绝的 `.fsdb` `memory_write`、被拒绝的 `.fsdb` `memory_ingest_log`、一次样例仿真日志的 `memory_ingest_log`，以及再次 `pack_context`（查询 `i2c_target_stretch_timeout`）以确认该日志被召回。这只是不启动 harness 的基线，不能代替 Claude Code 或 Deepseek 的一次实装调用。

### 3.4 导入网页规格书和 Verilog，建立本地索引

导入器识别：

- 规格：`.html`、`.htm`、`.md`（以及路径中含 `data` 的 `.hjson` / `.json`）。HTML 按标题等结构切块，引用带路径和行号。编码探测（BOM、meta charset / http-equiv，回退 utf-8 与 gb18030/gbk 等）、目录页降权和行号范围约定见 [html-ingest.md](html-ingest.md)。本地冒烟可用仓库合成样例 `data/samples/html/`，不必访问外网文档站；输出请写到单独的索引文件，不要覆盖 I2C 的 `data/index/i2c_chunks.jsonl`。
- 代码：`.sv`、`.v`、`.vh`、`.svh`，按模块和信号切块。路径中含 `dv`、`tb` 或 `tests` 的标成 testbench，其余标成 RTL。

一次导入只接受一个根目录，且 `--out` 是覆盖写入。规格书和 RTL 不在同一棵树时，先做本地汇聚目录（复制或软链接）：

```bash
mkdir -p /opt/verif-data/staging
ln -s /path/to/html-or-md-specs /opt/verif-data/staging/docs
ln -s /path/to/internal-rtl     /opt/verif-data/staging/rtl
# 如有 testbench，同样链进来

cd /opt/verif-assistant
PYTHONPATH=src python3 -m ingest.cli /opt/verif-data/staging \
  --out data/index/company_chunks.jsonl
```

命令成功后会打印 `chunks` / `tokens` / `by_type` / `files`。其中 `tokens` 就是该模块「裸拼」大小。第 4.2 节要求这个数字大于 64000：

```bash
PYTHONPATH=src python3 -c "
from pathlib import Path
from ingest.store import ChunkStore
s = ChunkStore.load(Path('data/index/company_chunks.jsonl'))
print(s.stats())
"
```

也可以分两次导入再合并（不要对同一个 `--out` 连续跑两次指望追加）：

```bash
PYTHONPATH=src python3 -m ingest.cli /path/to/specs --out data/index/specs.jsonl
PYTHONPATH=src python3 -m ingest.cli /path/to/rtl   --out data/index/rtl.jsonl
cat data/index/specs.jsonl data/index/rtl.jsonl > data/index/company_chunks.jsonl
```

切换索引和记忆路径：

```bash
export VERIF_ROOT=/opt/verif-assistant
export VERIF_INDEX=/opt/verif-assistant/data/index/company_chunks.jsonl
export VERIF_MEMORY=/opt/verif-assistant/data/memory/verif_memory.jsonl
```

做第 4.1 节 I2C 验收时，把 `VERIF_INDEX` 改回 `data/index/i2c_chunks.jsonl`（或省略，MCP 默认即此文件）。这些变量可写在 MCP 配置的 `env` 里。

若离线环境没有现成的 `data/index/i2c_chunks.jsonl`，而本地又有 OpenTitan I2C 树，可以重建：

```bash
PYTHONPATH=src python3 -m ingest.cli data/opentitan/hw/ip/i2c \
  --out data/index/i2c_chunks.jsonl
```

`data/opentitan/` 默认不进入 git，须用离线副本，不要在离线机访问外网去克隆。

### 3.5 写入验证记忆

```bash
cd /opt/verif-assistant
PYTHONPATH=src python3 -m ingest.cli --memory-write \
  --memory-type tool_result \
  --from-file /path/to/vcs_compile_or_sim.log \
  --title "VCS sim log: <case name>" \
  --path /path/to/vcs_compile_or_sim.log \
  --tags "vcs,sim"
```

已确认结论用 `--memory-type conclusion`，失败用例用 `failing_case`。Verdi 导出的**文本**失败说明同样用 `tool_result` 写入。传入 `.fsdb`、`.vpd`、`.vcd`、`.wlf` 等波形路径会被拒绝。也可以通过 MCP 工具 `memory_write` 完成同样操作。解析日志并提取测试名、错误行和 `path:line` 引用，可用 `--memory-ingest-log` 或 MCP 工具 `memory_ingest_log`（说明见 [log-ingest.md](log-ingest.md)）；验收条款不变。

检索或列出：

```bash
PYTHONPATH=src python3 -m ingest.cli --memory-search --query "<问题关键词>" --k 8
PYTHONPATH=src python3 -m ingest.cli --memory-list
```

同类失败召回（现场校准见第 4.3 节）请写入单独的记忆文件，不要覆盖仓库自带的样例 `data/memory/verif_memory.jsonl`：

```bash
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log   --from-file /path/to/vcs_or_verdi.txt   --memory /opt/verif-data/c2-memory.jsonl
PYTHONPATH=src python3 -m ingest.cli --memory-similar   --from-file /path/to/vcs_or_verdi.txt   --memory /opt/verif-data/c2-memory.jsonl
```

### 3.6 打包预算

默认每次总输入 32K token：检索材料约 20K，验证记忆约 6K，系统与任务指令约 6K；另预留 8K 给输出。上限 64K。`--budget 64000` 按同一比例放大，也可用 `--retrieved-budget` 等单独覆盖。超出预算时继续裁检索，不硬塞。每条材料必须带路径和行号引用。

`qwen4-35b-A3B` 的官方上下文是 1M token。这不改变默认 32K，也不改变 64K 上限。不要把材料填进这 1M。任何放宽默认或上限，都要等第 7 节的对照实验有结果之后再决定。在那之前，预算保持上面这一套锁定数字。

一次 20K 检索包不够时，用分步取证，而不是抬默认预算或把材料硬塞进首包。CLI 为 `--pack ... --query ... --stepwise`（可选 `--max-followups`，默认 8，表示首包之后最多再跑 8 次跟进打包）；MCP 工具为 `pack_context_stepwise`。跟进查询只从首包已有引用派生。每个跟进包仍是独立的 20K/32K 包，按步、一次一个地交给模型。跟进包绝不拼接，也不拼成更大的上下文窗口。详见 [pack-recall.md](pack-recall.md)。

### 3.7 三题怎么跑

**4.1 一期收口（优先，且必须是与联网评测相同的三题）：**

确认 `VERIF_INDEX` 指向 `data/index/i2c_chunks.jsonl` 后，用下面三条查询分别打包（也可在 Claude Code / Deepseek 里调用 MCP 工具 `pack_context`，查询相同）：

```bash
cd /opt/verif-assistant
# 任务 1 查规格：target clock stretching
PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "target clock stretching" --budget 32000 \
  --pack-out notes/acceptance-packs/offline-task1-stretch.json

# 任务 2 定位代码：cio_scl_i 与控制器 FSM
PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "cio_scl_i controller FSM" --budget 32000 \
  --pack-out notes/acceptance-packs/offline-task2-scl.json

# 任务 3 下一步建议：Controller NACK handling
PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "controller NACK handling" --budget 32000 \
  --pack-out notes/acceptance-packs/offline-task3-nack.json
```

打包统计里应看到检索材料约 20K、记忆桶非空且不超过约 6K。题目正文与判定口径以 [acceptance-i2c.md](acceptance-i2c.md) 为准；`notes/acceptance-packs/` 下已有与联网评测相同的 retrieved / memory 备份，可供对照，但离线验收须在本机重新打包或明确复用该备份后，发给**本地** qwen4-35b-A3B。

然后在已指向本地 qwen4-35b-A3B 的 Claude Code 或 Deepseek Harness 中，把本次打包结果（检索材料 + 验证记忆 + 任务说明）交给模型。要求只根据打包材料作答，引用使用包内的 `path:start-end`，包外内容写入 Gaps，不要编造。不要使用 `notes/acceptance-packs/dashscope-eval/run_eval.py` 做本项验收。该脚本和已冻结的 `qwen3.8-27b` 云端结果只作历史对照。

只有离线环境确实拿不到 I2C 索引和这套打包备份时，才允许更换题目，并在验收记录里写明原因。替换题仍须覆盖查规格、定位代码、下一步建议，并遵守同一套引用与不出网要求。

**4.2 公司模块三题：** 将 `VERIF_INDEX` 指向第 3.4 节生成的公司索引，先确认 `stats()["tokens"] > 64000`，再针对该模块各出一题（查规格、定位相关代码、给出下一步建议），同样用 `pack_context` 或上面的 `--pack` 命令打包，由本地 qwen4-35b-A3B 作答。`qwen3.8-27b` 上的旧答案不得结转。

### 3.8 如何证明没有出网

验收窗口内用下面三层检查，证据留在研发网，不要把含内网地址的完整报告发到群里或外网。群里只需要汇报通过或失败。

**A. 配置检查（每次开跑前必做）**

```bash
cd /opt/verif-assistant
# 先在本机导出 QWEN_BASE_URL / QWEN_MODEL（不要把值贴到聊天里）
./scripts/check-offline
```

该脚本会：

- 解析 `QWEN_BASE_URL`，解析失败或解析到公网地址则失败。
- 拒绝已知云端模型网关（包括 DashScope、OpenAI、Anthropic、Deepseek 公网 API 等）。
- 检查 `http_proxy` / `https_proxy` / `all_proxy`：若指向公网，则失败。
- 若环境里存在 `DASHSCOPE_API_KEY`、`OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`DEEPSEEK_API_KEY`，则失败（离线验收不得使用云端密钥）。不会打印密钥内容。
- 列出已建立的 TCP 连接中指向公网地址的会话；发现则失败。
- 若存在默认路由，只记录警告（内网机器也可能有默认路由）。需要最强隔离时加 `--strict-no-default-route`。

**B. 运行中检查（与三题同时进行）**

另开一个终端，在跑题期间持续观察，或在跑完后立刻再执行一次 `./scripts/check-offline`。也可以手工核对 MCP 进程没有向外建链（该服务只走 stdin/stdout）：

```bash
# 把 <harness-pid> 换成 Claude Code / DSH / 本地 Qwen 服务的进程号
ss -tnp | grep -E '<harness-pid>|<qwen-pid>' || true
```

MCP 进程不应出现指向公网的 ESTABLISHED 连接；模型进程只应连接到本机或内网的 Qwen 地址。

**C. 最强证明（推荐在正式验收窗口使用）**

验收开始前关闭外网网卡，或删除指向外网的默认路由，只保留研发网路由，然后加严格开关：

```bash
# 示例：先确认哪张网卡是外网，再在窗口内关闭它（命令需现场权限）
# sudo ip link set <wan-if> down
./scripts/check-offline --strict-no-default-route
# 跑完三题后再次执行上述检查，再恢复网络
```

若现场不允许关网卡，至少保留 A、B 的通过记录，并说明默认路由的下一跳属于研发网网关。三种方式都通过，才能在验收记录里写「本次运行没有外网请求」。

## 4. 验收标准

### 4.1 一期收口（必须先完成）

用与联网评测相同的打包上下文，在离线环境的本地 qwen4-35b-A3B 上重跑同一套 OpenTitan I2C 三题。此前在 `qwen3.8-27b` 上的结果，包括已冻结的 DSH 云端替身结果，不得结转。三题是：

1. 查规格：target clock stretching
2. 定位相关代码：`cio_scl_i` 与控制器 FSM
3. 给出下一步建议：Controller NACK handling

只有离线环境拿不到这套索引时，才允许更换题目，并在记录中说明。须同时满足：

- 三次调用成功，答案站得住，且只依据打包上下文中的引用材料，没有编造未引用事实。引用为路径加行号，且能在本包内对上。
- 在默认 32K 预算下，检索材料不超过约 20K，验证记忆非空且不超过约 6K。
- 运行时不出网，不调用 Claude / Deepseek 等云端模型；按第 3.8 节完成检查，证明本次运行没有外网请求。
- harness 能通过本地 MCP 调用 `search_chunks`、`pack_context` 和验证记忆读写（可用第 3.3 节的 `python3 -m verif_mcp.smoke` 作为不启动 harness 的基线，再加上 Claude Code 或 Deepseek 的一次实装调用）。

联网评测通过只作为中间验证，不能代替本条。此前 `qwen3.8-27b` 的结果，包括已冻结的 DSH 云端替身结果，只作历史对照，不得结转。本条仍是一期收口的前置：4.1 未在本地 `qwen4-35b-A3B` 上通过之前，不能做一期收口。

本条通过之后，再完成：

- Deepseek Harness 实装冒烟：在现场 DSH 中注册本 MCP，成功调用 `pack_context`；模型指向本地 qwen4-35b-A3B。
- 网页规格导入冒烟：对本地保存的 HTML 规格书（公司文档中心导出，或预先保存的 AIC 文档镜像）执行第 3.4 节导入，抽样检索能命中对应条款。若离线环境访问不到外网文档站，改用内网同等网页文档。若暂时没有公司或 AIC 的本地 HTML，可用仓库合成样例 `data/samples/html/` 做导入与条款检索冒烟（见 [html-ingest.md](html-ingest.md)）；这不能代替 4.2 对公司网页规格书的验收。

### 4.2 公司环境对接（一期收口之后优先做）

验收对象必须是一份**裸拼会超过 64K** 的公司内部模块（用第 3.4 节 `stats()["tokens"]` 证明），否则证明不了检索是必要的。公司 Verilog、规格书、日志和记忆数据不出研发网。须同时满足：

1. **离线约束**：运行时不出网；索引、记忆和 MCP 全部本地部署。按第 3.8 节证明本次运行没有外网请求。
2. **网页规格书导入**：能导入公司网页版规格书并检索到相关条款。
3. **内部 RTL 检索**：能对内部 Verilog 按模块、信号检索，并带着引用定位到相关代码。
4. **VCS 日志记忆**：能写入并在下一轮召回 VCS 编译/仿真日志（及 Verdi 失败文本）；原始波形写入被拒绝。
5. **预算与引用**：每次打包遵守 32K 默认 / 64K 上限，材料均带路径和行号或条款引用。
6. **三项任务**：在该内部模块上跑通「查规格、定位相关代码、给出下一步建议」，由本地 qwen4-35b-A3B 依据打包上下文作答；答案必须能在打包上下文的引用里对上，不能编造未引用的事实。`qwen3.8-27b` 上的旧答案不得结转。内部 RTL 的定位与作答属于 RTL 评测，同样必须在新模型上重跑。
7. **Harness 接入**：Claude Code 能通过 `.mcp.json`（或等价绝对路径配置）调用本地 MCP；Deepseek 按实装完成一次同等冒烟。

### 4.3 C2 现场校准（与 4.2 并行，日志不离开研发网）

真实 VCS 编译/仿真日志和 Verdi 导出的失败文本无法从公司内网带出，因此 C2 必须在研发网已部署的助手上完成，不要把日志正文拷到外网、公开仓库或助手侧电脑。C2 必须在本地 `qwen4-35b-A3B` 上重跑。此前 `qwen3.8-27b` 时期的记录，包括已冻结的 DSH 云端替身结果，不得结转为 C2 通过。

仓库里的样例日志和标明 synthetic 的公开格式钩子，只用作出发点和回归，**不能算 C2 完成**。说明见 [log-ingest.md](log-ingest.md)。

在研发网准备至少各一份真实的：

- VCS 编译日志
- VCS 仿真日志
- Verdi 导出的失败文本（不要波形文件）

可在内网脱敏，但正文仍留在研发网。写入时用单独的记忆文件，不要覆盖仓库自带的样例 `data/memory/verif_memory.jsonl`，也不要把该公司记忆文件带出内网。

```bash
cd /opt/verif-assistant
MEM=/opt/verif-data/c2-memory.jsonl   # 路径留在研发网
# 按实际日志路径替换
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file /path/to/vcs_compile.log --memory "$MEM"
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file /path/to/vcs_sim.log --memory "$MEM"
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file /path/to/verdi_failure.txt --memory "$MEM"

PYTHONPATH=src python3 -m ingest.cli --memory-similar \
  --from-file /path/to/vcs_sim.log --memory "$MEM"
```

也可以通过 MCP 工具 `memory_ingest_log` 和 `memory_search_similar` 做同一件事。

通过标准：

1. 解析成功，记忆条目带有合理的失败类别和指纹，以及 path:line 引用。重点核对现场是否出现 `Error-[CODE]`、`"file.sv", line N`、UVM `file.sv(123)`，以及现场 Verdi 导出模板的字段是否被正确收下。无法识别的格式应报错，不要悄悄当任意文本入库。
2. 同类召回：同一失败的仿真日志与 Verdi 导出应能互相召回，且带 path:line；编译失败不应成为仿真超时类的首选同类命中。
3. `pack_context` / 分步打包的记忆桶可以并入达到阈值的同类命中，但默认 20K 检索 / 32K 输入 / 64K 上限不变，也不把无关条目硬塞进包。
4. 若钩子与现场格式不符，在研发网内扩展 `src/ingest/logs.py` 的格式类，不改变写入路径、锁定预算，以及「只交接文本日志、拒绝原始波形」的方式。

验收记录只写：通过或不通过，以及需要改的钩子类型（例如 `Error-[CODE]` 未命中、Verdi 模板字段名不同）。不要把日志正文、内部模块名、寄存器名、信号名或测试名细节发到外网或开发群。群里只同步通过或失败。

### 4.4 本期不纳入验收

- 自动编写完整 testbench、跑回归、自动修 bug。
- 将 Verdi 原始波形送入模型。
- 以扩展 OpenTitan 更多 IP 作为公司对接的通过条件（可作为内部加码，不挡交付）。
- 辅助改 testbench（放到再下一阶段）。

### 4.5 已记录、不挡一期的优化项

- 部分 testplan 和专节仍进不了对应查询的首个 20K 检索包；跟进包可以另取，见 [pack-recall.md](pack-recall.md)。
- 个别题目的默认验证记忆中缺少对应专项记录（例如 I2C 验收第 3 题的 Controller NACK 结论；仓库里的 NACK 字样来自 stretch-timeout 样例日志）。
- 记忆检索的简单词干（stretch / stretching）已在 B2 完成，不再是未做项。

## 5. 建议验收顺序

1. 按第 2 节把制品拷入离线机，完成第 3.1–3.3 节和第 3.8 节配置检查，跑通 `python3 -m verif_mcp.smoke`。
2. 完成 4.1：在本地 qwen4-35b-A3B 上重跑同一套 OpenTitan I2C 三题，并证明本次运行没有外网请求。4.1 仍是一期收口的前置，必须先完成。此前 `qwen3.8-27b` 的结果不得结转。
3. 再完成 Deepseek 实装冒烟，以及网页规格书导入冒烟。模型指向本地 `qwen4-35b-A3B`。
4. 按 4.2 做公司项目对接：对象必须是一份裸拼超过 64K 的内部模块，同样证明本次运行没有外网请求。内部 RTL 的定位与作答在新模型上重跑。
5. 按 4.3 做 C2 现场校准（可与 4.2 并行）：在本地 `qwen4-35b-A3B` 上重跑。真实日志留在研发网，只回报通过或不通过，以及需要改的钩子类型。
6. 在本地 `qwen4-35b-A3B` 上重跑 RTL 评测。已冻结的 DSH 云端替身结果只作历史对照。这一步不提前于 4.1，也不代替 4.1。

接口和 key 只在与技术侧的私聊中配置，不要发在群里。公司代码不要传到外网，验收在研发网内做。

## 6. 模型切换核对清单

在把 harness 指到本地 `qwen4-35b-A3B` 之后、用它做 4.1 之前，在离线硬件上逐项核对。地址只用本机占位（例如 `http://127.0.0.1:8000/v1`）。不要把内网主机名、密钥或公司数据写进仓库或发到群里。

1. **分词器与 token 计数。** 用同一段打包文本，对比本仓库 `stats()` 的 token 数和该模型真实分词器的 token 数。两者不一致时，记下偏差，以模型真实分词器为准核对是否仍落在锁定预算内。不要靠改默认 32K 或 64K 上限来掩盖计数差。
2. **思考模式开关及其默认值。** 确认 thinking / reasoning 是否默认开启、如何关闭，以及开启时推理 token 是否占用输出。输出预留仍是 8K。思考挤掉答案正文的运行，不能记成通过。
3. **工具 / function-calling 格式，以及与 MCP 的兼容。** 确认本地模型发出的工具调用格式能被 Claude Code 或 Deepseek Harness 收下，并且 `pack_context` 等 MCP 工具仍按本仓库协议返回。MCP 服务本身仍然不调用模型。
4. **对话模板（chat template）。** 确认系统、用户、工具消息的模板与 harness 实际发送的格式一致，角色标记没有被吃掉或重复。
5. **离线硬件上的上下文与 prefill 延迟、显存占用。** 在默认 32K 输入上记录 prefill 延迟和显存；需要时再记 64K。这只是现场记录，不构成放宽预算的理由。官方 1M 上下文不改变默认或上限。

任一项未核对，不得把该次运行记成 4.1、4.2、C2 或 RTL 评测通过。

## 7. 计划中的对照实验（尚未运行）

本节只是计划，还没有跑，也不是已经通过的验收。目的是判断打包是否真的更准或更快。若打包并不更准，也不更快，就要重新评估本助手的价值，而不是先放宽预算。

本实验不是一期完成的门槛（一期完成以线 A 的 4.2 和 C2 为准，二者都要在研发网现场、在本地 qwen4-35b-A3B 上跑完）；实验结论只用于之后判断要不要调整打包路线和默认预算，除非 Alen 另有决定。

在同一套问题上对比四种做法：

| 做法 | 说明 |
| --- | --- |
| 不打包的原材料基线 | 把原材料直接塞进上下文，不做 `pack_context` |
| 打包 32K | 现有默认：约 20K 检索 / 6K 记忆 / 6K 系统与任务 |
| 打包 64K | 现有上限，按同一比例放大 |
| 打包 128K | 仅用于本实验，不是新的默认，也不是新的上限 |

指标：准确率、引用正确性、延迟。

若某模块的原材料超过 1M token，该模块的基线记为「放不下」（does not fit），不得截断后假装塞进上下文。打包组仍按各自预算裁剪，并照常带路径和行号引用。

在本实验有结论之前，默认输入保持 32K，上限保持 64K，输出预留保持 8K。官方 1M 上下文不改变默认或上限。跟进包仍然一次只送一个，绝不拼接。
