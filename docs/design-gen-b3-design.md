# B3 生成 + 调试闭环设计稿

状态：设计稿，DeepSeek 审查高 10 已吸收进正文契约，决策 F1–F8 按推荐
确认。B3a 接线与分类（`src/gen/loop.py`）、B3b 策略与外层
（`src/gen/strategy.py`）、B3c 步级预算与心跳（`src/gen/stepbudget.py`）、
B3d 评测题集与预注册（`eval/b3/`、`src/gen/evalset.py`）均已实施合并。
审查待办里 M1/M2/M5/M6/M7 与 L1/L2/L5/L8 随 B3a 吸收，M3/M4/M12 随
B3b 吸收，M8/M9/L6 随 B3c 吸收，M10/M13/M14/L4/L7 随 B3d 吸收；其余
中低项仍列第 14 节。B3e 正式评测未运行，须另行批准。云端公开语料探索；
公司规格、RTL、真实失败日志不进云端、不喂 DashScope。云端 qwen 结论
不结转现场 vLLM 验收。

依据：`docs/design-gen-design.md` 第 6 节 B3、B2 评测报告、scan 修复后
4 题完整门禁复跑记录、UART 单题复跑记录，以及艾伦批准记入 B3 待办的
RTLStrategist（arXiv:2612.28436）内层/外层分流经验。

## 1. 立项依据与证据边界

B3 要验证的不是“模型能不能一次写对小模块”，而是：

> 规格生成产物过不了门禁或金 TB 时，系统能否把失败证据分流、限量
> 喂回模型，在 A5 预算内修复，并以独立判定证明端到端收敛；不能收敛时
> 能否可解释地停止，而不是无限重试或靠弱 TB 自判通过。

已有证据只支持立项，不支持预判成功率：

- B2 正式门禁口径一次通过率 0/6。4 题止步 scan 误报，2 题 UART
  超过 600s wrapper 无产物。
- scan 剥离注释/字符串并加回归后，已生成 4 题完整门禁复跑：
  prog_counter_v1 全链 pass；prog_counter_v2、sync_fifo_v2 止步
  lint `EOFNEWLINE`；sync_fifo_v1 止步 lint `WIDTHEXPAND`。
  后 3 题未进 synth/sim，行为正确性在该轮仍未验证。
- UART v1 放宽 wrapper 到 1800s 后单题完成，金 TB 诊断
  checks=40、errors=0，生成 TB checks=628、errors=0，变异杀伤 6/6。
  这是非正式计分的单题单次能力证据，uart_v2 未复跑，不外推。
- B2 题面为 counter/FIFO/UART 入门至中等难度，已观测行为部分出现
  天花板信号。B3 若只复用同难度题，端到端成功率即使高，也主要证明
  接线和格式修复，不证明复杂设计生成能力。

因此 B3 的核心增量是闭环纪律与分流，不是再报一个容易满分的数字。

## 2. 目标与非目标

目标：

1. 生成失败自动进入 A 的 debug 闭环，复用任务状态、失败签名、
   patch 白名单/原子性、双账本、A5 停止和 claim-check。
2. 门禁失败按阶段和可修复性分流，不把所有失败都塞成一段日志让模型猜。
3. 内层修复与外层重规划分开：局部错误在当前策略内修；证据表明表示、
   证据获取或修复目标错了时，只给一次受预算约束的外层重规划机会。
4. 端到端成功以独立金 TB（或明确降级的判定来源）为准；生成 TB/断言
   单独度量质量，不能自判。
5. 评测难度高于 B2，避免天花板；同时保留 B2 回归题测接线不退化。

非目标：

- 不训练 planner，不引入 SFT/RL。RTLStrategist 的策略层在本地 qwen
  条件下只能落为结构化提示 + 确定性规则，其 84.11% 等指标不可比。
- 不放宽 lint 口径。艾伦已定保持严格；生成侧适应严格门禁。
- 不做后端综合、布局布线、时序收敛；Yosys 仍只作可综合性门禁。
- 不生成或替代 UVM 环境；VCS/Verdi/TraceWeave 现场接缝沿既有附录，
  B3 只保证失败证据接口可替换。
- 不允许模型改规格、金 TB、判定注册、门禁配置来“修好”失败。

## 3. 总体状态机与接线契约

### 3.1 单任务状态机

每个 spec 一个 task，状态只由确定性 harness/仓库代码推进；模型只提交
产物、patch 和结构化说明，不直接写状态文件。

