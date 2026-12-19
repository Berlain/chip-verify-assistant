# 附录：VCS + Verdi + TraceWeave 架构兼容评估

状态：设计附录，艾伦 2026-12-16 批准撰写、2026-12-19 批准吸收
审查高严重度并开 PR 进仓库 `docs/`（合并另行批准）。
审查来源：dsh 独立配置 + DashScope `deepseek-v4.1-flash` 严格只读
审查（高 6 / 中 7 / 低 5 + 现场待确认遗漏 8）。吸收范围：高 6
逐条落实进正文契约；中 7、低 5 未吸收，列入第 9 节待办；
待确认遗漏 8 项并入第 6 节现场清单。
基线：仓库 main `3156140`（PR #16 题集已合并；A1 simrun 已落地，
MCP 16 工具）。正文设计稿 `docs/debug-loop-design.md` 的契约
（H1–H7、M1/M5、D1–D10）本附录不修改，只评估其在企业现场的落点。
现场事实（艾伦 2026-12-16 提供）：企业芯片研发使用 VCS + Verdi，
使用 TraceWeave MCP 作为调试工具；harness 为 Claude Code 或
DeepSeek harness；本地模型 qwen4-35b-a3b，vLLM 推理，上下文上限
512K，两张 Nvidia Pro 6000D，团队并发是主要压力。

TraceWeave 能力依据其公开 README 核实
（github.com/gokeshenzhen/TraceWeave，MIT，Python 3.11+；下文工具名
均出自 README 的 Tool Quick Reference）。现场实际版本与工具面可能
与公开版不同，差异列入第 6 节待确认清单，不在此假定。

## 1. 结论

架构方向可兼容，但不是「加一个后端」的小改：**执行器与信任边界
两块需要重写/新建**。执行模型从本地同步进程变为调度器异步作业
（Executor 契约，审查 H4），判定信任锚点从 harness nonce 标记变为
带外 run manifest + 独立通道（契约修订 H1'，审查 H2），证据接缝
需要代理执行点（审查 H3），license 需要共享池 broker 租约而非
预算预扣（审查 H6）。真正直接复用的是预算分档、任务状态骨架与
验证记忆字段；判定、执行器、证据链、调度、计账按第 2 节四分类
（复用 / 适配 / 重写 / 新依赖）估算，不按小改排期（审查 H1）。

三条关键判断：

1. **执行器按 Executor 契约重写，VCS 只是其中一个 executor。**
   VCS 两步命令行（`vcs` 编译出 `simv`，`./simv` 运行）与 A1
   compile+run 表面同构，但企业现场是调度器异步作业：提交、轮询、
   取消、回收、孤儿清理、幂等与计账语义与本地进程完全不同，
   「杀进程组」对 LSF 作业无效。本地 VCS executor 与 LSF executor
   共用同一 Executor 契约与契约测试（第 5.3 节），不维护两套
   超时/日志/判定语义。注册 case（模型只选 `case_id/test_id`）
   与 workdir 隔离复用。
2. **FSDB 波形摘要不自研。** 原评估里最重的一块——把失败时刻
   前后窗口的信号值变化提取成文本——TraceWeave 已覆盖：
   它关联 VCS 日志、VCD/FSDB/FST 波形与 RTL 源码，驱动追踪走
   Verdi NPI → Source Graph → 静态分析。chip-verify 不再规划
   Verdi batch Tcl 或 fsdb2vcd 路线。
3. **两个 MCP 互补，但模型不直连 TraceWeave。** TraceWeave 管
   证据（波形查询、握手扫描、驱动/负载追踪、X/Z 来源），
   chip-verify 管闭环纪律（预算打包、任务状态与无进展、验证记忆、
   补丁白名单、判定、计账、限停）。接缝纪律必须有确定性执行点：
   TraceWeave 经 chip-verify 服务端或 harness 侧 MCP 代理调用，
   原始返回落服务端，模型只拿 `evidence_id` + 有界摘要
   （第 4 节）。两个 MCP 直挂模型时截断/引用/计账/脱敏全部
   无法强制，不采用。

正文第 1 节非目标中「VCS/Verdi 兼容……本设计不改变」一句，
随本附录进仓库同步修订为指向本附录；UVM/dvsim 替代仍为非目标。

