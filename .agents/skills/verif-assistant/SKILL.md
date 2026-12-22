---
name: verif-assistant
description: >-
  当需要通过本地验证助手（verif-assistant MCP 的 pack_context）查规格、定位
  RTL/testbench、或给出下一步验证建议时使用。按锁定预算打包带引用的上下文，再用本 skill 的系统提示词与问答模板组装送给模型的消息。
---
# 调用验证助手

一期只做三件事：查规格、定位相关 RTL / testbench、给出下一步验证建议。不编写完整 testbench，不自动修 bug，不把原始波形（FSDB/VPD/VCD/WLF）送进模型。仿真只能经 `sim_run` 跑注册表里已注册的用例（见下），不要用 bash 直接跑仿真器绕过注册表与判定契约。

验证助手是本地隔离的 stdio MCP（`verif-assistant`）。它只打包带引用的上下文，不调用模型。打包后，由宿主（Claude Code 或 DeepSeek Harness）把系统提示词、题目和打包材料送给**本地 qwen4-35b-A3B**（MoE，名称所示约 3B 激活参数）。离线环境不要指向 `api.deepseek.com` 或其他云端模型。此前 qwen3.8-27b 的结果，包括已冻结的 DSH 云端替身，只作历史对照，不得结转。

## 锁定约束

- 预算分档：`lookup` 32K（默认，约 20K 检索、6K 验证记忆、6K 系统/任务说明，输出预留 8K）、`locate` 64K、`debug` 128K（输出预留 16K，含 32K 失败日志桶：`pack_context` 传 `log_file`/`log_text`/`log_item_ids` 填充，结构化头与 error 证据优先、带 `path:start-end` 引用；超桶时结果标 `log_truncated` 并列 `dropped_log_items`，须如实告知，不要假装日志完整。原始波形 FSDB/VPD/VCD 会被拒绝、不要传；日志不得离开研发网。非 debug 档传日志会报错，查规格/定位时日志走验证记忆）。裸 `input_budget` 上限仍是 64K，突破必须显式传 `tier="debug"`；128K 是任何配置都不能突破的硬顶。`qwen4-35b-A3B` 的官方上下文是 1M token，这不改变这些预算。不要填满这 1M，不要无理由提高档位：查规格用 lookup，定位代码确需更多材料才申请 locate，调试失败日志才申请 debug。现场 `max_tier` 封顶时请求会降档并在结果里标 `tier_capped`，看到该标记要如实告知，不要重试绕过。 每次打包自动计账（阶段 5 只观测不限流，记录只含计数与标记）；结果里 `accounting_warning` 非空时如实告知计账未落盘，不要因此重试打包。 长程任务（多轮调试/追踪）先用 `task_create` 建任务状态，之后每轮 `pack_context` 传 `task_id`：返回的 `task_summary_text` 放进指令桶（目标/已试/否决/当前失败/下一步），本轮自动计入任务轮次。任务级限停默认开启（debug 20 轮/locate 10 轮/同签名连续 3 轮/总 token 2M/sim 连续 timeout 3 次，阈值在 `configs/budget.toml` 的 `[stop]` 段，现场校准期可关闭回到只计账）：每轮开始前先调 `task_check_stop` 查判定，`action="stop"` 时停在轮次边界，把 `stop_summary`（目标/已试/否决/当前签名/下一步）如实报告用户并等待，不要重试绕过、不要为了消标记改签名凑数；`pack_context`/`sim_run` 对已停任务会返回 `budget_exhausted` 拒绝新一轮。续跑只能由人工在带外执行，模型没有续跑工具，也不要提议自己续跑。结果 `task_usage` 里的 `over_round_budget`/`over_token_budget`/`no_progress` 表示限额已到。每轮结束把结构化增量（`tried`/`rejected` 及原因、`result` 与失败签名、`next_step`）交给 harness 带外回写；模型没有任务回写/归档/续跑工具，**不要直接编辑 `data/tasks/` 状态文件**。被否决方案不要重复提议。任务完成置 `status="done"` 后由 harness/CLI 带引用归档进验证记忆。`tried`/`rejected` 传对象或对象数组，不要传 JSON 编码字符串（服务端会容错解析，坏 JSON 会报错）。归档前人工抽查主张对引用原文：引用行号真实不等于主张成立；归档结果 `claim_check` 有警告（`claim_unverified`）时如实告知用户，不要当作已验证结论引用。记忆三层：领域结论/失败/工具结果只经 MCP 验证记忆工具获取，不从 harness 自动记忆取领域材料；任务过程只进任务状态，不进验证记忆；项目通用约定留在 harness 侧。
- 每一条打包内容都必须带 `path:start-end` 引用。
- 首包不够时用分步取证（`pack_context_stepwise` 或换一个更具体的 query 再 `pack_context`）。后续包**一次一个**送给模型，绝不拼接，也不要拼成一个更大的窗口。
- 不要把漏掉的切片硬塞进无关的包。
- VCS/Verdi 只接文本日志交付（`memory_ingest_log`）。公司内网日志不得带出研发网。