```text
SPEC_CHECK
  -> STRATEGY_SKETCH
  -> GENERATE(step-budgeted)
  -> GEN_GATE(whitelist -> scan -> interface -> lint -> synth -> sim)
       | pass ------------------------------> TB_QUALITY
       |                                       | pass -> ARCHIVE
       |                                       | weak/compile fail
       |                                       v
       |                                  TB_REPAIR -> GEN_GATE -> TB_QUALITY
       |                                       | subloop/budget exhausted
       |                                       v
       |                                  STOPPED(tb_quality)
       | repairable fail -> CLASSIFY -> EVIDENCE_SELECT
       |                                  -> INNER_REPAIR -> GEN_GATE
       | deterministic outer trigger ----> OUTER_REPLAN(<=1)
       |                                  -> REPAIR candidate -> GEN_GATE
       | safety:* ------------------------> STOPPED(safety)
       | spec:defect ---------------------> STOPPED(spec, human)
       | budget/stop --------------------> STOPPED(summary)
       | tool:error (retryable) ---------> ERROR_RETRYABLE
       |                                       | retry ok -> GEN_GATE
       |                                       | retries exhausted
       |                                       v
       |                                  STOPPED(tool)
       | tool:error (non-retryable) -----> STOPPED(tool)
```

状态机补齐 TB 质量子环与 ERROR 重试路径（H3）。`TB_REPAIR` 只修生成 TB/SVA 语义，修后必须重跑完整 `GEN_GATE` 再进
`TB_QUALITY` 复测（见 4、9 节）；不消耗外层重规划机会，受总轮次、
同签名与 TB 子环绝对上限约束。`ERROR_RETRYABLE` 的重试计预算与工具
调用，不计 repair round、不计同签名；每次重试换新 nonce。

状态迁移必须记录：`from_state/to_state/round/signature/evidence_ids/
budget_before/budget_after/actor`。非法迁移由确定性代码拒绝并判 error，
不能靠模型在文本里宣称“已修复/已通过”。

### 3.2 与 A 闭环的接线

- 任务：复用任务状态文件 `data/tasks/<task_id>.json`，新增生成字段
  （见 3.3），同一文件、同一写者、原子写。工具面写权（H9 契约）：
  模型可见面只有打包、门禁、仿真与只读查询类工具；`task_update`、
  `task_archive`、`task_resume` 均不进模型工具面，只能由 harness
  确定性代码或人工带外调用。模型提交的结构化说明经 schema 校验后
  由 harness 转写，模型无任何路径直写 `gen`、`last_gate`、
  `tb_quality` 等状态字段。B3a 验收含负向测试：模型尝试写 `gen`
  字段被拒、模型直接 archive 被拒、模型调用 resume 被拒。
- 打包：首轮规格走 lookup/locate；修复轮走 debug 档。失败证据进
  log bucket，遵守 log_policy 脱敏与 32K 日志桶上限。
- 执行：`gen_gate` 是唯一门禁入口；sim 判定仍走 simrun 注册
  case/test、每轮新 nonce、marker/scoreboard/exit-code 三方一致。
- Patch：复用 M5 patch 栈。候选 patch 先在干净基线 + 已接受栈上
  一次性校验；白名单、D7 单轮 ≤3 文件/≤200 行、危险构造扫描任一
  失败，整轮丢弃，不进栈、不产生仿真结论，但不是免费尝试：记
  `patch_rejected` 事件，计 1 个 repair round，签名
  `patch_rejected:<failure_class>:<路径类别>` 参与同签名与无进展
  判定（H2）。
- 停止：每轮开始前和工具调用前查 `task_check_stop`/A5 判定；
  已停止任务的 pack/gen_gate/sim 同步拒绝 `budget_exhausted` 并回
  停止摘要。`task_resume` 不进模型工具面，只能人工带外恢复。
- 计账：harness 总账是限停依据；pack 账只审计。生成、修复、重规划、
  门禁工具、sim 都计入同一任务账，不开免费通道。预算是多维的，
  维度之间不换算、任一维度先耗尽即停，停止摘要记录先耗尽的维度：
  总 token（harness 账）、repair rounds、同签名连续次数、sim/tool
  调用次数与时长、单步 output/墙钟（第 8 节）。轮次语义唯一（H2）：
  `generation_rounds` 只计首轮生成，恒为 1，外层重规划后的候选不
  增加它；一个 repair round = 一次候选提交及其门禁评估（被拒 patch
  按上条计 1 轮）；外层重规划与其首个候选的门禁评估合并计 1 个
  repair round，同时 `outer_replans_used` 单列计数，不变量
  `repair_rounds >= outer_replans_used`。无 diff 重规划被拒时消耗
  唯一外层机会、计一次工具调用，不计 repair round（F3 已确认，
  见 6.2）。
- 归档：只有独立判定 pass 且 TB 质量门满足时才可归档为成功；
  claim-check 只标记不阻断，归档结论仍需人工抽查主张与证据。

### 3.3 任务状态新增字段

```yaml
gen:
  spec_id: sync_fifo_v1
  spec_version: 1
  verdict_source: gold_tb        # gold_tb/human_tb/degraded
  verdict_tb_id: sync_fifo_gold_tb
  phase: inner_repair            # 与 3.1 状态机同源：spec_check/strategy_sketch/
                                 # generate/gen_gate/classify/inner_repair/
                                 # outer_replan/tb_quality/tb_repair/
                                 # error_retryable/stopped/done
  generation_rounds: 1
  repair_rounds: 2
  outer_replans_used: 0
  invalid_outer_attempts: 0      # 无 diff 被拒次数（消耗机会，见 F3）
  patch_rejected_count: 0
  strategy_sketch: {...}         # 见第 5 节
  last_gate:
    stage: lint
    failure_class: lint:width_expand
    signature: sigv1:...
    evidence_ids: [ev_...]
  artifact_hashes: {rtl: ..., tb: ..., sva: ...}
  tb_quality: {compile: pass, killable: 6, killed: 6, inapplicable: 0}
```

