# 测试集、测试方法与测试基准库

状态：2026-12-20 汇总。数据以仓库与评测报告为准；云端结论是接线与
基线信号，不等于现场（本地 vLLM qwen + VCS/Verdi）验收。正式口径与
诊断口径分开记，诊断结果不改正式分数。

## 1. 测试集总览

| 测试集 | 规模 | 用途 | 位置 | 状态 |
|---|---|---|---|---|
| A2 注入 bug 题集 | 18 题 | 调试闭环修复率 | `questions/` | 已跑，天花板 |
| B2 生成题集 | 6 题 | 生成一次通过率基线 | 评测侧（规格/金 TB/变异体） | 已跑，门禁缺陷暴露 |
| B3d 冻结题集 | 12 题三层 | 生成+调试端到端 | `eval/b3/` | 已冻结，B3e 已跑 |
| B2 回归组 | 6 题 | 同协议回归对照 | 随 B3 协议 | B3e 同跑，分列 |
| RTLRepairBench 抽样 | 20 题 | 外部对照 | 评测侧抽样 | 已跑，协议放宽 |
| 单元/集成测试 | 32 模块 | CI 门禁 | `tests/` | CI 真跑 |

## 2. A2 注入 bug 题集（18 题）

- 构成：prog_counter / sync_fifo / uart 三模块各 6 题，L1/L2/L3
  各 6 题。每题规格短文本 + 金 RTL + 自检 TB（checks/errors 契约
  + watchdog），单点 find/replace 变异，变异 RTL 只在评测工作副本
  生成。
- 变异类型：off-by-one、标志未清、优先级、缺门控、缺复位、位宽
  截断、握手、指针回绕、位序、状态输出、缺检查、提前 done 等。
- 可见性：`questions/manifest.toml` 与 `questions/mutations.toml`
  为评测侧专用，绝不打包、索引或给模型看；加载器拒绝规格/TB 泄漏
  词与变异 id。`log_policy` 必填，L2/L3 强制 sanitized；
  `patch_dir` 白名单校验。
- 有效性门槛：金 RTL pass、变异 fail ×2、失败签名稳定，Icarus
  18/18 有效；三模块金 RTL Verilator 冒烟 pass。
- 结果（2026-12-16）：修复率 18/18，全部第 1 轮修复。天花板效应，
  只证明链路通，不证明真实难度下成立。claim_check 误报 8/18
  （后经 PR #20 过滤改善）。

## 3. B2 生成题集（6 题）

- 构成：counter / FIFO / UART 各 2 变体（prog_counter_v1/v2、
  sync_fifo_v1/v2、uart_v1/v2），规格 Markdown + 机器头，只写
  可观测行为与语义清单，泄漏检查通过。
- 判定：金 TB 为判定 TB（`verdict_source=gold_tb`），生成 TB 只
  观测；金 TB 先自检 6/6 pass、36/36 变异被杀，spec→TB 追踪
  矩阵列未覆盖项。
- 结果（2026-12-19）：正式门禁口径一次通过 0/6。counter/FIFO
  4 题诊断金 TB 直跑 errors=0，全被 scan 注释/字符串误报拦截
  （见第 8 节）；UART 2 题单步生成超长撞 600s 超时，复跑
  uart_v1 金 TB errors=0、生成 TB 杀伤 6/6（单题非正式计分）。
- B2 回归组：B3e 中同协议重跑 6 题，端到端 3/6、一次通过 1/6，
  与旧协议 0/6 分列不合并。

## 4. B3d 冻结题集（12 题三层）

位置 `eval/b3/`，清单与变异 campaign 见 `eval/b3/manifest.toml`，
协议见 `eval/b3/preregistration.md`。试点前冻结，试点只校准
预算/超时，不改题。

- L1 控制组：down_counter_v1、sync_fifo_af_v1（almost 阈值）、
  uart_parity_v1（8E1）、pwm_counter_v1。
- L2 协议/状态组：spi_master_v1、i2c_target_v1、
  axil_reg_slave_v1、packet_fifo_v1（反压）。
- L3 组合组：crc_packet_parser_v1、arbiter_fifo_v1、
  pwm_capture_v1、async_fifo_v1（约束区与行为区分离，仿真通过
  不冒充 CDC 正确）。
- 每题：规格（只写可观测行为）+ 金 RTL + 金 TB + 6 个单点变异体
  + 追踪矩阵（含未覆盖项）。killable set 冻结，每题分母 6，
  共 72 个变异体；重分类无独立复核记录加载即拒。