## 2. 逐层兼容表

| 层 | 现有设计 | VCS+Verdi+TraceWeave 现场 | 兼容方式 | 改动量 |
|---|---|---|---|---|
| 仿真执行 | simrun 三工具后端，注册 case，模型只选 id | VCS 两步 compile+run；企业 regress + 调度器异步作业 | **重写**：Executor 契约（submit/poll/cancel/collect/classify），本地 VCS 与 LSF 两 executor 共用契约测试；case 注册映射 regress 条目，top/defines/plusargs 注册枚举（H2） | 重写 |
| 判定 | wrapper nonce 标记 + scoreboard + 退出码三方一致（H1） | UVM 报告尾三方同源于同一 report server/TB，不独立；RTL 可伪造报告行/`$finish(0)` | **契约修订 H1'**：带外 run manifest（workdir 外）+ 调度器作业记录为独立锚点，UVM 计数/pass 行只作佐证；缺报告尾/不一致一律 fail closed `error`（第 5.0 节） | 重写：信任边界 |
| 日志结构化（适配） | `ingest.logs` 解析 + 失败签名 + debug 日志桶（32K 结构化截断、脱敏） | VCS/UVM 日志更长，格式即原设计目标格式 | 直接复用；企业日志越长，结构化截断与签名归一化越重要；签名抖动源新增 VCS 版本串、license 等待行、绝对路径 | 小：签名归一化补规则 |
| 波形证据 | 原始波形永不进模型，只允许文本抽取 | FSDB 专有格式；TraceWeave 经现场 `VERDI_HOME` 的 FSDB Reader SDK 读取 | **新依赖 + 适配**：不自研提取；TraceWeave 经代理调用，原始返回落服务端，模型只拿 evidence_id+有界摘要（第 4 节） | 新依赖 |
| 驱动/连通性追踪（新依赖） | 无（文本索引 path:line） | Verdi NPI/KDB；TraceWeave `explain_signal_driver`/`find_signal_loads`/`trace_signal_path`/`trace_x_source` | TraceWeave 覆盖；chip-verify 引用体系与之并行，证据引用格式统一（第 4 节） | 无（用现成） |
| 预算打包（复用） | lookup/locate/debug 三档，硬顶 128K，稳定前缀组装 | 模型与窗口不变（qwen4-35b-a3b / vLLM 512K） | 不变；TraceWeave 证据计入 debug 日志桶额度，不开新桶 | 无 |
| 任务与限停（复用骨架） | 任务状态、失败签名、无进展、参考阈值只标记；限停判定确定性代码 | 编译/仿真时长量级不同（见第 5 节） | 机制不变，阈值按现场编译时长与 license 排队校准；`task_resume` 不进模型工具面（H4）不变 | 小：阈值校准 |
| 验证记忆（复用） | conclusion/failing_case/tool_result，归档 claim-check 只标记 | 结论引用可含波形证据（信号路径+时间戳） | 引用格式扩展一种证据引用类型；原始 FSDB 仍不进记忆 | 小 |
| 回归门禁 | 相关集选择 + 无新增 fail + 归档含回归证据 | 企业回归系统（调度、覆盖率 .vdb/urg） | **适配**：相关集映射 regress 条目；覆盖率作门禁附加指标；执行走 Executor 调度客户端（第 5.3 节） | 适配 |
| 计账 | pack 账 JSONL + harness 总账两本账；sim 次数/时长单列 | 新增 license 占用/排队、NPI 调用维度 | **适配**：sim 账扩展观测字段；license 与 token 两维度分离，不扣减 token（第 5.1 节）；限停总 token 仍读 harness 总账（M1） | 适配 |

## 3. 分工：两个 MCP 各管什么

### 3.1 TraceWeave 管证据

公开 README 核实的能力（现场版本待确认）：

- 产物发现与日志：`get_sim_paths` 发现编译/仿真日志与波形；
  `parse_sim_log` 分组运行时失败并提取时间与摘要；
  `get_error_context` 读错误周边原始日志行；
  `analyze_failures`/`analyze_failure_event` 关联日志与波形证据；
  `diff_sim_failure_results` 比较两次运行失败。