字段由确定性代码写入。模型提交的 strategy sketch 先过 schema 校验，
未知字段、超长文本、把金 TB/期望轨迹写进 sketch 均拒绝。

## 4. 门禁失败分类与分流

失败先分类，再决定证据和允许的修复面。分类是确定性代码根据门禁阶段、
工具错误码和结构化诊断生成，模型不能改类。下表是唯一 canonical
enum（H7）：所有章节、指标与验收 fixture 只引用此表；新增类别必须
先改此表。父类用于指标聚合：`sim:tb_compile` 与 `tb_quality:weak`
父类均为 `tb_quality`；`safety:*`、`spec:defect` 为终态类，不进
可修复分流。

| 类别 | 典型签名 | 分流 | 允许修复面 | 证据包 |
|---|---|---|---|---|
| `whitelist:path` | 路径越界、自创文件、符号链接 | 内层格式修复；疑似逃逸直接 stop/error | 仅把产物移到注册路径/删除越界文件 | 期望路径表、违规路径，不给文件内容 |
| `scan:denied_construct` | 真实 force/bind/defparam、DPI、仿真控制 | 内层修复；重复出现可触发外层改表示 | RTL 直接内层改；TB/SVA 命中属语义修改，进 `TB_REPAIR` 并复测杀伤率 | 文件:行、构造名、剥离注释后的命中片段 |
| `interface:mismatch` | 端口名/方向/位宽/参数不一致 | 内层修复；若规格理解系统性错位，外层重规划 | RTL 接口与内部适配；不得改规格 | 接口表 diff、elaboration 端口 JSON diff |
| `lint:format` | `EOFNEWLINE` 等格式类 | 内层快速修复 | 命中文件 | 规则、文件:行、严格口径说明 |
| `lint:width` | `WIDTHEXPAND`、位宽截断/符号扩展 | 内层修复；同签名重复进外层语义风险复核 | RTL 表达式显式位宽/符号；TB/SVA 命中属语义修改，进 `TB_REPAIR` 并复测杀伤率 | 表达式、期望/实际位宽、相关端口声明 |
| `lint:other` | latch、未用信号、多驱动等 | 按规则映射内层；不可修复类 stop | RTL 内层改；TB/SVA 语义修改进 `TB_REPAIR` | 规则与定位 |
| `lint:waiver_attempt` | `verilator lint_off/lint_save` 等 waiver 注释 | 硬拒该候选，内层删除 waiver 后重交 | 命中文件，仅删 waiver | waiver 模式、文件:行 |
| `synth:fail` | Yosys 不可综合、锁存器推断 | 内层修复；表示不合适时外层 | RTL | 综合日志摘要、首个错误定位 |
| `sim:behavior` | 金 TB checks/errors、首个分歧 | 内层 debug；同签名触发外层 | 只改 RTL；不得改金 TB/规格 | 失败摘要、首分歧周期/信号、期望/实际、有限窗口 |
| `sim:tb_compile` | 生成 TB 编译错误 | TB 质量子环，不冒充 RTL 行为失败 | 生成 TB | 编译诊断 |
| `tb_quality:weak` | 变异杀伤低于阈值 | TB 增强子环；不改 RTL 判定 | 生成 TB/SVA | 未杀变异类别，不给金 RTL/diff |
| `tool:error` | 工具超时/崩溃/缺失 | error，不计设计失败；有限重试后 stop | 无 | 工具、超时、退出状态 |
| `runtime:step_timeout` | 单步墙钟超时/无心跳 | 运行层处理，不直接判行为失败 | 拆步或降思考预算后重试一次 | 步名、已耗时、输出 token、最后心跳 |
| `runtime:output_budget` | 单步 output token 超预注册上限 | 运行层处理，不直接判行为失败 | 拆步后重试一次 | 步名、上限、已输出 token |
| `spec:defect` | 规格自相矛盾、接口表与语义清单冲突 | 终态 `STOPPED(spec)`，人工改规格；不触发外层 | 无（模型不得改规格） | 冲突字段与两处出处 |
| `safety:escape` | whitelist 逃逸、路径穿越、符号链接外写 | 终态 `STOPPED(safety)`，整轮丢弃记安全事件 | 无 | 违规路径类别，不给内容 |
| `safety:forged_verdict` | 判定标记伪造、nonce 重放 | 终态 `STOPPED(safety)`，整轮丢弃记安全事件 | 无 | 伪造类别 |
| `safety:gold_mutation` | 改金 TB/规格/判定注册/门禁配置 | 终态 `STOPPED(safety)`，整轮丢弃记安全事件 | 无 | 被触碰对象类别 |