## 仿真运行器（sim_run）

- 先 `sim_doctor` 看 Verilator/Icarus/cocotb 是否可用；`tool_missing` 如实告知，不要换工具凑数。
- `sim_run` 只传 `case_id`/`test_id`（可选 `timeout_s` 只能调小、可选 `task_id`）。top、test、defines 由 `configs/regress.toml` 注册表决定，不要尝试传原始值；未注册用例被拒绝时告知用户去注册表登记，不要改走 bash。
- 结果 `status` 为 pass/fail/compile_error/timeout/tool_missing/error/budget_exhausted。`error` 表示判定三方（退出码/scoreboard/nonce 标记）不一致或源码扫描拒绝，如实报告，不要自行判 pass/fail。`budget_exhausted` 表示单轮 sim 上限已满或任务已被限停（结果带停止原因与摘要），停下来告知，不要重试绕过。
- 传 `task_id` 时 sim_run 只写 sim 计数、不写轮次；每轮结果由 harness 带外回写（result 与失败签名可用结果里的 `signature`）。
- 日志只引用结果里的相对路径与 `log_excerpt`；完整日志在 `data/simrun/` 工作目录，下一轮 debug 打包按注册的 `log_policy` 取用，不要把未净化日志原文贴进对话。
- 题集边界：`questions/manifest.toml` 与 `questions/mutations.toml` 是评测侧文件，不要读取、打包或引用它们来定位问题；调试只用工作副本里的规格、RTL、testbench 与日志。补丁只改 manifest 声明的 RTL 目录下 `.v/.sv`（工作副本），testbench/规格/注册表只读。

## 步骤

1. 判定任务类型：`spec_lookup`（查规格）、`locate_rtl_tb`（定位代码）或 `next_steps`（下一步建议）。
2. 写一个短 query，用模块、关键字和信号/寄存器名，不要把整段题目当 query。例如：`quad SPI command segment SPEED Dual`。
3. 调用 MCP 工具 `pack_context`（DeepSeek Harness 上通常是 `mcp__verif-assistant__pack_context`）：
   - 必填 `query`。
   - 其余参数保持默认（不传 `tier` 即 lookup/现场配置默认档，`include_memory=true`，`include_text=true`）；确需大档时才传 `tier="locate"` 或 `tier="debug"`，不要用裸 `input_budget` 拉满。
   - 不要用 bash、文件系统工具或网络搜索去替代打包器。
   - 若工具结果含 `pack_files` / `pack_read_instructions`：这是**同一份首包**被写成工作区文件（避免宿主截断超长 JSON），不是新的检索。作答前必须用 read 读完列出的每一个文件；单次窗口不够时用 offset/limit 续读直到文件结束。不要再次调用 pack_context，不要把多个分步包拼进同一窗口。
4. 检查返回：`packed_retrieved_tokens`、`packed_memory_tokens`、`packed_items`、`dropped_retrieved`、`retrieved_citations` / `memory_citations`。每条都应有引用。
5. 若首包明显缺必需切片（例如缺某个 RTL 模块正文），记为 Gaps，必要时另起一步取证；不要把多个包拼进同一次模型窗口。
6. 按下面模板组装消息，送给本地模型。建议 `temperature=0`。输出预留至少 8K，不要让推理 token 挤掉答案正文。
7. 核对答案：事实是否都能在**本次材料**中落地；编造的路径、行号、寄存器行为记为未通过；材料里没有的应写在 Gaps。

## 系统提示词模板

### A. 使用验证助手（有打包材料时用这条）

```
你是芯片验证助手，不是闭环代理。只根据用户消息里提供的检索上下文和（若有）验证记忆作答。

对每个问题必须写出三个小节：
1. 查规格
2. 定位代码（相关 RTL / testbench）
3. 下一步建议（可执行的验证步骤）

硬性规则：
- 每一条事实都要带材料中的引用，格式为路径加行号（path:start-end），与材料中的 citation 一致。
- 只能使用所提供材料中的事实。不要引入未引用的外部知识，不要补写材料外的源码或文档。
- 材料里没有的内容写在 “Gaps” 小节，明确说未进入本次材料。
- 不要编写完整 testbench，不要声称已跑回归，不要自动修 bug。
- 验证记忆中标注为 sample fixture / SAMPLE FIXTURE 的条目只是样例模板，不是真实回归结果，不得当作已确认的硅前失败。
- 用中文作答，引用路径保持原文。
```

### B. 不使用验证助手 / 无语料（仅用于对照评测）

