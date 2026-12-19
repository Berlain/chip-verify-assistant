# chip-verify-assistant

面向本地模型（`qwen4-35b-A3B`，MoE，名称所示约 3B 激活参数）的芯片设计—验证—调试闭环助手：用分层检索和验证记忆把规格书、RTL 和 testbench 压进有限上下文预算并带上引用，用确定性执行链（仿真判定、补丁白名单、限停、计账）约束模型在闭环里的工作。最终目标是先把设计—验证—调试闭环跑稳定，后端综合后置。

运行时只指向本地模型，不调用外部云端模型。公司环境离线：索引、打包、验证记忆和 MCP 工具都在本机完成，不访问外网，也不做云端 embedding。云端只用公开语料做接线与基线验证，结论不替代现场离线验收。

详细使用方法见 [docs/usage-guide.md](docs/usage-guide.md)。

## 当前进度

**方向 A（芯片调试闭环）已收口**，设计依据 [docs/debug-loop-design.md](docs/debug-loop-design.md)：

- 预算分档阶段 1–6：档位解析（`lookup` 32K / `locate` 64K / `debug` 128K）、配置层、MCP 暴露与稳定前缀组装、debug 失败日志桶、只观测计账、任务级状态与失败签名（见下文各节与 [docs/budget-tiers-design.md](docs/budget-tiers-design.md)）
- A1 仿真运行器 `simrun`：Verilator/Icarus/cocotb 统一接口、注册表限定 `case_id`/`test_id`、nonce 三方一致判定防伪造（见「仿真运行器」节）
- A2 注入 bug 题集：自写 counter/FIFO/UART 共 18 题，金版/变异版有效性门槛（见「注入 bug 题集」节）；云端公开语料闭环评测已跑通链路，但出现天花板效应，只证明链路通，不证明真实难度下的稳定性
- A5 停止执行：轮次/无进展/token/sim 上限由确定性判定函数在轮次边界判停，阈值在 `configs/budget.toml` 的 `[stop]` 段可配置，续跑只走人工 CLI、不进模型工具面
- M5 patch 原子性：每轮从干净基线加已接受 patch 栈重建，候选先校验重放，失败整轮丢弃，pass 后才入栈；opensim 原型线已迁移为 `i2c_lite` 注册 case，默认走 simrun 判定
- 企业兼容附录 [docs/debug-loop-design-appendix-vcs-traceweave.md](docs/debug-loop-design-appendix-vcs-traceweave.md)：VCS+Verdi 后端与 TraceWeave 证据代理接缝的设计契约（方向可兼容，执行器与信任边界需重写/新建）；落地依赖现场参数，尚未实现

**方向 B（设计生成）推进中**，设计依据 [docs/design-gen-design.md](docs/design-gen-design.md)：

- B1 生成管线骨架已落地：规格格式与完整性校验、产物正向白名单、门禁链（路径白名单 → 危险构造扫描 → 接口对齐 → lint → Yosys 综合 → simrun 判定）、MCP 工具 `gen_spec_check` / `gen_gate` / `gen_register`（判定 TB 来源必填，生成 TB 禁止注册为判定，降级判定不计通过率）；示例见 `specs/counter_v1.md` 与 `gen/counter_v1/`
- B2 生成基线已测：正式门禁口径 0/6，失败来自门禁误报与运行超时而非已观测生成行为（scan 误报已修）
- B3 生成加调试闭环推进中，设计依据 [docs/design-gen-b3-design.md](docs/design-gen-b3-design.md)：B3a 状态机接线与失败分类、B3b 策略草图/证据效用/外层重规划、B3c 步级预算与心跳已落地；B3d 评测题集（12 题三层难度、金 TB、变异 campaign）与预注册协议已冻结于 `eval/b3/`，正式评测 B3e 未运行；B4 再做外部基准抽样对照