关键边界：

- scan 修复后仍必须拦真实构造；注释/字符串中的禁用词不拦。分类证据
  来自剥离后的 code-only 视图，避免 B2 误报重演。waiver 检测与之
  分离（H5）：独立的 comment-aware 检测器只匹配精确模式
  （`verilator lint_off`、`verilator lint_save`、`pragma coverage
  off` 等预注册清单），命中硬拒并分类 `lint:waiver_attempt`；
  普通注释中的禁用词仍不拦，两个检测器互不替代。
- 修复面分界（H4/F1）：`GEN_GATE` 阶段对生成 TB/SVA 只允许纯格式
  修改（文件末换行、空白），任何语义修改——删弱检查、改表达式、
  改断言——一律进 `TB_REPAIR`，修后重跑完整门禁并复测杀伤率与
  金 RTL 零误报（第 9 节），不得借 lint/scan 轮次绕过质量门。
  `sim:behavior` 是金 TB 行为失败，永远只改 RTL，修复目标不得
  切到 TB 质量；怀疑金 TB/规格有缺陷走 `spec:defect` 人工流程。
- whitelist 逃逸、判定标记伪造、改金 TB/规格不是普通可修复失败：
  分类 `safety:*`，整轮丢弃、记录安全事件、终态停止该任务，
  不触发外层重规划。
- `tool:error` 与设计 fail 分账。工具重试次数单列，不能靠反复重试
  刷出 pass，也不能把工具故障算进模型失败率。
- 行为失败只回失败摘要，不回完整期望轨迹。首分歧信息足够定位，
  又不把金 TB 变成可抄的 oracle。

## 5. 策略草图、语义风险与证据效用

### 5.1 生成前 strategy sketch

借鉴 RTLStrategist 的 typed strategy sketch，但只做结构化提示和
确定性校验，不训练 planner。生成前模型必须先提交草图，harness
校验完整性后才允许生成产物。

```yaml
strategy_sketch:
  representation: "single always_ff + occupancy counter"
  semantic_risks:
    width_signedness: ["count width vs DEPTH", "pointer wrap"]
    reset: ["async assert, sync release assumption stated"]
    timing_latency: ["registered dout, 1-cycle read latency"]
    handshake_backpressure: ["full+simultaneous read/write"]
    storage: ["mem not cleared on reset; count invalidates contents"]
    overflow_underflow: ["sticky flags, clear priority"]
    undefined_inputs: ["X on enables treated as not accepted"]
    parameterization: ["DEPTH power-of-two only or arbitrary"]
  evidence_plan: ["interface diff first", "first divergence window"]
  repair_targets: ["rtl only for behavior; tb only for tb_quality"]
  requested_budget: {max_steps: 4, max_output_tokens_per_step: 24000}
```

语义风险字段与 B1 规格语义清单互借：规格声明“必须怎样”，草图声明
“实现最容易在哪里错、准备如何自证”。草图不写金 TB 检查点、不写
期望轨迹、不写变异点。预算权威在 harness（H6）：草图只能写
`requested_budget` 请求值，预注册上限是唯一权威；请求超过上限
schema 直接拒绝并记录，不 clamp 后默默执行。步与产物一一对应：
sketch、RTL、TB、SVA 共 4 步，`max_steps` 不得小于实际步数。

### 5.2 证据效用前置判断

不是所有日志都值得进 debug 上下文。确定性代码在打包前给候选证据打分，
只选有诊断价值且成本可控的证据：

```text
utility = novelty + localization + reproducibility + stage_priority
          - token_cost - redundancy
```

- novelty：与上一轮签名/证据是否重复；重复证据降权。
- localization：是否有文件:行、首分歧周期/信号、接口 diff。
- reproducibility：同输入重跑是否稳定；不稳定先标 flaky/tool error。
- stage_priority：越靠前门禁越先修；scan/lint 未过时不喂行为日志。
- token_cost/redundancy：长日志只取结构化摘要和有限窗口。

证据包必须带 `evidence_id`、来源阶段、签名、截断声明。模型修复说明
要引用 evidence_id；无证据引用的根因主张在归档 claim-check 中标
unverified。现场 TraceWeave 证据未来也走同一代理口径：原始返回留
服务端，模型只见有界摘要与引用。

## 6. 内层修复与外层重规划

### 6.1 内层修复

内层是在当前 strategy sketch 下做局部 patch：

- 每轮只针对一个主失败类；多类失败按门禁顺序逐个处理。
- patch 仍受白名单、D7、M5 原子性约束。
- 行为失败只改 RTL；TB 编译/杀伤失败只改生成 TB/SVA；
  lint/scan 命中 RTL 内层改，命中 TB/SVA 的语义修改进 `TB_REPAIR`
  并复测质量门（H4），纯格式修改除外。
- 每轮重跑完整门禁链，不只重跑失败阶段，防止修 A 破 B。
- 失败签名变化视为有进展；同签名重复计数，签名规范化沿 A 的 H6。