- 波形读取：`get_waveform_summary`、`search_signals`、
  `get_signal_at_time`、`get_signal_transitions`、
  `get_signals_around_time`、`get_signals_by_cycle`。
- 结构与追踪：`scan_structural_risks`、
  `explain_signal_driver`（可带波形路径与检查时刻，给出活跃
  分支与观测值，缺失证据标 `gaps`）、`find_signal_loads`、
  `trace_signal_path`、`trace_x_source`。
- 协议与事务：`suggest_handshakes`、`sweep_handshakes`、
  `inspect_handshake`、`reconstruct_transactions` 等。
- 层次与源码：`prepare_design_context`、`build_tb_hierarchy`、
  `find_tb_instance`、`lookup_tb_files` 等；`build_kdb` 构建并
  缓存 Verdi KDB。
- 后端梯子：Verdi NPI（需 KDB 与 license）→ Source Graph
  （Slang，无商业 license）→ 基础静态分析；FSDB 读取基于现场
  Verdi 的 FSDB Reader SDK，TraceWeave 不再分发其头文件与库，
  使用受 VC Apps Access Program 协议约束；NPI/KDB 需相应 EDA
  环境与 license。license 仅在 LSF 节点可用时，README 给出
  `TRACEWEAVE_NPI_EXECUTION=lsf` 的配置方式。
- 数据处理在本地或配置的 LSF 节点，返回证据进 AI 客户端上下文；
  使用遥测默认关闭。这一点与研发网数据边界相容，但现场配置
  仍须核实（第 6 节）。

### 3.2 chip-verify 管闭环纪律

TraceWeave 是调查工具，不是循环控制器。以下能力它不做，
仍由 chip-verify 与 harness 承担：

- 预算分档打包与稳定前缀组装（prefix caching 友好）；
- 任务状态、失败签名、无进展判定、tried/rejected 结构化记录；
- 补丁正向白名单（H3）、补丁原子化与 patch stack（M5）、
  改动文件数/行数上限（D7）；
- 判定三方一致与防伪造（H1 的企业形态，见第 2 节）；
- 两本账计账、限停判定与续跑权收口（H4/H5/M1）；
- 验证记忆与归档 claim-check；
- 回归门禁语义（相关集、无新增 fail、证据入档）。

### 3.3 闭环一轮的现场形态

```
sim_run(Executor, 注册 case) → run manifest + 失败日志 + FSDB 路径
  → 证据代理: parse_sim_log 定位失败组与时间窗 (服务端调用 TraceWeave)
  → 证据代理: 波形窗口查询 + explain_signal_driver 追驱动
  → 原始返回落服务端; evidence_id + 有界摘要进 debug 日志桶
  → pack_context(debug, task_id) → 模型出最小补丁(白名单校验)
  → sim_run 回归判定(H1') → task_update → 下一轮或归档(claim-check)
```

数据流写死：模型可见工具面只有 chip-verify 工具（含证据查询的
代理入口），没有 raw TraceWeave 工具、没有副作用工具；工具面
快照测试锁定此清单（第 4 节）。

harness 循环仍是轮次与总量的唯一写者（M1）；TraceWeave 调用
计入 `tool_calls_per_round` 与 harness 总账，不单开账本。

## 4. 接缝契约：TraceWeave 证据如何进包

两边唯一的接缝是证据进上下文的纪律，且必须有确定性执行点
（审查 H3）：**TraceWeave 统一经 chip-verify 服务端调用（或
harness 侧 MCP 代理拦截返回），原始结果落服务端，代理生成
`evidence_id` 并做截断/脱敏/计账；模型只拿 evidence_id + 有界
摘要，只能引用 id，不能直接引用原始文本。**模型直连 TraceWeave
或先总结再进包都不采用——前者纪律无法强制，后者不是确定性
代码。工具面快照测试确保模型可见工具列表无 raw TraceWeave
与副作用工具。契约四条由代理执行：

1. **截断有界。** TraceWeave 返回进包前由确定性代码截断到
   debug 日志桶额度内（与失败日志共享 32K 桶，不另开额度）；
   截断必须标记（沿用日志桶 `log_truncated` 语义），被截部分
   以引用形式保留（信号路径+时间窗），下一轮可再查，不静默丢弃。