- 自检：12/12 金 RTL errors=0，72/72 变异被金 TB 杀死，金 RTL
  `verilator --lint-only -Wall` 零警告，泄漏与追踪检查零问题。
- 冻结摘要 `freeze_digest` 对题 ID/层级、规格+金 RTL+金 TB+
  追踪矩阵内容、变异分类与内容取 SHA-256。B3e 用
  `37e364ef…`；PR #32 判定契约修复后为 `e55f233f…`（仅金 TB
  计数器命名对齐，规格/金 RTL/变异/分母未动）。摘要不一致即
  题集已变更，旧结果不混算。
- B3e 结果（2026-12-19/20）：主评测 12 题 × 2 次，端到端成功
  3/24（12.5%），一次通过 0/24，成功全在 L1。首次门禁失败
  21/24 为 TB/SVA 行数超限；20/24 撞 400k token 软上限停；
  外层重规划触发 4/24、成功 0/4，消融未跑，不宣称增益。
  L2/L3 正式 0/16 后查明为判定契约缺陷（第 8 节），最终 RTL
  诊断判定 23/24 pass（L2/L3 15/16），正式口径不变。
- L2/L3 正式重跑（2026-12-20，新 digest `e55f233f…` 预注册，
  与原 3/24 分列不合并）：端到端成功 3/16（L2 1/8、L3 2/8），
  一次通过 0/16（口径见第 6 节）；第 0 轮全链门禁 pass 1/16
  （杀伤 0/6），至少一轮全链门禁 pass 11/16，最终轮门禁
  pass 7/16，最终失败类 sim:behavior 1/16。这是跨 digest
  对照（新 digest、PR #32、VM 重启样本替换），非同 digest
  消融，不能单独证明旧 0/16 归因，只能说与原始日志的接线
  缺陷证据一致。

## 5. 外部基准库

### 已接入抽样：RTLRepairBench

- 459 例（374 语法 + 85 行为变异），仿真 + 形式等价双 oracle，
  Apache-2.0。2026-12-16/17 行为变异分层抽样 20 题（固定种子
  20261217），自实现 oracle，未跑其 harness。
- 结果 20/20（18 题 1 轮、2 题 2 轮，补丁与金 RTL 逐字一致）。
  两处协议放宽：给了规格文本、可见 TB 含期望轨迹，故不可与
  基准原始成绩对比。天花板效应同自写集。

### 已调研未接入

| 基准 | 规模 | 定位 | 未接入原因/时机 |
|---|---|---|---|
| VeriBugBench | 45 项目 2,608 例 | 真实 bug 历史变异 | 更难题源候选，未排期 |
| VerilogEval v2 | 156 题 | 规格→RTL pass@k | B4 候选；已饱和 >80% |
| RTLLM v2 | 50 题 | 规格+金 TB+参考 RTL | B4 候选 |
| ScaleBench | 200 题，平均 120 行 | 复杂设计，基线 20.5% | 测生成上限候选 |
| Fail2Bench | 42 题 | 失败转基准，真实工具链判定 | 与签名/无进展思路相近 |
| HWE-Bench | 240 题 | TraceWeave 对照基准 | 现场相关，未接入 |

## 6. 判定方法

- **金 TB 判定**：判定 TB 与产物 TB 分离，`verdict_source` 必填，
  生成 TB 禁注册为判定；degraded 不计通过率。金 TB 先自检
  （金 pass、变异全杀）才有判定资格。
- **nonce 三方判定**（simrun）：harness wrapper 末段打 per-run
  nonce marker，RTL 扫描禁 marker 字符串；marker / scoreboard
  计数 / exit code 三方一致才 pass，否则 error。防伪造判定。
- **变异杀伤**：生成 TB 质量门。先在金 RTL 上 0 errors 才计
  杀伤，误报率单列；分母为冻结 killable 数，阈值 ≥5/6，
  报三类计数与置信区间。等价变异排除须给理由。
- **门禁链**（生成）：路径白名单 → 危险构造扫描 → 接口对齐
  （Yosys port JSON）→ Verilator lint → Yosys 综合 →
  tb_compile 预检 → simrun 判定。每工具独立超时/输出上限/
  临时目录，工具错误与设计失败分开记。lint 保持严格，
  不静默格式化，waiver 尝试硬拒。