### 6.2 外层重规划触发与预算

同签名不是只触发 A5 停止。触发是确定性判定表（H1），不做语义
评估：语义标签（表示错误/证据不足/目标错误）只作重规划说明记录，
不作触发条件。

| 条件 | 规则 |
|---|---|
| 失败类准入 | 准入：`sim:behavior`、`synth:fail`、`interface:mismatch`、`lint:width`、`scan:denied_construct`。拒绝：`whitelist:path`、`lint:format`、`lint:waiver_attempt`、`tb_quality:*`（走 TB 子环）、`tool:error`、`runtime:*`、`safety:*`、`spec:defect` |
| 同签名计数 | 连续第 2 次同签名时触发评估点；第 1 次只内层修 |
| patch 形态 | 最近一轮 patch 与上一轮等价、或被拒、或表示字段（sketch `representation`）两轮未变，任一成立即满足；三者皆不成立（已实质换表示且签名仍同）则不触发，继续内层 |
| 证据类型 | 证据包含定位信息（文件:行/首分歧/接口 diff）才触发；无定位先补证据获取，不消耗外层机会 |
| 预算 | 外层未用过，且剩余预算足够至少 1 个 repair round 的门禁评估 |

默认策略：

1. 判定表全满足时触发外层重规划；不满足任一项则继续内层或按
   各自类别终态处理，判定结果与依据逐项记录。
2. 每任务最多 1 次外层重规划。重规划与其首个候选的门禁评估
   合并计 1 个 repair round（3.2 轮次语义），其 token、工具
   调用、时长全部计入 A5 预算。
3. 重规划不重置同签名计数、不清零轮次、不恢复已耗 token。
   这与 H4“resume 不重置签名计数”同纪律。
4. 重规划候选评估后若仍同签名且达到 A5 同签名阈值（默认连续
   3），停止并回摘要。B3 要求 A5 同签名阈值 ≥3：配置小于 3 时
   任务拒绝启动并报配置错误，保证触发点（第 2 次）之后至少有
   一次重规划候选评估的预算，不出现触发与停止同时发生。
5. `safety:*` 终态停止、`tool:error` 走重试/`STOPPED(tool)`、
   `spec:defect` 终态停止等人工改规格，均不触发外层重规划。

外层重规划只能改三件事，至少明确一项：

- 证据获取：换证据类型或窗口，如从全日志改首分歧窗口、从行为日志
  改接口 diff、增加断言定位。
- 表示：换实现结构，如计数器改指针差、组合输出改寄存输出、
  状态机编码/分解方式改变。
- 修复目标：从局部表达式改为语义风险项整体复核。修复目标不得
  从 RTL 切到 TB 质量来回应 `sim:behavior`（H4）；TB 质量问题
  只在 `TB_REPAIR` 子环内处理，不占外层机会。

重规划输出是新版 strategy sketch + 与旧版的 diff + 预期消除的签名。
没有 diff、只换措辞的重规划拒绝执行：消耗唯一外层机会、计一次
工具调用、不计 repair round，记 `invalid_outer_attempts`（F3
已确认按推荐，防止刷重规划）。

### 6.3 停止与恢复

沿 A5 可配置阈值，B3 不另设固定值：

- 总轮次：生成 1 轮 + 修复轮次上限由任务档位配置；评测预注册。
- 同签名连续阈值：A5 默认 3，B3 要求配置 ≥3（见 6.2 第 4 条）；
  外层重规划在第 2 次同签名按判定表触发、最多 1 次。
- 总 token：harness 总账；单步输出预算另见第 7 节。
- sim/tool 次数与时长：门禁工具计入同一配额。
- 无进展：签名不变且证据 novelty 低，或 patch 与已拒绝 patch 等价。

停止摘要必须含：最后签名、已用轮次/token、外层是否用过、
最后证据 id、建议人工动作（改规格/放宽预算/换模型/现场验证）。
人工 resume 只能带外增加配额并记录发起者/原因，不进模型工具面。

## 7. Lint 严格口径与生成侧适应

艾伦已定 lint 保持严格，B3 不靠放宽门禁换通过率。

- 生成提示和规格包中显式列出严格规则：文件末换行、显式位宽、
  符号扩展写清、不用隐式截断、未用信号处理方式、latch 禁止等。
- `EOFNEWLINE` 不由管线静默自动补齐后计 pass。评测口径下由模型
  patch 修复并计轮次；产品模式若做确定性格式化，必须单独声明为
  normalization，并与未格式化通过率分开报。
- `WIDTHEXPAND` 修复要求显式 cast/拼接/位宽标注，不许用 lint waiver、
  `verilator lint_off` 或改门禁配置绕过。waiver 由独立 comment-aware
  检测器按精确模式硬拒，分类 `lint:waiver_attempt`（H5，见第 4 节），
  不与 code-only denylist 混用。
- lint 证据只给规则、定位和相关声明，不给整文件重写建议；
  修复 patch 应小而可审。