2. **引用可核。** 每条波形证据带信号全路径、时间戳（或周期）、
   波形文件标识；驱动追踪证据带源码 path:line。归档结论引用
   波形证据时用同一格式，claim-check 对信号路径做存在性核查
   （路径在波形/层次中存在），与现有引用核查同级：只标记不阻断。
3. **计账入账。** TraceWeave 工具调用次数计入
   `tool_calls_per_round`（H5 单轮维度），返回 token 计入
   harness 总账；NPI 调用若占用 license，其等待与占用时长
   记入 sim 账扩展字段（第 5 节）。
4. **脱敏同规。** 评测场景下证据进包前过 `log_policy` 净化
   （H7）：L2/L3 去源路径、去断言原文的规则同样适用于
   TraceWeave 返回中的源码引用与日志行；现场真实调试默认 raw，
   但原始 FSDB 本体永不进模型与记忆（既有纪律不变）。

工具面收口：模型不直调任何 TraceWeave 工具，只经代理入口查询
证据；`build_kdb` 等占用 license、写缓存的工具只在服务端/人工
注册流程触发，永不进模型工具面。

## 5. 企业约束与对策

### 5.0 判定契约 H1' 与 UVM 判定语义（审查 H2/H5）

H1 在企业现场是**契约修订**，不是等价替换：退出码、
UVM_ERROR/UVM_FATAL 计数、pass/fail 报告行同源于同一 UVM
report server/TB 与同一份日志，不构成三方独立证据；RTL 可
`$display` 伪造报告行、`$finish(0)` 提前退出跳过检查，TB 可
降级 severity/关闭 quit。原附录「不可由 RTL 伪造是等价保证」
一句收回。

H1' 锚点（至少一条 RTL 写不了的独立通道）：

- launcher 在 workdir 之外写 **run manifest**：nonce、case_id、
  argv/hash、开始/结束、退出码、日志 SHA-256、simv/KDB hash；
  解析器只接受 manifest 引用的日志。
- 调度器作业记录（COMPLETED/EXIT 等）作独立第三方；UVM 计数
  与 pass/fail 行只作佐证，不单独定 pass。
- 退出码表写死：编译失败、仿真失败、license 失败、被杀、
  日志不完整各有分类；缺少报告尾、重复报告头、计数与逐条
  错误不一致，一律 fail closed 为 `error`，不得判 pass；
  超时被杀无报告尾同理。
- 若现场 TB 不可改且无独立 scoreboard 文件通道，明确标注
  **H1 降级**：pass 结论需人工签核，不宣称等价。

判定语义按 case 注册期望严重度策略，不靠解析器猜：
`expect_uvm_errors`（负向/错误注入测试本就会产生 UVM_ERROR）、
`expect_fatal`、`expect_assert_fail`（SVA 失败不一定计入
UVM_ERROR，断言/X-Z 检查作独立证据通道）、
`must_touch_scoreboard`、`expect_end_marker`（早退检测）。
多 test 聚合日志必须按 test 分段并与注册 test 列表核对，
数量不一致即 `error`；日志被调度器轮转/截断按日志不完整处理。

B1 验收（可证伪）：真实脱敏日志语料按类别覆盖（license wait、
编译失败、超时、截断、多 test、负向测试、无报告尾）+ 对抗性
fixtures（伪造 pass 行、重复报告头、计数被抑制、早退）；
指标为对抗集 0 假通过、已知类别 100% 分类；未知格式 fail
closed。合成日志只作单测补充，不作验收证据。

### 5.1 License 准入与 broker 租约（审查 H6）

VCS/Verdi/NPI license 是并发瓶颈，且与团队人工使用共享同一池。
**license 不是预算预扣**：H5 原子扣账约束单个任务内部预算不超发，
对象可计数、可冻结、由本系统独占；license 跨团队共享、由外部
调度、不可冻结。本地文件锁看不到 LSF 与人工占用，预扣不等于
reservation，崩溃后不释放还会泄漏。两者只共享「扣减」一词，
语义不同，原「预扣复用 H5」表述收回。

对策为 **license 准入 + broker 租约**：

- token 与 license 两独立维度，license 不扣减 token；等待时长
  不消耗限停预算，限停判定读到的账只反映模型行为。