- **tb_compile 预检与 TB 子集**（2026-12-22 compile_error
  成因分解后）：生成 TB 此前首次编译在 kill 测量、无反馈
  通道，5/6 compile_error 是合法 SV 被 Icarus 12 拒绝
  （并发断言、task 内 return/break、struct/queue、数组
  default 初始化），另有 TB 实例化 SVA 的文件集契约问题。
  现在生成提示声明 TB 子集（Icarus Verilog 12 `-g2012`、
  RTL+TB 单独编译、TB 不得实例化 SVA、保留字不得作
  标识符，给替代模式）；scan 层构造黑名单命中产确定性
  证据（construct/file:line/替代写法）；gen_gate 新增
  tb_compile 阶段用与 kill 测量相同命令编译生成 RTL+TB，
  首错进证据包，失败类 `sim:tb_compile` 路由 tb_repair。
  tb_repair 按标签分流：compile_error 给编译首错原文 +
  子集清单 + 最小改动令（禁加强检查），weak_kill 才加强
  检查，gold_false_positive 给基线运行前 N 条 ERROR +
  checks/errors 汇总原文（`extract_baseline_errors` 确定性
  抽取、≤1200 字符）并指引先核对 directed 手算期望与
  激励周期计数（2026-12-22 补证据接线，此前 gold 修复轮
  拿不到 mismatch 明细、属盲修）。iverilog abort
  （信号退出/rc 134）单独记 `tool:crash`，不算模型/TB
  失败，retry_or_stop。无生成 TB 产物记
  `tb_quality:missing`（2026-12-23 static_pass 路由修复：
  此前 tb_compile 返回 skipped、门禁链提前终止汇总为
  static_pass、分类为 None，修复提示实际禁止补写 TB）——
  tb_compile 阶段 fail + `tb_missing` 证据（expected 相对
  路径 + 已存在产物），路由 tb_repair 从零生成 TB（提示
  自带生成步 TB 规格）；缺 TB 的静态检查随之由 static_pass
  变 fail。纯 syntax 首错且无黑名单命中时，证据附出错行
  ±2 行源码（有界、basename）。
- **失败分类**：canonical enum（whitelist/scan/interface/
  lint/synth/sim/tb_quality/tool/runtime/safety/spec 等），
  主失败类 + `all_diagnostics` 审计，逐类 fixture。
- **tb_quality 标签拆分**（2026-12-21，校准冒烟后）：旧聚合
  标签 `tb_quality:weak` 拆为三类，判定优先级为测量有效性
  先行——`tb_quality:compile_error`（生成 TB 对金 RTL/变异体
  编译错误，杀伤未测得）、`tb_quality:gold_false_positive`
  （TB 能编译但金基线 fail，杀伤数字无意义，即使 6/6）、
  `tb_quality:weak_kill`（金基线干净、杀伤 <5/6）。TB 未进入
  杀伤测量（如门禁先停）不打质量标签。历史映射：旧记录的
  `tb_quality:weak` 若带 kill 测量，可用
  `remap_historical_tb_quality` 诊断性重标（正式分数与归档
  原标签不变）；无 kill 测量的旧聚合标签不可事后拆分，
  保持原样，不猜子类。校准冒烟四题即此三类实例：
  spi_master/packet_fifo 为 compile_error，i2c_target 为
  gold_false_positive（杀伤 6/6 但基线 fail）。
- **interface 确定性修复**（2026-12-21）：接口阶段先走证据包
  驱动的确定性修复，不靠模型重采样——elaboration 语法错误
  产结构化证据（file:line:message，如 crc_packet_parser 的
  `int'(MAX_PAYLOAD)` 被 Yosys -sv 拒绝），确定性去除 int
  cast；interface diff 恰一缺一多且方向/位宽一致时确定性
  改名。修复必须经正式接口路径复验（重新 elaboration 且
  端口与规格表全等）才写回并归档 diff，不计修复轮；
  方向/位宽等语义不匹配不自动修，带证据包进模型修复。
- **计数口径**（2026-12-20 吸收 L2/L3 重跑验收高项后定义）：
  一次通过（first_pass）= 第 0 轮（任何修复前）全链门禁 pass
  且杀伤 ≥5/6 且金基线干净；首轮门禁 pass = 只看第 0 轮
  全链门禁（whitelist→scan→interface→lint→synth→sim，
  `counts_as_pass`），不含杀伤/金基线；至少一轮门禁 pass =
  任一已评估轮次全链门禁 pass，后续修复可回归，与最终轮
  门禁 pass 分开报；结果表「pass（N 轮）」的 N 是成功前
  修复轮数，N≥1 不是一次通过。端到端成功 = 最终轮全链
  门禁 pass 且杀伤/金基线达标。