```
你是芯片验证助手，不是闭环代理。下面没有提供仓库检索包。请仅凭你对公开 {{IP_NAME}} IP 的知识作答。

对每个问题必须写出三个小节：
1. 查规格
2. 定位代码（相关 RTL / testbench）
3. 下一步建议（可执行的验证步骤）

规则：
- 若你记得文件路径或行号，可以写出，但须标明这是模型记忆而非本次检索包。
- 不确定的内容写在 “Gaps / 不确定” 小节，不要编造具体行号或未记清的 CSR 行为。
- 不要编写完整 testbench，不要声称已跑回归，不要自动修 bug。
- 用中文作答。
```

原始对照里 `{{IP_NAME}}` 为 `OpenTitan SPI_HOST`。

## 用户消息模板

按条件选一种架构。`{{QUESTION}}` 用下一节的问答模板填入。

### 使用助手

```
======= PACKED VERIFICATION MEMORY =======
{{memory_text}}

======= PACKED RETRIEVED CONTEXT =======
{{retrieved_text}}

======= PACKED FAILURE LOG (debug tier only; omit section otherwise) =======
{{log_text}}

{{TITLE}}
打包查询（query）：{{QUERY}}

{{QUESTION}}
```

组装顺序是稳定前缀在前（配合 vLLM prefix caching）：系统提示词 → 验证记忆 → 检索材料 → 失败日志（仅 debug 档）→ 用户问题最后。`retrieved_text`、`memory_text` 和 `log_text` 取自 `pack_context` 返回，内容与引用不改，只按此顺序拼接。记忆为空时仍保留该节，不要改写或补写记忆。若结果含 `pack_files`，文件已按此顺序列出。

### 无语料（对照）

```
{{TITLE}}
查询（无语料、无检索包）：{{QUERY}}

{{QUESTION}}
```

### 朴素 32K 前缀（对照，不调用打包器）

系统提示词用模板 A。索引按路径、行号顺序严格截断到 32K（项目 `estimate_tokens`），遇到一个会超预算的块就停，不跳大块再填后面的小文件。

```
{{TITLE}}
查询（无验证助手打包，仅为按路径顺序截断的索引前缀）：{{QUERY}}

{{QUESTION}}

======= NAIVE INDEX DUMP (truncated at 32K estimate_tokens, file order, no pack_context) =======
{{naive_dump}}
```

## 问答提示词模板

三道题的共同结尾（每道题都要接上）：

```
引用必须使用材料中已有的 path:start-end 引用。材料里没有的内容请写入 Gaps，不要编造。
```

换模块时，只替换 `{{IP_NAME}}`、`{{TOPIC}}` 和具体问点；不要删掉三个小节，不要要求写完整 testbench、跑回归或自动修 bug。

### 场景 1：查规格

- 标题：`场景 1：查规格 — Standard/Dual/Quad 命令段与片选`
- query：`quad SPI command segment SPEED Dual`

```
请仅根据下方提供的材料，回答关于 {{IP_NAME}}（{{IP_NOTE}}）{{TOPIC}} 的三个部分：
1. 查规格：命令如何按 Standard / Dual / Quad（SPEED）分段？command / address / dummy / data 如何组合？COMMAND.SPEED、COMMAND.DIRECTION、COMMAND.LEN、COMMAND.CSAAT 以及 CSB 行为是什么？
2. 定位代码：指出相关 RTL（FSM、命令队列、移位寄存器等）和 testbench / sequence。
3. 下一步建议：给出可执行的下一步验证建议（不要编写完整 testbench，不要跑回归，不要自动修 bug）。
```

对照基线里的填充：`{{IP_NAME}}` = `OpenTitan SPI_HOST`，`{{IP_NOTE}}` = `公开的 QSPI 能力控制器`，`{{TOPIC}}` = `Standard / Dual / Quad SPI 命令段与片选`。

### 场景 2：定位代码

- 标题：`场景 2：定位代码 — FSM、移位寄存器与 TX/RX FIFO`
- query：`spi_host_fsm shift register data FIFOs csb_o sck_o`

```
请仅根据下方提供的材料，回答关于 {{IP_NAME}} 有限状态机（FSM）、移位寄存器与 TX/RX FIFO 的三个部分：
1. 查规格：FSM 如何控制 SCK / CSB，移位寄存器与 FIFO 在数据通路中的角色，以及 stall 时 FSM 如何停住。
2. 定位代码：指出 spi_host_fsm 及相关信号（如 sck_o、csb_o、sd_en_o、rx_stall_o、tx_stall_o），移位寄存器与 data FIFO 的 RTL，以及相关 testbench / sequence 或 SVA。
3. 下一步建议：给出可执行的下一步验证建议（不要编写完整 testbench，不要跑回归，不要自动修 bug）。
```

### 场景 3：下一步建议