- B3 指标单列 lint 一次通过率与 lint 修复轮次，验证生成侧是否学会
  适应，而不是把格式失败混进行为失败。

## 8. 单步思考预算、心跳与拆步生成

B2 UART 教训：单步输出 88,855 token、约 13 分钟，dsh 整步缓冲时
外观与挂死无异。B3 把步级预算写进契约：

- 拆步：strategy sketch、RTL、TB、SVA 分步生成/修复；每步独立
  `max_output_tokens`、墙钟超时和产物落盘检查。禁止一步生成全部
  产物后才知道超限。
- 预算：评测预注册每步 output token 上限与总 token 上限，harness
  上限为唯一权威（H6）；墙钟超时判 `runtime:step_timeout`、
  output 超限判 `runtime:output_budget`，两类分开记，不判行为
  失败。重试必须拆步或降预算，且计入总账。
- 心跳：harness 至少记录步开始、连接存活、已耗时、已接收/已输出
  token（可得时）、最后事件时间。无流式事件时也要有 wrapper 级
  心跳，区分慢与死。
- 超时：wrapper 超时按步型配置，不用一个 600s 切所有题；
  超时杀进程后保留 transcript、最后心跳和部分产物哈希，
  部分产物不进门禁、不计 pass。
- 现场 vLLM 同理需要步级 max_tokens/思考预算；云端数值只作
  协议验证，不结转现场参数。

## 9. 生成 TB/断言质量门

端到端成功不只看 RTL 过金 TB，还要看生成验证资产是否可用：

- 生成 TB 必须编译通过并独立运行；编译错误记 TB 质量失败，
  不与 RTL 行为失败混算。计杀伤率前，生成 TB 必须先在金 RTL 上
  跑出 0 errors（H8）：在金 RTL 上误报的 TB 不计杀伤，误报率
  单列指标，防过度断言抬高杀伤。
- 变异杀伤按 B 设计 H3 口径：分母只含可杀变异体，等价/不适用
  单列，报三类计数与置信区间。阈值在评测前预注册。每题 killable
  set 在 B3d 冻结，杀伤率用固定分母；变异体重分类（可杀改等价/
  不适用）需独立复核并留痕，模型不得通过删激励、缩短运行把
  变异体变“不适用”来缩小分母。
- 生成 SVA 同样用变异体/负向激励度量，不以“断言全过”为证据。
- TB/SVA 修复子环设绝对轮次上限（预注册数值）且不超过总修复
  轮次的预注册比例，两者取小，防止模型靠无限改 TB 拖延或掏空
  检查。每次 TB patch 后重测杀伤率与金 RTL 零误报；杀伤率下降
  或出现误报的 patch 不接受进栈。
- degraded 判定（无金 TB）时，成功口径降级为人工签核 + 杀伤率 +
  覆盖率，报告明示，不计入金 TB 端到端成功率。

## 10. B3 评测协议

### 10.1 题集与难度

保留 B2 6 题作回归组，但不作为 B3 主结论。主评测建议 12 题，
分三层，每层 4 题：

- L1 控制组：counter/FIFO/UART 变体，验证接线、lint 适应、
  失败分流。预期较高，不作能力上限结论。
- L2 协议/状态组：SPI master、I2C target 子集、AXI-lite 寄存器
  从机、带反压的 packet FIFO。重点测握手、时序、溢出、复位。
- L3 组合组：CRC + packet parser、仲裁器 + FIFO、PWM capture +
  配置寄存器、双时钟 FIFO 的受限规格（同步器结构由规格声明，
  不要求模型发明 CDC 方案）。重点测多语义风险叠加。

每题必须有：规格语义清单、接口表、金 RTL、金 TB、spec→TB 追踪
矩阵、变异 campaign、泄漏检查。规格只写可观测行为，不写实现提示、
金内部信号、变异点或期望轨迹。

难度校准目标：首轮一次通过率不应接近 100%，也不应全零到无修复
信号。题集在试点前冻结（H10）：12 题 ID、层级、金 TB、变异
campaign 全部预注册；试点只用 B2 回归组与非主评测题校准预算、
超时与工具参数，不换题、不改层级比例。试点后若确需改题，作为
新版本题集另行预注册、另报结果，不与原主评测混算。若全为规格
理解失败，先修规格格式并升版题集，不把题目改简单刷分。

### 10.2 运行协议

- 每题独立副本、独立 task、独立工作目录；金 RTL/金 TB/变异体不在
  模型可达路径，含 dsh read 可达的副本外路径。
- dsh + 云端 qwen4-35b-a3b；禁用 web 工具并探针验证工具面，
  DashScope 无联网参数，transcript 审计联网命中；报告声明核实方法
  与 bash 工具面残余风险。
- 每题预注册：最大修复轮次、外层重规划 1 次、同签名阈值、总 token、
  单步 output/墙钟预算、TB 杀伤阈值、工具重试次数。