- 确定性 broker 统一发放带 TTL 的租约：申请 → 排队 → 租约 →
  心跳 → 释放或超时回收；人工与 agent 共用池、不同配额与
  优先级，闭环不抢占人工 Verdi 会话。编译、仿真、Verdi/NPI
  若为不同 license feature，分别申请分别记账。
- 闭环侧只实现「申请 + 最大等待 + 降级」：等待有上限，超时标
  独立状态（区别于仿真 `timeout`，不进无进展签名）；降级梯子
  NPI → Source Graph → 纯文本。`+vcs+lic+wait` 与 LSF license
  等待避免两层排队，等待机制只保留一层并写明哪层。
- 等待与占用只作观测字段进 sim 账，broker 落地并校准前不参与
  限流；B3 验收为故障注入下无额度泄漏（进程被杀、节点故障、
  作业丢失后租约可回收）。
- 闭环并发默认串行（D2）；开并行需 license 池余量观测数据。
- TraceWeave NPI 调用同样经 broker 申请；优先已有 KDB 与
  Source Graph 降级，NPI 只在证据不足时触发；
  `scan_structural_risks` 的 `fast` 模式可作默认，`auto`/`deep`
  经 NPI 请求 license，现场按池规模定默认。

### 5.2 编译成本与增量编译

企业设计 VCS 编译以十分钟计，闭环每轮全量重编不现实，
轮次参考值（debug 20 轮）也必须按编译时长重新校准。对策：

- 注册 case 时声明编译策略：全量 / 增量（只重编改动模块）/
  复用已有 `simv` 仅重跑。补丁只改白名单 RTL 文件，
  增量编译的失效范围由确定性代码按文件依赖判定，不由模型声明。
- 编译与仿真分别计时、分别设超时（A1 既有）；编译时长基线
  进计账，限停的 `sim_seconds_total` 拆为编译/仿真/排队三段，
  阈值校准时分开看。
- KDB 构建与缓存（TraceWeave `build_kdb` 或 VCS `-kdb`）纳入
  编译策略，避免每轮重建；KDB 与补丁后 RTL 的一致性由
  patch stack 版本标识绑定，过期 KDB 的追踪结果必须标注。

### 5.3 回归调度：做客户端，不做调度器

企业已有回归框架与作业调度（LSF/Slurm 等）。执行器先定义
**Executor 契约**（审查 H4）：`submit → job_id`、`poll`、
`cancel`、`collect artifacts`、`classify exit`；本地 VCS
executor 与 LSF executor 共用同一套契约测试与故障注入，
B1 只承诺本地冒烟，B4 必须过同一套状态机测试，不维护两套
超时/日志/判定语义。取消走调度器 cancel（如 `bkill`）+
孤儿作业回收 + license 释放验证，不用进程组 kill。

simrun 现场形态是调度客户端：注册 case 时把提交模板 id 注册
进去（模板含队列/license 参数，不进模型可见枚举），`sim_run`
提交作业、轮询状态、回收日志与判定，不自己在登录节点拉起
`simv`。超时分三段：排队超时、编译超时、仿真超时，分别标记、
分别计账；只有仿真超时进无进展签名。重试须幂等（同一
run manifest nonce 不重复判定）。TraceWeave 的 LSF NPI 配置
（`TRACEWEAVE_NPI_EXECUTION=lsf`）与此同构，路径在提交与
计算节点须同为绝对路径，注册时校验。

### 5.4 覆盖率与回归门

VCS 覆盖率 `.vdb` 与 `urg` 报告可作回归门附加指标：
目标测试 pass、相关集无新增 fail 之外，覆盖率不回退
（阈值现场定）。覆盖率数据只进门禁判定与归档摘要，
不进模型上下文（体积与语义都不适合打包）。

### 5.5 数据边界

现场闭环全程在研发网内：模型为本地 qwen，TraceWeave 文件
解析在本地或 LSF 节点，chip-verify 不联网。云端探索的边界
不变：公司规格、RTL、真实日志、FSDB 不进 DashScope 与云端
dsh；本附录的兼容结论在云端无法验证 VCS/Verdi 本体，
只能验证接口契约与判定解析逻辑（用合成 UVM 风格日志），
现场验收以真实项目跑通为准。

## 6. 现场待确认清单