**基础设施**：本地 MCP stdio 服务共 18 个工具（见「接入 Claude Code / DeepSeek Harness」节）；CI 在 push 到 main 与 PR 时运行 22 个测试模块加 MCP smoke（含 opensim/simrun 真工具测试，CI 内安装 Verilator/Icarus/cocotb）。

**尚未完成**：现场真实项目离线验证（真实规格/RTL 索引、真实失败日志、本地 qwen 加 vLLM 并发、约两周计账后校准阈值）仍待现场数据；OpenTitan I2C 三题的历史记录见 [docs/acceptance-i2c.md](docs/acceptance-i2c.md)，那是历史打包直出和 qwen3.8-27b 联网评测，不是本地 qwen4-35b-A3B 的通过结论，仍须在新模型上重跑。

## 导入索引

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli data/opentitan/hw/ip/i2c \
  --out data/index/i2c_chunks.jsonl \
  --query "target clock stretching" --k 8
```

验收语料使用 [OpenTitan](https://github.com/lowRISC/opentitan) 的 I2C IP（文档、RTL、DV 在一起）。请自行克隆到 `data/opentitan/`，该目录不会进入本仓库。

本地 HTML / HTM 规格目录的编码探测、目录页处理和行号约定见 [docs/html-ingest.md](docs/html-ingest.md)。仓库合成样例在 `data/samples/html/`；导入时请写到单独的索引文件，不要覆盖 `data/index/i2c_chunks.jsonl`。

## 按预算打包检索

默认输入预算 32K tokens，按约 20K 检索材料 / 6K 验证记忆 / 6K 系统与任务说明划分。`--budget 64000` 会按同一比例放大三个桶（也可用 `--retrieved-budget` 等单独覆盖）。上限 64K。另有 8K 留给模型输出，打包器不会占用。`qwen4-35b-A3B` 的官方上下文是 1M token，这不改变默认 32K，也不改变 64K 上限。不要把材料填进这 1M。分步跟进包一次只送一个，绝不拼接。

预算分档（见 `docs/budget-tiers-design.md`）：`lookup` 32K 为默认档，`locate` 64K，`debug` 128K（唯一可突破裸 `--budget` 64K 上限的档位，须显式 `--tier debug`；任何配置下单请求输入硬顶 128K）。配置优先级：代码默认 < `configs/budget.toml`（只含 `default_tier` / `max_tier`，不暴露分桶比例）< 环境变量 `VERIF_BUDGET_TIER` / `VERIF_BUDGET_MAX_TIER` < CLI `--tier`。申请档位超过 `max_tier` 时降档执行并在 summary 标注 `tier_capped`，不中断任务；非法档位名或配置文件字段会直接报错。无任何配置时行为与分档前完全一致。`debug` 档含 32K 失败日志桶：CLI 用 `--pack --tier debug --log-file <日志路径>`（可重复，`--log-item-id` 可引用验证记忆条目），MCP `pack_context` 用 `log_file`/`log_text`/`log_item_ids`；日志经与 `memory_ingest_log` 相同的解析/分类结构化后进桶，带 `path:start-end` 引用，超桶按重要性截断并在 summary 标 `log_truncated` 与丢弃清单，不静默丢弃。原始波形（FSDB/VPD/VCD）永不进桶。非 debug 档传日志会明确报错；debug 无日志时桶为空并如实报告。组装顺序：系统提示 → 验证记忆 → 检索 → 失败日志 → 用户问题。 用量观测（阶段 5，只观测不限流）：每次打包向 `data/accounting/pack_usage.jsonl` 追加一条计账记录（时间、入口、申请/实际档位、`tier_capped`/`budget_clamped`、各桶预算与实际用量、日志截断标记；只含计数与标记，不含问题/日志/记忆原文），默认开启，`VERIF_ACCOUNTING=off` 或 CLI `--no-accounting` 关闭，`VERIF_ACCOUNTING_PATH` 改路径；计账写失败只在 summary 标 `accounting_warning`，不让打包失败。观测约两周后用 `python -m ingest.cli --accounting-report` 看各档占比、token 总量/均值/峰值、封顶/钳制次数、日志截断率与按天汇总，再结合 vLLM 侧 running/waiting、KV cache 使用率、TTFT 分位数、prefix cache 命中率（同一时间窗对齐）决定是否给 debug 档设并发上限；本仓库不实现限流器。 任务级计账、状态与限停（阶段 6 + A5）：长程任务用 `task_create`（MCP）或 `--task-create --task-goal ...`（CLI）建状态文件 `data/tasks/<task_id>.json`（不进版本管理；目标、档位、已试/被否决方案及原因、当前失败签名、下一步、轮次与 token 用量、验证记忆引用）。打包传 `task_id`（CLI `--task-id` 或 `--task-state data/tasks/<id>.json`）即把有界任务摘要（不超过指令桶 1/3，保留全部否决原因）放进指令桶并把本轮计入任务；轮次/总量/无进展与参考值（debug 20 轮、locate 10 轮、同失败签名连续 3 轮、总 token 2M、sim 连续 timeout 3 次）比较并标 `over_round_budget`/`over_token_budget`/`no_progress`；**限停默认开启**：确定性判定函数 `evaluate_stop` 在轮次边界判停（MCP `task_check_stop`/CLI `--task-check-stop`，exit 3 为停），pack/sim 对已停任务返回 `budget_exhausted`（含原因与停止摘要：目标/已试/否决/当前签名/续跑记录/下一步，标未解决不冒充结论）。阈值在 `configs/budget.toml` 的 `[stop]` 段可调（改阈值不改代码），`VERIF_STOP_ENABLED=off` 或 `[stop] enabled=false` 回到阶段 6 只计账供现场校准期使用，校准前不收紧。总 token 判定读任务状态里的 harness 总账（M1；harness 用 CLI `--task-harness-total` 写累计值），pack 计账 JSONL 只作审计。续跑不进模型工具面：无 MCP 续跑工具、SKILL 工具清单不含它，只能人工 CLI `--task-resume --resume-by <人> --resume-reason <因> --grant-rounds/--grant-tokens/--grant-no-progress-rounds/--grant-sim-timeouts N` 显式加额度，发起者/次数/原因进状态与停止摘要，且不重置同签名计数。每轮结果经 harness 带外回写（CLI `--task-update --result fail --failure-tool ... --key-error ...`）以结构化增量回写，模型不直接改状态文件；任务完成（`status=done`）后 harness/CLI 归档把摘要作为带引用的 `conclusion` 归档进验证记忆，状态文件可清理。`tried`/`rejected` 增量接受对象、对象数组、纯文本或其 JSON 字符串形式（服务端容错解析，坏 JSON 明确报错点名字段；旧状态文件里的文本形式读取时兼容转换）。归档时对结论做确定性主张抽查（引用路径/行号在索引中存在、主张标识符与引用行重叠、缺失类主张与引用行矛盾），结果以 `claim_check` 写入归档条目与任务状态，警告只标 `claim_unverified` 不阻断归档，无索引时标 `unchecked`；引用存在不等于主张成立，归档前须人工抽查主张对原文。记忆三层分工：harness 管通用层（会话/项目约定/偏好），自建验证记忆管领域层（带引用的结论/失败/工具结果，MCP 为唯一入口，不从 harness 自动记忆取领域材料），任务状态管单任务层；三层不互相复制，原始波形与完整日志原文三层都不存。

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli \
  --pack data/index/i2c_chunks.jsonl \
  --query "target clock stretching" \
  --budget 32000
```