- **正式与诊断口径**：正式分数只认预注册协议全程结果；诊断
  直跑（绕门禁、只重跑判定等）只作失败分类与分布证据，
  不改判、不报成功率。报告必须声明口径。
- **多 agent 编排 M0 信封/收单**（`src/gen/envelope.py`，
  schema_version=1）：派单信封（task_id/attempt 幂等键、
  role、data_class 默认 local_only、write_scope、inputs 引用、
  budget 分档、stop 条件）与收单证据（execution_status 一等
  状态、artifacts 相对路径+内容哈希、verdict_refs、
  failure_class、metering）由确定性代码校验，不合格记录带
  结构化错误被拒；非 public_corpus 任务派往云端执行器在
  派单校验处拒绝。修复轮经 `repair_dispatch` 薄层派单：
  提示仍是 `tb_repair_prompt` 原文、write_scope 取失败类
  既有 globs、证据只带引用。**判定口径不变**：收单只引用
  判定记录，failure_class 仍取 canonical enum，门禁仍是
  唯一判定 owner；M0 不含 case 台账（M1）、审查/调试
  agent（M2/M3）与并发令牌（M4）。主会话只累积有界收单
  摘要投影（`receipt_summary`），脚本化必失败压力与预算
  实测见 `tests/test_gen_envelope.py`；该压力是零模型成本
  的接线/有界性验证，不测收敛与成功率。
- **多 agent 编排 M1 case 台账**（`src/gen/case_ledger.py`，
  schema_version=1）：每个失败 case 一条台账记录（失败类、
  证据引用、已尝试动作、已排除假设、判定项 owner 登记、
  append-only 审计日志），失败 case 保持 open，关闭只有双
  路径——`resolved_by_gate` 必须带非空门禁 verdict_refs 且
  由确定性门禁/编排 actor 记录，`waived_by_human` 必须带
  完整 waiver 记录（批准人/理由/适用范围/到期或复验条件）
  且 actor 必须是批准人本人；模型/子 agent 发起 waiver、
  关闭 case、改判定项 owner 一律被确定性代码拒绝（负向
  测试覆盖），owner 变更仅人工且追加审计。advisory 与门禁
  判定不一致进待分诊队列（处置状态 + 升级标记，模型不能
  自行处置）；同签名失败跨 open case 重复给出编排缺陷
  信号。保留规则机制化：每 case 只留最新收单，主会话视图
  只投影其有界摘要（`receipt_summary`）、open 摘要列表有界、
  resolved/waived 沉入不进活跃视图；主会话 32K 仍只计量
  不设限（`budget_metering` 报活跃 case 数与摘要 token
  估计，chars/4 口径）。台账 JSON 持久化带加载校验，重启
  凭台账恢复，不靠对话记忆。**判定口径不变**：台账只引用
  判定记录、不产生判定，failure_class 仍取 canonical
  enum，门禁仍是默认判定 owner；M1 不含审查/调试 agent
  （M2/M3）与并发令牌（M4），验证见
  `tests/test_gen_case_ledger.py`（脚本化 case，零模型
  成本，不测收敛与成功率）。
- **多 agent 编排 M2 审查 agent advisory**（`src/gen/review.py`，
  schema_version=1）：审查只在门禁通过后（`gate_passed`，
  通用检查清单子集）或诊断含糊时（`ambiguous_diagnosis`，
  按失败类 parent 选检查清单子集）派单，locate 档、
  write_scope 为空只读、文件范围有界（≤8，禁止读全部
  RTL）；terminal 与 tool/runtime 类不派审查。findings 必须
  带范围内 file/line 证据与已派单的 checklist_id，severity
  仅 info/minor/major 分诊提示；score/PASS/FAIL/verdict 字段
  被确定性拒绝，审查收单不带 verdict_refs 与 failure_class，
  结构上不参与成功判定、不关 case、不改分类。major
  findings 对照门禁判定引用进 M1 台账待分诊队列，判定照旧
  以门禁为准。墙钟增量可测：metering 随收单记录，
  `wall_clock_increment` 对声明基线报增量与占比，无基线不
  编造占比。**判定口径不变**；M2 不含调试 agent/TraceWeave
  接线（M3）与并发令牌/排队优先级强制（M4，审查最低
  优先级仅设计声明、queue_wait 已计量），验证见
  `tests/test_gen_review.py`（脚本化派单/findings，零模型
  成本，不测审查质量与成功率）。