以下不确认不落地，确认结果回写本附录：

1. VCS / Verdi 版本与 `VERDI_HOME` 布局；FSDB Reader SDK
   是否在现场协议覆盖内（TraceWeave FSDB 构建前提）。
2. TraceWeave 现场版本、安装形态（仓库版/PyPI 版）、实际
   工具面与公开 README 的差异；遥测开关状态。
3. License 池规模：VCS、Verdi/NPI 各多少、团队峰值占用、
   闭环可接受的排队上限。
4. 回归系统形态：调度器类型、提交命令、作业状态查询方式、
   日志与 FSDB 的回收路径约定。
5. 编译时长基线：典型模块全量/增量编译时长、KDB 构建时长、
   单测仿真时长分布（限停阈值校准输入）。
6. UVM 报告格式：版本、pass/fail 报告行形态、UVM_ERROR/FATAL
   计数行位置（判定解析器规格输入）；scoreboard 结果是否有
   独立文件通道。
7. FSDB dump 策略：默认是否 dump、dump 范围与文件大小量级、
   失败重跑带 dump 的流程（波形证据可用性前提）。
8. harness 现场形态：Claude Code / DeepSeek harness 各自的
   MCP 配置方式、自动记忆形态（与三层记忆分工的接缝）、
   工具调用上限配置。
9. 现场 Python 版本（TraceWeave 需 3.11+；chip-verify
   `tomllib` 同需 3.11+，低版本有回退解析器）。
10. Verdi 与 VCS 官方兼容矩阵，kdb/ucli 接口版本匹配（含 patch 级）。
11. TraceWeave 数据接入方式（API/文件/DB）、增量同步频率与
    失败重试语义。
12. 多时钟/多复位域与 X 传播处理约定（是否统一开启 xprop）。
13. License 并发上限、排队策略与高峰期可用性承诺（broker 配额输入）。
14. 回归农场机器规格、OS/glibc 版本与容器化程度。
15. 波形/日志含 IP 时的脱敏、留存期与访问权限（合规要求）。
16. 失败样本 ground truth 标注的责任人与标注口径（B1 语料标注）。
17. 路径含空格/中文、时区与字符编码等环境一致性约定；B1–B5
    各阶段回滚触发条件与责任人。

## 7. 落地切分建议

在正文 A1–A6 之外新增企业适配切分，顺序按依赖与风险：

| PR | 内容 | 依赖 | 验证方式 |
|---|---|---|---|
| B1 | Executor 契约 + 本地 VCS executor + H1' 判定（run manifest/期望严重度策略） | A1；待确认 6、16 | 真实脱敏日志语料 + 对抗 fixtures：对抗集 0 假通过、已知类别 100% 分类（第 5.0 节）；本地冒烟不结转调度验收 |
| B2 | 证据代理：服务端调用 TraceWeave，evidence_id+有界摘要进 debug 日志桶，工具面快照测试 | 阶段 4 日志桶；待确认 2 | 云端用公开 TraceWeave + VCD 验代理纪律（模型无 raw 工具、截断标记、引用可核）；现场 FSDB 复核 |
| B3 | license broker 租约（TTL/心跳/回收）+ sim 账三段时长观测字段 | A5 限停；待确认 3、13 | 故障注入无额度泄漏；校准前只观测不限流 |
| B4 | LSF executor（同一 Executor 契约测试）+ 覆盖率门禁指标 | B1；待确认 4、5 | 过 B1 同一套状态机/故障注入测试；现场真实回归一条链路验收 |
| B5 | 文档：使用指南企业章节 + SKILL 双 MCP 工具面纪律 | B1–B4 | 文档评审 |

每 PR 批量 3 次授权、CI 门禁、合并等艾伦批准（既有流程）。
B1/B2 可在云端先行（对抗 fixtures、公开 TraceWeave + VCD），
但结论标注云端验证范围，不结转现场验收；B3/B4 必须有现场
数据才定阈值，校准前只观测不限流（与阶段 5 观测先行同理）。

## 8. 契约影响矩阵（审查 H1）

逐条列不变量、现有实现、现场实现与残余风险；「不变」只用于
不变量与实现都不变的条目，构成变更的显式标注。