若 `data/memory/verif_memory.jsonl` 存在，打包时会自动把相关记忆填进 6K 记忆桶；也可用 `--memory PATH` 指定，或 `--no-memory` 跳过。`--k` 在打包模式下表示检索候选条数（默认 128）。`--pack-out packed.json` 可写出带全文的打包结果。一次 20K 包因词面匹配弱而漏掉相关切片时，可加 `--stepwise`：首包保持不变，从已有引用推导跟进查询，再按同样的每包预算取证。说明见 [docs/pack-recall.md](docs/pack-recall.md)。

## 验证记忆

记忆只保存三类带引用的文本条目：已确认结论（`conclusion`）、失败用例（`failing_case`）、工具检查结果（`tool_result`，例如 VCS 编译/仿真日志，或 Verdi 导出的文本失败说明）。原始波形（FSDB / VPD / VCD 等）会被拒绝，不会写入记忆，也不会送进模型。

默认存储文件是 `data/memory/verif_memory.jsonl`。

写入一条结论：

```bash
PYTHONPATH=src python3 -m ingest.cli --memory-write \
  --memory-type conclusion \
  --title "Target stretches SCL in three documented cases" \
  --text "A target pauses a transaction by holding SCL low. ..." \
  --path doc/theory_of_operation.md \
  --start-line 185 --end-line 191 \
  --tags "target,clock-stretching" \
  --symbols "SCL,acq_stretch"
```