- **多 agent 编排 M3 调试 agent 与 TraceWeave 证据引用**
  （`src/gen/debug_agent.py`，schema_version=1）：TraceWeave
  只经编排层代理，模型不直调 raw 工具、不见原始返回；跨
  接缝的只有证据引用（evidence_id + 有界摘要 + 信号路径/
  时间窗/波形标识/源码 path:line，摘要总量有声明预算、
  截断必须标记且保留信号+时间窗引用可再查，raw 载荷字段
  与绝对路径被确定性拒绝）。调试派单只对 open case、debug
  档只读，携带台账已排除假设与已尝试动作并明文禁止重复
  探索；返回假设必须引用已派单 evidence_id，与已排除假设
  归一化文本匹配（相等或包含）即标记 repeat 并计数，不作
  语义判定。假设是主张不是结论：逐条 claim_check（引用
  path:line 对索引核查，只标记不阻断、不证明为真），通过
  率 = ok/checked 可测，无引用/无索引为 unchecked 不进分母，
  无已核查项时通过率为 None 不编造。调试收单不带
  verdict_refs 与 failure_class，结构上不关 case、不改
  分类；新排除假设、证据引用与尝试动作回写 M1 台账，下一
  轮派单自动携带。**判定口径不变**；M3 不含真实
  TraceWeave/harness/MCP 接线（代理产生证据引用是现场集成）
  与并发令牌/排队优先级（M4），验证见
  `tests/test_gen_debug_agent.py`（脚本化派单/假设，零模型
  成本，不测调试质量与成功率）。
- **多 agent 编排 M4 并发令牌与排队优先级**
  （`src/gen/concurrency.py`，schema_version=1）：令牌按 KV
  加权而非 agent 个数发放（权重 = 预估峰值上下文，默认取
  预算档上限 lookup 32K/locate 64K/debug 128K）；有效容量 =
  声明的总 KV 预算减主会话/gen_gate/团队外部负载预留，512K
  是单请求上限不是总容量，总量须现场实测、离散档 1/2/3
  （debug 档单位）仅为预设，云端并发 4 不映射本地双卡。
  令牌带租约、续租与失联回收（expire）；排队优先级
  修复>生成>调试>审查，审查 advisory 不阻塞判定链——
  修复/生成/调试仅因审查占用而放不下时抢占最年轻的审查
  租约并将其重排队，放不下则不做无谓抢占；同 case_id
  任务串行、被 case 阻塞不堵其他 case。queue_wait_s 逐
  准入计量，p95 排队/峰值准入权重/过期/抢占/权重超估
  可测；回滚阈值预先声明（p95 排队、KV 驱逐/OOM 事件、
  墙钟退化比），退化比只对声明基线计算、无基线不编造。
  observe-only 为默认（全准入、只记录本应排队/超容量），
  硬执行 opt-in（mode="enforce"）；权重超有效容量在派单
  处拒绝而非死等。快照/恢复凭台账重排在途任务、租约不
  跨重启。**判定口径不变**：调度不产生判定、不改
  failure_class 与 case 状态；M4 不含真实 harness/GPU
  接线与总 KV 实测（现场集成与测量），验证见
  `tests/test_gen_concurrency.py`（脚本化准入/排队/租约，
  零模型成本，不测双卡墙钟退化与成功率）。

## 7. 评测协议纪律

- **无网络口径**（2026-12-17 对齐）：本地 qwen 无网络搜索，
  云端评测同样关闭——dsh 工具面禁用 web_search/web_fetch 并
  探针验证，DashScope 不带联网参数，transcript 审计联网命中，
  报告声明核实方法。早期两轮（自写 18、RTLRepairBench 20）
  工具面含 web 工具但实际调用 0 次，报告已补口径声明，
  艾伦决定不重跑。bash 工具面残余风险靠 transcript 审计声明。
- **泄漏控制**：金 RTL/金 TB/变异体/manifest 不进模型可达
  路径（含 dsh read 可达的副本外路径）；规格泄漏词机械检查；
  每题独立副本/独立 task/独立工作目录。
- **预注册**：题集、运行次数（每题固定 2 次、无选择性补跑）、
  修复轮 5、外层重规划 1、同签名阈值 3、token 上限
  400k/题/次、杀伤阈值、成本模型与最小可检测效应，跑前冻结
  写 `preregistration.md`。改题即新版本另行预注册。