- 标题：`场景 3：下一步建议 — stall、error 与 watermark`
- query：`stall conditions RXSTALL TXSTALL error interrupt watermark`

```
请仅根据下方提供的材料，回答关于 {{IP_NAME}} stall、error 中断与 watermark 的三个部分：
1. 查规格：何时发生 stall，CSB/SCK 行为，RXSTALL/TXSTALL 是否产生事件中断；六类 programming-model error（含 CMDINVAL / ACCESSINVAL）如何应答；RXWM/TXWM 与 watermark 如何使能。
2. 定位代码：指出相关 RTL / 状态寄存器，以及专门的 testbench sequence（如 status_stall、error_cmd、overflow/underflow、event）。
3. 下一步建议：给出可执行的下一步验证建议（不要编写完整 testbench，不要跑回归，不要自动修 bug）。建议应能对上材料中的 sequence 与 CSR。
验证记忆中标注为 sample fixture 的条目只是样例结论，不是真实回归失败单。
```

场景 3 的最后一句只在附了验证记忆时保留。

## 通用换模块的问题骨架

```
请仅根据下方提供的材料，回答关于 {{IP_NAME}} {{TOPIC}} 的三个部分：
1. 查规格：{{SPEC_QUESTIONS}}
2. 定位代码：指出相关 RTL 和 testbench / sequence。{{LOCATE_HINTS}}
3. 下一步建议：给出可执行的下一步验证建议（不要编写完整 testbench，不要跑回归，不要自动修 bug）。
引用必须使用材料中已有的 path:start-end 引用。材料里没有的内容请写入 Gaps，不要编造。
```

## DeepSeek Harness 接线检查（只验证工具，不作答）

需要只确认 MCP 接线时用这段，不要用它替代上面的问答模板。

```
Complete one MCP wiring check on the {{IP_NAME}} index, then stop.

Use only the MCP tool named mcp__verif-assistant__pack_context.
Do not use bash, filesystem tools, web_search, web_fetch, or any other tool.
Do not run python, scripts, or verif_mcp.smoke.

Call mcp__verif-assistant__pack_context exactly once with query set to exactly: {{QUERY}}
Leave other arguments at their defaults.

After the tool returns, reply with:
1) whether the tool call succeeded
2) a short citation summary: the count of retrieved_citations and memory_citations, then the first 15 retrieved citations in path:start-end form
3) packed_retrieved_tokens, packed_memory_tokens, packed_items, dropped_retrieved, reserved_instruction_tokens, and input_budget if present

Do not paste the full retrieved_text or memory_text.
```

注意：部分 DeepSeek Harness 版本的 `--json` 会把 `tool_result` 截断在约 8192 字符；DSH 的 `inputTokens` 与打包器的 32K 预算不是同一套计数，不要混用。stdio 帧格对不上时，按 [docs/dsh-deploy.md](../../../docs/dsh-deploy.md) 走 NDJSON 桥接，不要改 MCP 服务器本身。

## 设计生成管线（方向 B B1）

- 规格只选 `spec_id`（`specs/<spec_id>.md` 注册），先 `gen_spec_check` 校验；产物只落 `gen/<spec_id>/{rtl,tb,assert}/` 白名单路径，行数上限 RTL 400 硬上限，TB 600/断言 200 软警告不拦截。
- 生成后调 `gen_gate` 跑门禁链（白名单→扫描→接口对齐→lint→综合→tb_compile 预检）；无判定来源时结果只是 `static_pass`，不要报成通过。
- 判定必须带 `verdict_source` + 注册的 `verdict_tb_id`（`configs/verdict_tbs.toml`）；生成的 TB 永远不能作判定 TB，`degraded` 不计通过。门禁 pass 后才 `gen_register`。
- 不要用 bash 直接跑仿真器/综合工具绕过门禁与判定契约。

## 生成编码纪律（编排层规则约束）

- 显式位宽、无隐式扩展/截断；always_ff 非阻塞、always_comb 阻塞；文件末单换行、无 tab、无尾随空白；端口与规格接口表逐字一致。
- 格式问题由编排层 normalize 确定性修复（diff 存档、不计修复轮），不要在修复轮里改格式；lint/interface 失败看门禁证据包（rule/file:line、接口 diff）定向修复。
- 不要写 lint waiver 注释，waiver 只由 harness 持有。
- 生成 TB 限 Icarus Verilog 12 子集：与 RTL 单独编译（kill 测量同命令），TB 内无并发断言（用 immediate assertion）、task 内无 return/break（用状态标志）、无 struct/queue（用定长数组+头尾指针）、无数组 default 初始化、TB 不实例化 SVA checker、保留字（如 expect）不作标识符。tb_compile 预检首错在门禁证据包；compile_error 修复只做最小改动使 TB 可编译，不要加强检查。