从纯文本日志写入工具结果（不要传入波形文件）：

```bash
PYTHONPATH=src python3 -m ingest.cli --memory-write \
  --memory-type tool_result \
  --from-file data/memory/samples/sim/i2c_target_stretch_timeout.log \
  --title "VCS sim log: i2c_target_stretch_timeout" \
  --tags "vcs,sim"
```

解析 VCS 编译/仿真日志或 Verdi 导出的失败文本，并写入带引用的 `tool_result`（推荐走这条，以便下次打包能召回）：

```bash
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file data/memory/samples/sim/i2c_target_stretch_timeout.log \
  --memory data/memory/samples/c1_fixture_memory.jsonl
```

完整命令、打包召回验证和格式假设见 [docs/log-ingest.md](docs/log-ingest.md)。

检索、列出，以及写入带标注的 OpenTitan I2C 示例条目：

```bash
PYTHONPATH=src python3 -m ingest.cli --memory-search --query "target clock stretching" --k 8
PYTHONPATH=src python3 -m ingest.cli --memory-list
PYTHONPATH=src python3 -m ingest.cli --memory-seed-samples
```

## 接入 Claude Code / DeepSeek Harness（本地 MCP）

本仓库提供一个 **stdio MCP 服务**（标准库实现，无需安装 MCP SDK，也不访问外网）。共 18 个工具：检索打包 `search_chunks`、`pack_context`、`pack_context_stepwise`、`get_budget`；验证记忆 `memory_search` / `memory_write` / `memory_list` / `memory_ingest_log` / `memory_search_similar`；任务状态与限停 `task_create` / `task_get` / `task_list` / `task_check_stop`（`task_update` / `task_archive` / `task_resume` 不进模型工具面，harness/CLI 带外执行，B3a H9）；仿真运行器 `sim_doctor` / `sim_run`（调试闭环 A1，见下）；设计生成 `gen_spec_check` / `gen_gate` / `gen_register`（方向 B B1，见 [docs/design-gen-design.md](docs/design-gen-design.md) 第 3 节）。续跑（resume）故意不在工具面内，只能人工 CLI 执行。服务本身 **不会** 调用 Claude、DeepSeek 或任何云端模型；在公司离线环境里，由 harness 把打包上下文发给本地 qwen4-35b-A3B。

启动：

```bash
cd /path/to/verif-assistant
./scripts/verif-mcp
# 或：PYTHONPATH=src python3 -m verif_mcp
```

Claude Code 可直接使用仓库根目录的 `.mcp.json`。若工作目录不是本仓库，请把 `args` 换成 `scripts/verif-mcp` 的绝对路径。Claude Desktop 示例见 `configs/mcp/claude_desktop_config.snippet.json`。

DeepSeek Harness 不要直接注册 `scripts/verif-mcp`：当前 DSH 客户端使用换行分隔的 JSON，而该服务仍是 Content-Length。请改用 `scripts/dsh-mcp-ndjson-bridge.py`。安装、注册和一次 `pack_context` 实呼见 [docs/dsh-deploy.md](docs/dsh-deploy.md)；样例是 `configs/mcp/deepseek-harness.mcp.json` 与 `configs/mcp/deepseek-harness.cordis.patch.yml`。Claude Code 和根目录 `.mcp.json` 仍直接调用 `scripts/verif-mcp`。