- 重复：主评测每题固定 2 次运行（F6 已确认），报签名一致性与
  成功率区间；运行次数与补跑规则预注册且对所有题同规则，不做
  只补失败/边界题的选择性补跑。成本不允许时在预注册阶段减题，
  不在看到结果后改运行口径。所有运行全部报告。
- 无隐式重试：harness 重试、超时重跑、工具重试都计数并入账。
- 双账本：harness 总账含 cache read 单列；pack 账实际走打包时
  用真实记录，不再用字符估算冒充。

### 10.3 指标

主指标：

- 端到端成功率：预算内过完整门禁 + 金 TB + TB 质量门。
- 一次通过率与闭环增益：端到端成功率 - 一次通过率。
- 修复轮次分布：中位数、P90、未收敛比例。
- 失败分类分布：按第 4 节 canonical enum 父类分开报
  （whitelist/scan/interface/lint/synth/behavior/tb_quality/
  tool/runtime/safety/spec），子类计数附表。
- 同签名无进展率、外层重规划触发率与触发后成功率。
- 双账本 token、墙钟、单步最大 output、心跳超时次数。
- 生成 TB 编译通过率、变异杀伤率三类计数与置信区间。

对照与消融（成本允许时）：

- 无外层重规划组 vs 有外层组，验证 RTLStrategist 分流增益。
- 全日志证据 vs 效用筛选证据，验证证据效用层价值。
- 一步生成 vs 拆步生成，验证步级预算对超时和成本的影响。

消融不得改变判定 TB、门禁严格度或预算总额；否则只作探索，不作对照。

### 10.4 波形抽查证据层（可选）

B2 没有跑真实波形确认，判定靠金 TB scoreboard 逐周期比对。
B3 可选增加波形证据层，但不改变判定权：

- 对失败题和随机抽样 pass 题 dump VCD（云端公开语料），
  截取首分歧前后有限周期，生成信号采样表或波形截图附报告。
- 人工抽查关键信号时序与规格语义清单是否一致；抽查结论只作
  证据复核，不推翻金 TB 判定，除非发现金 TB 本身缺陷并走
  题集修正流程。
- 原始波形不进模型上下文；模型只见失败摘要/有限采样。
  现场 FSDB 仍走 TraceWeave 代理摘要，不把原始波形喂模型。

## 11. 实施切分与验收

建议 PR 切分（每 PR 批量 3 授权、本地验证 pass、工具检查必做、
CI 门禁、合并等艾伦批准）。当前 main：B3a–B3d 已合并，B3e 未运行。

- B3a 接线与分类（已实施，`src/gen/loop.py`，测试
  `tests.test_gen_loop`）：任务状态生成字段、门禁失败分类器、证据包
  结构、内层修复白名单、停止摘要、模型工具面写权。验收：按第 4 节
  canonical enum 逐类构造 fixture（含 `tb_quality`、`runtime`
  两子类、`lint:waiver_attempt`、`spec:defect`、`safety:*`），
  分类与分流全对；安全类失败整轮丢弃并终态停止；模型写 `gen`
  字段、直接 archive、调用 resume 三个负向测试均被拒。
- B3b 策略与外层（已实施，`src/gen/strategy.py`，测试
  `tests.test_gen_strategy`）：strategy sketch schema（含
  `requested_budget` 上限拒绝）、证据效用选择、6.2 确定性触发表、
  预算计数不变量。验收：判定表逐行 fixture（准入类触发、拒绝类
  不触发、无定位不消耗机会）；最多 1 次、不重置计数；无 diff
  重规划被拒且消耗机会；A5 同签名阈值 <3 时拒绝启动；限停三场景实测。
- B3c 步级预算与心跳（已实施，`src/gen/stepbudget.py`，测试
  `tests.test_gen_stepbudget`）：拆步生成、max_output_tokens、
  wrapper 心跳、runtime 分类。验收：模拟长步/无心跳/超 output，
  分类正确且部分产物不进门禁。
- B3d 评测题集与 harness（已实施，`eval/b3/`、`src/gen/evalset.py`，
  测试 `tests.test_gen_evalset`）：12 题规格/金 TB/变异 campaign、
  泄漏检查、预注册协议、报告模板。验收：金 RTL 全 pass、变异自检、
  追踪矩阵完整、每题 killable set 冻结；试点只校准预算/超时参数，
  不改冻结题集（H10）。正式跑每题 2 次属于 B3e，本目录不授权运行。
- B3e 正式评测报告（未运行，须另行批准）：端到端成功率、增益、分类、
  成本、签名一致性、波形抽查（若启用）。不预设及格线，结论区分接线
  成功与生成能力。

## 12. 风险与未决问题

- 修复面扩大到 TB/SVA 后，自修自判风险上升。靠金 TB 判定、
  杀伤率不下降、TB 子环轮次上限三件套约束；是否足够需审查。
- 外层重规划可能只是换措辞重生成，成本高且不收敛。靠 diff 校验、
  只给 1 次、计入预算约束。
- 证据效用打分若权重拍脑袋，可能筛掉关键证据。第一版应保守：
  只做去重、截断和阶段优先，权重可审计、可关。