- **双账本**：harness 总账（含 cache read 单列）与 pack 账
  分开记；token 成本按输入/输出/缓存拆分，计费以账单为准，
  不把总账直接乘单价。
- **外部验收**：评测报告送 DeepSeek 独立只读验收协议与结论，
  意见附报告，吸收范围由艾伦选定，不先行改结论。
- **本地验证门槛**：提交前相关测试真跑 pass，仿真相关先
  sim_doctor 确认 Verilator/Icarus/cocotb available，工具缺失
  先装齐。CI 门禁 32 模块 + MCP smoke 真跑。

## 8. 已知缺陷与教训

1. **scan 误报**（B2，PR #25 修复）：扫描正则不剥注释/字符串，
   「no bind」「reset release」等注释命中 denylist，4 题被误拦。
   修复为扫描前剥离注释/字符串（保长保行号）+ 回归测试：
   注释含禁用词不拦、真实构造仍拦。教训：门禁误伤会伪装成
   模型失败，先查门禁层再谈生成质量。
2. **判定契约缺陷**（B3e，PR #32 修复）：L2/L3 八题金 TB 计数器
   名 `checks/errors` 与 wrapper 绑定 `simrun_checks/
   simrun_errors` 不一致，31/31 次 sim fail 为 compile_error，
   这 8 题从未拿到功能判定；B3d 自检直跑金 TB 不经 wrapper
   未抓到。修复：金 TB 改名、validate 加契约检查、selfcheck
   走正式判定路径。教训：自检必须走与正式判定相同的路径，
   不能绕过判定层单独验。
3. **compile_error 混入 sim:behavior**：失败分类把编译错误与
   功能失配混记，掩盖接线缺陷。报告失败结构时先抽查原始日志
   的 compile_error 与门禁拦截，再谈模型能力。
4. **预算软上限与计量口径**：400k 上限在轮次边界检查，实际
   消耗冲到 813k；harness 账 91.4% 为 cache read。预算结论
   须声明计量口径。修复（计量/预算执行 PR）：cache read 分账
   单列（split ledger，`token_basis="non_cache"` 可选口径，
   默认 `total` 不变）；评测 harness 侧 `TokenMeter` 在计量点
   硬停、步级 watchdog 硬杀进程组、心跳回调硬判死，均为
   opt-in，不改 A5 observe-only 边界。后续正式评测预注册须
   声明 token 口径（total 或 non_cache）与硬执行开关。
5. **单步超长**（B2 UART）：单步输出 88,855 token 撞 600s
   超时，外观与挂死无异。步级 output/墙钟预算 + 心跳区分
   慢与死（B3c 落地）；B3e 单步最长 3016s 证明事后分类不
   等于执行，硬杀见第 4 条。
6. **天花板效应**：自写 18、RTLRepairBench 20、B2 行为层均
   满分或近满分，区分度靠加难（B3 三层）与过程指标
   （轮次、token、失败分类），不靠修复率单指标。

## 9. 未测与边界

- 现场真实项目验证未跑：VCS 后端、TraceWeave 接缝、license
  broker 只有设计附录，阈值校准等两周计账数据。
- 生成 TB 杀伤/tb_quality 在原 B3e L2/L3 未测得（判定缺陷
  期），已在新 digest 重跑中测得（最终 tb_quality:weak 4/16）；
  波形抽查证据层未执行，原始波形不进模型。
- 外层重规划增益未测（compute-matched 消融未跑）；
  async_fifo 约束区合规未审。
- 云端 DashScope qwen 与现场 vLLM qwen 量化/采样/思考默认
  可能不同，云端数字不结转现场验收。
- 多 agent M0/M1/M2/M3/M4 只验证了信封/收单 schema、data_class 派单
  拒绝、幂等、主会话摘要有界、case 台账双关闭路径/保留
  规则/重启恢复、审查 advisory 派单/findings 校验/分诊
  入队、调试 agent 证据引用与假设校验，以及 KV 加权并发
  令牌与排队（均为脚本化 case，零模型成本）；真实子 agent
  派单接线、真实 TraceWeave/harness/MCP 接缝、harness/GPU
  接线、现场总 KV 容量、审查 findings 质量与墙钟增量实测、
  真实收单分布下的台账沉入与主会话固定开销实测未跑，32K
  主会话目标仍是待验证量级，先只计量不设限。