Harness 侧的模型地址应指向本地 Qwen，例如：

```bash
export QWEN_BASE_URL=http://127.0.0.1:8000/v1
export QWEN_MODEL=qwen4-35b-A3B
```

更完整的说明、工具列表和注意事项见 [docs/mcp.md](docs/mcp.md)。调用 `pack_context` 并组装送给模型的消息，见 [.agents/skills/verif-assistant/SKILL.md](.agents/skills/verif-assistant/SKILL.md)。

本地冒烟测试（不启动 Claude Code / DeepSeek，也不调用模型）：

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m verif_mcp.smoke
```

## 仿真运行器（调试闭环 A1）

`sim_run`（MCP）/ `--sim-run`（CLI）跑 `configs/regress.toml` 里注册的仿真用例：调用方只能选 `case_id`/`test_id`，工具（Verilator/Icarus/cocotb）、top、源码、test 入口与 defines 全部来自注册表，未注册 id 直接拒绝，原始 top/defines 不接受。每次运行把源码复制进隔离工作目录 `data/simrun/`（不进版本管理），原树只读；超时杀进程组，日志有大小上限，工具缺失明确报 `tool_missing` 不降级。判定防伪造：pass/fail 标记由 harness 注入的 wrapper 在 final 阶段带 per-run nonce 产生，源码预扫描拒绝标记串与白名单外 system task；退出码、scoreboard 文件、nonce 标记三方一致才判 pass，不一致标 `error`。testbench 契约：top 模块暴露 `integer simrun_checks` / `integer simrun_errors` 并在结束时 `$finish`（样例 `examples/simrun/counter/`，三工具冒烟用例已注册）。传 `task_id` 时先判任务级限停、再预扣单轮 sim 上限（注册表 `[limits]` 优先，未设时用 `[stop]` 默认 `sim_runs_per_round=8`/`sim_seconds_total=1800`/`tool_calls_per_round=64`），超限或已停返回 `budget_exhausted`（含停止摘要），且只写 sim 计数不写轮次（轮次归 harness 循环）。设计依据见 [docs/debug-loop-design.md](docs/debug-loop-design.md) 第 3、5 节；限停判定全套（A5）与 patch 栈原子性（M5，`src/simrun/patchstack.py`：候选在一次性 overlay 校验/重放，失败整轮丢弃不进栈，pass 后入栈留档）已实现。

```bash
PYTHONPATH=src python3 -m ingest.cli --sim-doctor
PYTHONPATH=src python3 -m ingest.cli --sim-run --case counter --test icarus_smoke
```

## 注入 bug 题集（调试闭环 A2）

`questions/` 是自写小模块题集：`prog_counter` / `sync_fifo` / `uart` 三模块 × 6 题 = 18 题（L1/L2/L3 各 6），每题对金 RTL 做单点变异，变异后 RTL 只在评测工作副本生成。模型可见材料只有规格短文、（变异后）RTL 工作副本、testbench 与按 `log_policy` 处理的日志（L2/L3 强制 sanitized）；`questions/manifest.toml` 与 `questions/mutations.toml` 是评测侧文件，绝不打包/索引/展示给被评测模型。有效性门槛：金版必 pass、变异版必 fail 且两次失败签名一致，一键校验 `PYTHONPATH=src python3 -m simrun.questions --validate`。金版 smoke 已注册进 `configs/regress.toml`。加题方法见 [questions/README.md](questions/README.md)。云端已用 dsh 加云端 qwen 跑过闭环评测（自写集与外部行为变异抽样均全修复），但两轮都出现天花板效应，且协议有放宽项，满分不与基准原始成绩可比，只证明执行链跑通；真实难度下的修复率须靠现场真实项目验证。

## 离线部署与验收

公司离线环境的部署步骤、网络隔离要求和分层验收标准见 [docs/offline-deploy.md](docs/offline-deploy.md)。一期核心仍须先在本地 qwen4-35b-A3B 上重跑 OpenTitan I2C 三题（4.1）；线 A 的 4.2、C2 和 RTL 评测也要在该模型上重跑。此前 qwen3.8-27b 的结果，包括已冻结的 DSH 云端替身，只作历史对照，不得结转。联网评测不能代替离线验收。

后续开发计划（当前状态，以及线 A、C2 现场校准和 B4）见 [docs/dev-plan.md](docs/dev-plan.md)。C2 在研发网现场做，真实日志正文不带出内网。B1/B2 的打包前后对比、三题重跑命令和 NACK 记忆写入见 [docs/pack-recall.md](docs/pack-recall.md)。HTML 规格导入说明见 [docs/html-ingest.md](docs/html-ingest.md)。

## 开源仿真原型

开源仿真原型（Verilator、合成 I2C-like 小 DUT 上的自动 TB / 回归 / 播种修 bug / 波形文本）见 [docs/opensim.md](docs/opensim.md)。四个金测试已注册为 `i2c_lite` case（`configs/regress.toml`），默认经 simrun 运行，走 nonce 三方判定与计账；旧 `closed-loop` 命令已冻结并带弃用警告。历史云端 `qwen3.8-27b` 替身结果不得结转：不是离线本地 Qwen 验收，也不是 VCS/Verdi 兼容证明。

## 方向 B：设计生成（B1）

规格到 RTL + TB + 断言的生成管线骨架已落地，设计与安全契约见 [docs/design-gen-design.md](docs/design-gen-design.md)。要点：规格用 Markdown 加机器头，接口表为唯一接口真相；生成产物走正向白名单与行数上限；门禁链顺序为路径白名单 → 危险构造扫描 → 接口对齐（Yosys 端口 JSON）→ Verilator lint → Yosys 综合 → simrun 判定，每步工具隔离、独立超时；判定 TB 与生成 TB 分离，`gen_register` 必须声明 `verdict_source`，生成 TB 注册为判定会被硬拒绝，无金 TB 的降级判定不计通过率。MCP 工具 `gen_spec_check` / `gen_gate` / `gen_register` 只做确定性动作，不调用模型。示例规格与产物见 `specs/counter_v1.md`、`gen/counter_v1/`，金 TB 注册见 `configs/verdict_tbs.toml`。生成质量基线（B2）尚未测出，不要把管线跑通当作生成可靠。

## CI 与本地验证规则

CI（`.github/workflows/ci.yml`）在 push 到 main 与 PR 时运行 22 个测试模块加 MCP smoke，含 opensim/simrun 真工具测试（CI 内 apt 安装 Verilator/Icarus，pip 安装 cocotb 与 beautifulsoup4）。

提交前本地验证是硬门槛：相关测试模块必须先在本地真跑 pass，涉及仿真的改动先确认工具可用（`--sim-doctor` 三工具 available）并真跑相关仿真，未验证不提交，避免返工。本地需要 Verilator 5.x、Icarus Verilog、Yosys 与 cocotb。

## 一期验收（OpenTitan I2C）

三项验收任务（目标 clock stretching、控制器 FSM 与 `cio_scl_i`、Controller NACK handling）的打包统计、带引用的规格/代码结论和下一步验证建议，见 [docs/acceptance-i2c.md](docs/acceptance-i2c.md)。那份记录撰写时只使用默认 32K 预算下 `pack_context` 的结果；其中的模型结果是历史 qwen3.8-27b 联网评测，本地 qwen3.8-27b 当时未运行，不会假装由那个模型作答。这些历史 27B 结果不得结转为本地 qwen4-35b-A3B 的通过。

## License

本项目以 Apache License 2.0 授权，全文见 [LICENSE](LICENSE)。第三方内容的归属见 [NOTICE](NOTICE)。