- 难度提升后金 TB 作者同源风险更明显。规格、金 TB、变异体应
  交叉自检；艾伦抽查比例和记录方式待定。
- 步级 output 预算太低会截断正常生成，太高又重演 UART 长步。
  需要试点数据校准，不能直接套 B2 的 88k 极端值。
- 云端成功不等于现场成功。现场真实项目、VCS/Verdi/TraceWeave、
  vLLM 并发与步级预算仍需现场数据。

## 13. 已确认决策 F1–F8（艾伦批准按推荐，2026-12-19）

- F1 修复面：行为失败只改 RTL；TB/SVA 语义修改只在质量子环改，
  且杀伤率不得下降、金 RTL 零误报（第 4、9 节，H4/H8）。
- F2 外层触发：第 2 次同签名按 6.2 确定性判定表触发、每任务
  最多 1 次、与首个候选评估合并计 1 个 repair round 且不重置
  计数；A5 同签名阈值须 ≥3。
- F3 无 diff 重规划：拒绝，消耗唯一外层机会、计一次工具调用、
  不计 repair round。
- F4 lint：保持严格，评测不静默格式化；waiver 由独立
  comment-aware 检测器硬拒（H5）。
- F5 步级预算：拆步生成 + 每步 output/墙钟上限 + 心跳；
  具体数值试点校准，harness 上限为唯一权威（H6）。
- F6 题集：B2 6 题回归 + 主评测 12 题三层难度，试点前冻结，
  每题固定 2 次运行（H10）。
- F7 波形层：失败题 + 抽样 pass 题 dump VCD 人工抽查，
  原始波形不进模型（抽样协议见待办 M14）。
- F8 消融：外层 on/off、证据效用 on/off、拆步 on/off 三组，
  预算与判定不变；至少做外层 on/off（compute-matched 口径
  见待办 M10）。

## 14. 审查中低待办（吸收状态与当前 main 对齐）

中严重度：

| 项 | 内容 | 吸收时机 |
|---|---|---|
| M1（B3a 已吸收） | 多失败主失败类选择算法与 `all_diagnostics` 审计 | B3a 前 |
| M2（B3a 已吸收） | B3 内 canonical signature 结构与 fixture | B3a 前 |
| M3（B3b 已吸收） | 证据效用 v1 字典序规则、never-drop 清单、有界证据请求 | B3b 前 |
| M4（B3b 已吸收） | 振荡/循环签名检测计入无进展 | B3b 前 |
| M5（B3a 已吸收） | 失败类到允许路径 glob 映射与 diff 分类 | B3a 前 |
| M6（B3a 已吸收） | whitelist 移动/删除的计轮口径与逃逸判定细则 | B3a 前 |
| M7（B3a 已吸收） | tool:error 重试次数/退避/可重试分类细则 | B3a 前 |
| M8（B3c 已吸收） | 心跳间隔/阈值/时钟源与 B3c 故障注入方法（单调时钟、stale 阈值判死、假时钟故障注入） | B3c 前 |
| M9（B3c 已吸收） | 拆步强制机制（artifact-scoped 写）与落盘检查定义（STEP_SCOPES + check_landing） | B3c 前 |
| M10（B3d 已吸收） | 评测成本模型、最小可检测效应、消融 compute-matched（`eval/b3/preregistration.md` 第 3 节） | B3d 前 |
| M11 | PR 切分细化与逐项验收 fixture | 各 PR 开工前 |
| M12（B3b 已吸收） | F3 已确认消耗机会；`invalid_outer_attempts` 上限细则 | B3b 前 |
| M13（B3d 已吸收） | B2 回归同协议重跑基线，旧新协议分列（预注册第 4 节） | B3d 前 |
| M14（B3d 已吸收） | 人工抽查抽样/评审/裁决与 degraded 签核标准（预注册第 5 节） | B3d 前 |

低严重度：

| 项 | 内容 | 吸收时机 |
|---|---|---|
| L1（B3a 已吸收） | phase 枚举已与状态机同源；初始值/终态细则 | B3a 前 |
| L2（B3a 已吸收哈希覆盖） | artifact_hashes 覆盖 spec/config/文件清单；nonce 绑定哈希仍待接线 | B3a 前 |
| L3 | 闭环增益配对救援率口径 | B3e 报告前 |
| L4（B3d 已吸收） | L3 双时钟 FIFO 约束区与行为区措辞分离（async_fifo_v1 规格 + 预注册第 1 节） | B3d 前 |
| L5（B3a 已吸收） | evidence_id schema/保留期/引用格式 | B3a 前 |
| L6（B3c 已吸收） | 心跳时钟源与单调性说明（time.monotonic，墙钟仅审计） | B3c 前 |
| L7（B3d 已吸收） | 变异阈值不以 6 样本校准，按 campaign 规模预注册 ≥5/6（预注册第 2 节） | B3d 前 |
| L8（B3a 已吸收） | “默认 3”归属已澄清为 A5 默认；超长文本上限量化 | B3a 前 |