| 契约 | 不变量 | 现有实现 | 现场实现 | 残余风险 / 验收 |
|---|---|---|---|---|
| H1 判定防伪造 | pass 不可由被测对象伪造 | wrapper nonce 标记+scoreboard+退出码 | **契约修订 H1'**：带外 run manifest+调度器记录为锚点，UVM 计数/pass 行佐证，fail closed | 无独立通道时 H1 降级需人工签核；B1 对抗集 0 假通过 |
| H2 运行参数收口 | 模型只选注册枚举 | case_id/test_id，top/defines 注册 | 扩展 plusargs；提交模板 id 与 case 枚举分离，队列/license 参数不进模型可见枚举 | 模板误配；注册时校验绝对路径 |
| H3 补丁白名单 | 只改 manifest 声明 RTL | 正向白名单 | 不变 | 企业 RTL 目录结构映射待确认 |
| H4 续跑权收口 | task_resume 不进模型工具面 | 未注册 MCP | 不变；推广：raw TraceWeave 与 build_kdb 同样不进模型工具面（代理执行） | 工具面快照测试锁定 |
| H5 单轮限额 | sim 次数/时长/工具调用有上限，单写者原子扣账 | sim_run 预扣 | 不变（agent 自身预算）；license 走 broker 租约，不复用 H5（第 5.1 节） | 两维度混账风险已分离 |
| H6 签名稳定 | 同失败同签名，抖动归一化 | sigv1 归一化 | 适配：新增 VCS 版本串、license 等待行、绝对路径归一化；只有仿真超时进签名 | 现场日志样本校准 |
| H7 log_policy | L2/L3 强制 sanitized | 日志桶净化 | 扩展到 TraceWeave 证据返回，代理执行净化 | 代理绕过即失效，工具面快照覆盖 |
| M1 单一写者/两本账 | 轮次 harness 写，限停读 harness 总账 | pack 账+harness 账 | 不变；TraceWeave 经代理计入 tool_calls 与 harness 账，无第二写者 | 代理计账完整性测试 |
| M5 补丁原子化 | 清洁基线+已接受 patch stack 重建 | 设计契约（未实施） | 不变；build_id 与 patch stack 绑定（待办 M-1） | 增量编译失效，见待办 |
| D1–D10 | 已确认决策 | 正文第 9 节 | D2 串行不变（license 强化；NPI 并发计入待办 M-5）；D7 补丁上限不变；其余不涉及现场形态 | — |

## 9. 待办清单（审查中/低，未吸收）

中 7（编号 M-1–M-7，避免与正文 M1/M5 混淆）：

- M-1 增量编译失效范围：保守 compile_scope 白名单 + build_id
  hash 绑定 patch stack，stale_build 拒绝判定，增量正确性单列测试。
- M-2 KDB 缓存键/生命周期/跨节点路径：hash 键、kdb_id 进证据
  引用、单飞锁、kdb_stale 证据不得进归档。
- M-3 证据 provenance 与 gaps 语义：evidence envelope、gaps
  非空 inconclusive、记忆只存引用不存转述。
- M-4 版本漂移：B2 前 B0 能力探针（版本+工具清单+签名+遥测），
  缺失能力降级路径封顶，依据改版本锁定探针结果。
- M-5 契约「不变」声明细化：H2 提交模板分离、H4 判据改
  「独占稀缺资源或改变续跑权」、D2 NPI 并发计入（部分已随
  高 6 落实，余项待办）。
- M-6 B1–B5 顺序与可证伪验收细化：B0 探针、B2 不含计账、
  B3.5 broker 分步、每 PR 通过/失败判据（部分已随高 6 调整）。
- M-7 覆盖率门口径/阈值/归属：merge 口径、分级阈值、waiver
  审批，冻结前 baseline 快照+环比增量门。

低 5：

- L-1 时间戳基准对齐：仿真时间为唯一基准，时钟域与 ±1 cycle 容差。
- L-2 FSDB dump 分级策略与单 case 磁盘配额/自动清理。
- L-3 版本矩阵表（工具/版本/OS/glibc）与已验证组合/回退版本。
- L-4 缺陷 repro 包（seed+plusargs+make 目标+波形切片）强制归档。
- L-5 license 需求表与错峰/队列策略，等待计入联调 SLA。
