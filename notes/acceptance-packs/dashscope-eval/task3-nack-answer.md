<reasoning>
我们需要回答用户中文请求。任务3：Controller NACK handling，要求三个小节：查规格、定位代码、下一步建议。必须每条事实带打包材料中的引用 path:start-end，与包内 citation 一致。只能使用打包材料中的事实。没有内容写 Gaps。不要完整 testbench，不声称跑回归，不自动修 bug。验证记忆若全是 clock-stretch fixture、没有专门 controller-NACK 结论，如实指出，不要把 stretch 日志当成 NACK 失败单。

需要仔细使用引用。包内 citations 包括：
- doc/theory_of_operation.md:88-110 Controller NACK Handling
- dv/env/i2c_env_cfg.sv:1-76
- rtl/i2c_controller_fsm.sv:584-670
- doc/theory_of_operation.md:360-399 Interrupts Controller Module
- dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73
- rtl/i2c_target_fsm.sv:232-315
- doc/registers.md:21-38
- dv/env/seq_lib/i2c_target_nack_acqfull_vseq.sv:1-81
- rtl/i2c_target_fsm.sv:968-1044
- doc/registers.md:829-845 HOST_NACK_HANDLER_TIMEOUT
- dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44
- rtl/i2c_controller_fsm.sv:8-68
- doc/theory_of_operation.md:315-334 Timeout Controls
- dv/env/i2c_scoreboard.sv:1-61
- rtl/i2c_target_fsm.sv:659-750
- doc/registers.md:765-769 TARGET_ACK_CTRL
- dv/env/seq_lib/i2c_base_vseq.sv:949-1033
- rtl/i2c_target_fsm.sv:395-501
- doc/theory_of_operation.md:40-79 Controller Module (1)
- dv/env/seq_lib/i2c_base_vseq.sv:749-807
- rtl/i2c_target_fsm.sv:814-912
- doc/theory_of_operation.md:214-236 Target NACKs
- dv/env/i2c_reference_model.sv:439-511
- rtl/i2c_target_fsm.sv:303-408
- doc/theory_of_operation.md:76-86 Controller Module (2)
- dv/env/seq_lib/i2c_glitch_vseq.sv:1-71
- rtl/i2c_controller_fsm.sv:293-404
- data/i2c_testplan.hjson:866-925
- doc/programmers_guide.md:115-115

Memory citations:
- data/memory/samples/sim/i2c_target_stretch_timeout.log:6-10 failing_case
- data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10 tool_result SAMPLE FIXTURE
- rtl/i2c_controller_fsm.sv:171-181 conclusion (sample fixture)
- data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6 failing_case SAMPLE FIXTURE
- data/memory/samples/compile/vcs_compile_i2c.log:1-7 tool_result SAMPLE FIXTURE
- doc/theory_of_operation.md:185-191 conclusion sample fixture (not in retrieved? It's memory citation; can cite? User says only based on packed retrieved context and verification memory. Memory can be cited? It says 每一条事实都要带打包材料中的引用，格式为路径加行号，与包内 citation 一致。包内包括 retrieved and memory? Probably yes, but memory sample fixtures must not be treated as real failures. We can mention memory has only stretch fixtures. For facts from memory, can cite memory path lines. But hard rule: only use facts in packed materials. Memory is packed. But if sample fixture, not real. We can cite to show it's fixture. Need be careful not to use as confirmed failure.

Need answer in Chinese. Structure: 1 查规格 2 定位代码 3 下一步建议. Also Gaps subsection? User says 包内没有的内容写在 “Gaps” 小节. We can include Gaps maybe at end or within each? It says 对每个问题必须写出三个小节: 1. 查规格 2. 定位代码 3. 下一步建议. Hard rules: 包内没有的内容写在 “Gaps” 小节. We can add 4. Gaps? It says must write three sections, but Gaps required if missing. Could include Gaps as sub-section under 下一步建议 or separate. Better include a separate "Gaps" after the three? But requirement says must write three sections. Could include "Gaps" as part of 下一步建议 or after. Maybe final section "Gaps" is okay as additional? The instruction says 包内没有的内容写在 “Gaps” 小节，明确说未进入本包. So include a Gaps subsection. To satisfy three sections, have headings:
1. 查规格
2. 定位代码
3. 下一步建议
   - Gaps
Or "Gaps" separate. Maybe safe: after 3, add "Gaps（未进入本包）". It's extra but necessary.

Need ensure every factual statement has citation. We can cite spec lines. Need not cite every trivial phrase? "每一条事实" means each fact. We can make bullet facts with citations. Need avoid unsupported statements. For example "controller_halt is CIP status type" cite doc/theory_of_operation.md:88-110. "FSM halts until CONTROLLER_EVENTS.NACK cleared" cite same. "Software options: end transaction by CTRL.ENABLEHOST=0 and clear FIFOs; or clear FIFOs then new FDATA with FDATA.START for repeated start" cite doc/theory_of_operation.md:88-110. "timeout HOST_NACK_HANDLER_TIMEOUT" cite doc/theory_of_operation.md:88-110 and doc/registers.md:829-845. "timeout sets CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT and causes controller_halt assert/remain" cite doc/theory_of_operation.md:88-110 and doc/registers.md:829-845. "When FSM first halts due to unexpected NACK, ongoing transaction, SCL low, SDA released" cite doc/theory_of_operation.md:88-110. "If timeout or ENABLEHOST cleared, FSM halt again after STOP, bus idle SDA/SCL released" cite same.

CSR/interrupt: controller_halt interrupt, CONTROLLER_EVENTS.NACK, UNHANDLED_NACK_TIMEOUT, HOST_NACK_HANDLER_TIMEOUT. Need maybe INTR_STATE.CONTROLLER_HALT not clear by writing; cite doc/theory_of_operation.md:88-110. Registers summary shows HOST_NACK_HANDLER_TIMEOUT offset 0x74, CONTROLLER_EVENTS offset 0x78; cite doc/registers.md:21-38. HOST_NACK_HANDLER_TIMEOUT enable bit must be set; reset default 0x0; cite doc/registers.md:829-845. FDATA.NAKOK effect: if NAKOK set no interrupt? Spec: controller_halt usually asserted modulo FDATA.NAKOK; cite doc/theory_of_operation.md:88-110 and doc/theory_of_operation.md:40-79 / 76-86. FDATA.NAKOK not compatible with READB; cite doc/theory_of_operation.md:40-79 and 76-86. Also controller module halts on unexpected NACK, bus timeout, arbitration lost; no continue without SW; cite doc/theory_of_operation.md:76-86. Interrupt section: controller_halt asserted if NACK; status type requires clearing all triggering event latches; cite doc/theory_of_operation.md:360-399. Also bus timeout/stretch timeout: TIMEOUT_CTRL, BUS_TIMEOUT event halts controller; cite doc/theory_of_operation.md:315-334. But task is NACK handling; can mention related but distinguish.

定位代码: relevant controller FSM, CSR, host/controller side testbench/sequence. Must distinguish target NACK path.
- Controller FSM: rtl/i2c_controller_fsm.sv:8-68 ports include unhandled_unexp_nak_i, unhandled_nak_timeout_i, host_nack_handler_timeout_i/en, event_nak_o, event_unhandled_nak_timeout_o. cite.
- rtl/i2c_controller_fsm.sv:293-404: incr_nak_cnt assign when unhandled_unexp_nak_i && host_enable_i && state_q==Idle && timeout_en && !unhandled_nak_timeout_i; state definitions Idle/Active etc; outputs event_nak_o default 0. cite.
- rtl/i2c_controller_fsm.sv:584-670: Idle transition: if unhandled_unexp_nak_i || unhandled_nak_timeout_i || halt_controller_i halt; if trans_started && unhandled_nak_cnt_expired auto_stop_d=1 state_d=ClockStop; if !host_enable_i trans_started auto_stop_d=1 state_d=ClockStop. cite.
- i2c_core: rtl/i2c_core.sv:318-384: unhandled_unexp_nak = reg2hw.controller_events.nack.q; comment about NAKOK, controller_halt, controller_events.nack; FDATA NAKOK qe. cite.
- CSR: HOST_NACK_HANDLER_TIMEOUT in registers doc and hjson? We have doc/registers.md:829-845 and summary. Could mention CONTROLLER_EVENTS offset. Also FDATA.NAKOK in core.
- Host/controller testbench/sequence: i2c_host_may_nack_vseq.sv:1-44: DUT-Controller transactions, agent may randomly NACK bytes, enables host_nack_handler_timeout en/val 5000, masks some interrupts. This is directly controller-side unexpected NACK. Also i2c_env_cfg.sv:1-76: use_intr_handler, bad_addr_pct, etc? It includes bad_addr_pct to select address not matching DUT config; but for controller mode? It's env config. It has wr_pct/rd_pct, min/max data, etc. Could mention as env config for controller stimulus; but not specifically NACK. It says DUT-target transaction? Actually config options for Agent-Controller transfer. It has bad_addr_pct for address not matching DUT's configuration (target mode?). But can mention if used. Need be accurate.
- i2c_scoreboard.sv:1-61: scoreboard sees Agent-Target feedback NACKs, DUT-Controller transactions; note non-protocol behavior? cite.
- i2c_reference_model.sv:439-511: forms DUT-Controller read expectations; not directly NACK but can mention for controller read path. Maybe not needed.
- i2c_base_vseq.sv:749-807 and 949-1033: agent-controller stimulus generation, ack-stop modifier for unexp_stop, not NACK. Could mention base vseq for controller stimulus; but NACK-specific is host_may_nack.
- Target NACK path distinction: target FSM and target NACK sequences: rtl/i2c_target_fsm.sv:232-315 (target address match, host_ack register, acq_fifo space), 303-408, 395-501, 659-750, 814-912, 968-1044; target NACK spec doc/theory_of_operation.md:214-236; target NACK vseqs i2c_target_nack_acqfull_vseq, i2c_target_nack_acqfull_addr_vseq, i2c_target_nack_txstretch_vseq; TARGET_NACK_COUNT, TARGET_ACK_CTRL. Need explicitly distinguish: these are DUT as target NACKing external host, not DUT controller receiving NACK from target. Cite.

Need next step suggestions: executable verification steps, no full TB, no regression, no auto bug fix. We can propose:
- Create/extend directed controller-NACK vseq based on i2c_host_may_nack_vseq: DUT-Controller writes, agent target NACKs at address/data byte, with FDATA.NAKOK=0; check CONTROLLER_EVENTS.NACK set, controller_halt asserted, FSM Idle with SCL low, SDA released; then SW recovery path A: clear FIFOs, CTRL.ENABLEHOST=0, check auto STOP and bus idle, clear CONTROLLER_EVENTS.NACK, new transaction. Cite spec and vseq.
- Recovery path B: clear FIFOs, write FDATA with START=1 repeated start, clear CONTROLLER_EVENTS.NACK, verify continued transaction. Cite spec.
- Timeout path: configure HOST_NACK_HANDLER_TIMEOUT.EN=1 and small VAL, do not clear NACK; verify UNHANDLED_NACK_TIMEOUT set, controller_halt remains, auto STOP, FSM idle, then clear both event bits and new transaction. Cite spec and RTL incr_nak_cnt/auto_stop.
- NAKOK path: set FDATA.NAKOK=1 for byte where NACK expected; verify no controller_halt due to that NACK (per spec modulo NAKOK) and FSM continues; also ensure not used with READB. Cite spec/core.
- Distinguish target NACK: do not use target_nack_* vseqs as controller-NACK coverage; they exercise DUT-target NACK generation and TARGET_NACK_COUNT, not controller_halt/CONTROLLER_EVENTS.NACK. Cite.
- Check scoreboard/reference model: ensure agent NACK feedback and DUT-Controller transfer expectations can model NACK and recovery; current scoreboard comments mention agent-target feedback NACKs and non-protocol behavior. Need maybe propose adding checks for CONTROLLER_EVENTS and interrupt deassert. But cannot claim existing missing? We can say if not present, add. But need not assert absence unless in package. The scoreboard snippet doesn't show NACK-specific check. We can say package shows scoreboard interface includes Agent-Target feedback NACKs, but no explicit controller-NACK check in the provided snippet; that's a gap. Cite scoreboard and Gaps.
- Memory: The verification memory entries are sample fixtures for stretch timeout, not real controller-NACK failures. Do not use them as confirmed NACK failure. Cite memory sample fixture lines. We can say memory contains only clock-stretch fixture logs and conclusions; no dedicated controller-NACK conclusion. Need cite memory entries: data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10 says SAMPLE FIXTURE; data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6; compile log; conclusion sample fixture. Also doc/theory_of_operation.md:185-191 conclusion sample fixture. Need be careful: memory citation doc/theory_of_operation.md:185-191 is not in retrieved but in memory; can cite as memory. It says sample fixture. We can say memory's "Target stretches SCL..." is sample fixture. But user specifically: 验证记忆若全是 clock-stretch fixture、没有专门的 controller-NACK 结论，请如实指出，不要把 stretch 日志当成 NACK 失败单. So include in next step or Gaps: memory only has stretch fixtures. Cite the sample fixture logs.

Need ensure citations path:start-end exactly as in packed citations. For memory, citations have path and lines. Use same. For spec, use doc/theory_of_operation.md:88-110 etc. For RTL, use rtl/i2c_controller_fsm.sv:584-670. For vseq, use dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44. For env cfg, dv/env/i2c_env_cfg.sv:1-76. For core, rtl/i2c_core.sv:318-384. For registers, doc/registers.md:829-845, doc/registers.md:21-38. For target vseqs, use their citations.

Need not use citations for headings? Facts only. But to be safe, each bullet with fact has citation. Could have "本包中..." with citation. Need avoid unsupported "usually" maybe quote. Use "通常" with cite.

Potential issue: The citation doc/theory_of_operation.md:88-110 includes "CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT]" missing #? It's fine. We cite.

Need maybe mention CTRL.ENABLEHOST path? We don't have register spec for CTRL.ENABLEHOST details except in spec text. Cite doc/theory_of_operation.md:88-110. Also RTL uses host_enable_i. Cite rtl/i2c_controller_fsm.sv:584-670 and 8-68.

Need maybe mention FDATA.START for repeated start. Cite doc/theory_of_operation.md:88-110 and doc/theory_of_operation.md:40-79 (START flag may be repeated start). Good.

Need maybe mention FDATA.NAKOK in i2c_core: fmt_fifo_wvalid includes nakok qe; fmt_flag_nak_ok. Cite rtl/i2c_core.sv:318-384.

Need maybe mention controller_halt is CIP status type, not cleared by INTR_STATE.CONTROLLER_HALT. Cite doc/theory_of_operation.md:88-110. Also interrupt section says status type requires clearing all triggering event latches. Cite doc/theory_of_operation.md:360-399.

Need maybe mention timeout counter in RTL: incr_nak_cnt only when state_q == Idle. Cite rtl/i2c_controller_fsm.sv:293-404. But spec says when FSM first halts due to unexpected NACK, ongoing transaction; SCL low. In RTL Idle state if trans_started scl_d=0. Cite rtl/i2c_controller_fsm.sv:293-404 (outputs Idle: if trans_started scl_d=0) and 584-670. Good.

Need maybe mention auto_stop when unhandled_nak_cnt_expired in Idle. Cite rtl/i2c_controller_fsm.sv:584-670. Also host_enable_i falling triggers ClockStop. Cite same.

Need maybe mention event_unhandled_nak_timeout_o output. Cite rtl/i2c_controller_fsm.sv:8-68.

Need maybe mention CONTROLLER_EVENTS.NACK q is unhandled_unexp_nak. Cite rtl/i2c_core.sv:318-384.

Need maybe mention target NACK path: target FSM WaitForStop after host NACK in TransmitAckPulse; cite rtl/i2c_target_fsm.sv:814-912. Also target NACKs spec: sticky NACK, ACQ FIFO NACK_STOP. Cite doc/theory_of_operation.md:214-236. Target vseqs: i2c_target_nack_acqfull_vseq etc. Cite. This distinguishes.

Need maybe mention testplan target arbitration lost not controller NACK? Could mention not relevant. But not necessary.

Need Gaps: What is missing from package?
- No explicit controller-NACK directed testpoint/test name in provided testplan snippet (only target_mode_arbitration_lost). Cite data/i2c_testplan.hjson:866-925? It shows target arbitration testpoints; no controller NACK. But absence? We can say provided testplan excerpt does not include a controller-NACK testpoint; only target arbitration lost is shown. Cite the excerpt. Is that a fact? It's about content of excerpt. OK.
- No detailed CONTROLLER_EVENTS register field definitions beyond summary and NACK/UNHANDLED_NACK_TIMEOUT mentions. We have summary offset and spec text. But field bits not in package. Gaps.
- No FDATA register field detail beyond spec and core. Gaps maybe not needed.
- No explicit scoreboard/reference model check for CONTROLLER_EVENTS.NACK or controller_halt deassert in provided snippets. Cite scoreboard/reference model? We can say provided snippets do not show such checks. But absence can be Gaps. Need be cautious: "未进入本包".
- No real regression result for controller NACK; memory only sample fixtures. Cite memory.
- No waveform/FSDB for controller NACK. Memory has Verdi text export sample fixture for stretch. Cite.
- No detailed software sequence code for recovery (only spec text). Gaps.

Need ensure no external knowledge. For suggestions, can propose actions based on package. It's okay to suggest. But each fact? Suggestions are not facts? Still maybe cite basis. We can phrase "建议基于以下包内事实：..." with citations.

Need maybe include "不要编写完整 testbench" so suggestions are high-level steps.

Let's draft in Chinese with headings.

Potential final:

## 1. 查规格
- Controller NACK 触发与 halt: ... (doc/theory_of_operation.md:88-110)
- FDATA.NAKOK exception: ... (doc/theory_of_operation.md:88-110, doc/theory_of_operation.md:40-79, doc/theory_of_operation.md:76-86)
- Interrupt/CSR: controller_halt, CONTROLLER_EVENTS.NACK, INTR_STATE.CONTROLLER_HALT, CIP status, all events clear. (doc/theory_of_operation.md:88-110, doc/theory_of_operation.md:360-399, doc/registers.md:21-38)
- Recovery: two options. (doc/theory_of_operation.md:88-110)
- Timeout: HOST_NACK_HANDLER_TIMEOUT, EN, VAL, UNHANDLED_NACK_TIMEOUT, auto STOP. (doc/theory_of_operation.md:88-110, doc/registers.md:829-845)
- Bus state after halt and after STOP. (doc/theory_of_operation.md:88-110)
- Related timeouts: bus/stretch timeout can also halt controller; not same as NACK. (doc/theory_of_operation.md:315-334, doc/theory_of_operation.md:360-399)

Need be precise: "controller_halt interrupt is usually asserted (modulo FDATA.NAKOK)" cite. "If controller_halt asserted, FSM halt until interrupt condition cleared in CONTROLLER_EVENTS.NACK" cite. Actually spec says until interrupt condition cleared in CONTROLLER_EVENTS.NACK register. For timeout, timeout bit must clear. Good.

## 2. 定位代码
Subsections:
- Controller FSM: ports, timeout count, idle halt/auto stop. Cite.
- CSR glue: unhandled_unexp_nak from CONTROLLER_EVENTS.NACK, FDATA.NAKOK. Cite.
- Host/controller TB/seq: i2c_host_may_nack_vseq, env cfg, scoreboard, base vseq/reference model maybe. Cite.
- Distinguish target NACK: target FSM states, target NACK spec, target NACK vseqs, target CSRs. Cite.

Need maybe mention "i2c_host_may_nack_vseq uses agent i2c_target_may_nack_seq to NACK bytes" cite vseq. It enables timeout. Good.

Potential issue: i2c_host_may_nack_vseq says "normal DUT-Controller transactions using base class routines (from rx_tx_vseq), except substitute agent sequence which may randomly NACK any bytes transmitted to it." This is controller-side. Good.

- i2c_env_cfg: use_intr_handler, bad_addr_pct? For controller NACK, maybe not directly. But can mention env config supports interrupt handler and randomized direction; not NACK-specific. Cite.

- i2c_scoreboard: DUT inputs include Agent-Target feedback NACKs; outputs include DUT-Controller transactions; notes non-protocol behavior. Cite.

- i2c_base_vseq: agent-controller stimulus generation; ack-stop for unexp_stop, not NACK. Could mention to avoid confusion. Cite.

- i2c_reference_model: DUT-Controller read expectation; not NACK-specific. Cite maybe.

Target distinction:
- Target NACK spec: target NACK sticky, NACK_STOP in ACQ FIFO. Cite.
- Target FSM: WaitForStop after host NACK, nack_transaction, stretch states. Cite multiple.
- Target NACK vseqs: DUT-Target automatic NACK when ACQ full, TX stretch, address after timeout; check TARGET_NACK_COUNT. Cite.
- TARGET_ACK_CTRL, TARGET_NACK_COUNT. Cite doc/registers.md:765-769, data/i2c.hjson:957-1027? We have data/i2c.hjson:957-1027 includes TARGET_NACK_COUNT and TARGET_ACK_CTRL. Use that. Also registers summary. Good.

Need maybe not over-cite target FSM too much but enough.

## 3. 下一步建议
List executable steps:
1. 建立 controller-NACK directed scenario (not full TB): use i2c_host_may_nack_vseq as base; DUT-Controller write; agent target NACK address/data; FDATA.NAKOK=0. Checks: CONTROLLER_EVENTS.NACK, controller_halt, FSM Idle, SCL low/SDA released. Cite.
2. Recovery path 1: clear FIFOs, CTRL.ENABLEHOST=0; check auto STOP, bus idle, clear event, new transaction. Cite.
3. Recovery path 2: clear FIFOs, write FDATA.START=1 repeated start, clear CONTROLLER_EVENTS.NACK; check continue. Cite.
4. Timeout: set HOST_NACK_HANDLER_TIMEOUT.EN=1, VAL short; do not clear NACK; check UNHANDLED_NACK_TIMEOUT, controller_halt remains, auto STOP, clear both, new transaction. Cite.
5. NAKOK: set FDATA.NAKOK=1 for expected NACK byte; check no halt due to that NACK and next FMTFIFO processed; ensure not with READB. Cite.
6. Distinguish target NACK: run target_nack_* separately; do not count as controller NACK; check TARGET_NACK_COUNT not CONTROLLER_EVENTS.NACK. Cite.
7. Memory handling: treat memory stretch logs as sample fixtures only; no real controller-NACK failure. Cite.
8. Scoreboard/reference model: add/verify checks for controller_halt deassert and event bits; if absent, record gap. Cite.

Need maybe "可执行" means steps can be done. We can say "建议新增/扩展一个 directed vseq（不要在此给出完整代码）".

Gaps:
- 包内未进入：controller-NACK 专门 testpoint/test 名称、完整 CONTROLLER_EVENTS 字段位定义、FDATA 字段位定义、完整软件恢复 sequence、真实回归结果、controller-NACK 波形。 Cite where possible.
Need cite for absence? Could say "以下事实未进入本包" no citation? But hard rule every fact with citation? For gaps, maybe cite the relevant package excerpt that shows only certain content? For absence, can't cite absence. But rule says 包内没有的内容写在 Gaps，明确说未进入本包. It may not require citation for absence? But "每一条事实都要带引用" could apply. We can phrase as "本包提供的 testplan 摘录仅显示 target_mode_arbitration_lost，未显示 controller-NACK testpoint (data/i2c_testplan.hjson:866-925)." This fact (excerpts shows only) has citation. For "未显示" is negative but based on excerpt. OK.
- "提供的 scoreboard/reference model 片段未展示 CONTROLLER_EVENTS.NACK 或 controller_halt 的专项检查" cite dv/env/i2c_scoreboard.sv:1-61 and dv/env/i2c_reference_model.sv:439-511. Negative based on snippet.
- "验证记忆未进入真实 controller-NACK 失败结论，只有 sample fixture stretch" cite memory sample fixture lines.
- "CONTROLLER_EVENTS 字段位宽/位定义未进入本包；仅有 summary 和 NACK/UNHANDLED_NACK_TIMEOUT 描述" cite doc/registers.md:21-38 and doc/theory_of_operation.md:88-110. Good.
- "CTRL.ENABLEHOST 字段位定义未进入本包；仅有功能描述" cite doc/theory_of_operation.md:88-110. Good.
- "FDATA 字段位定义未进入本包；仅有功能描述和 core 连线" cite doc/theory_of_operation.md:40-79 and rtl/i2c_core.sv:318-384.

Need ensure not to claim "only" too strongly if package may have more not shown. Use "本包提供的摘录中未看到".

Need maybe mention memory: "data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10 明确标注 SAMPLE FIXTURE — fictional VCS/UVM sim log... Not a real run." Cite. "data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6 明确标注 SAMPLE FIXTURE". "rtl/i2c_controller_fsm.sv:171-181 memory conclusion says This is a sample fixture." Cite. "doc/theory_of_operation.md:185-191 memory conclusion says This is a sample fixture." Cite. Good.

Need be careful with citation format: path:start-end. Use exactly. For memory conclusion rtl/i2c_controller_fsm.sv:171-181, it's a memory citation but path same as RTL. It's okay. But if we cite rtl/i2c_controller_fsm.sv:171-181 as fact from memory, the retrieved context does not include that line range. But memory citation exists. The hard rule says use packed materials; memory is packed. OK.

Need maybe not cite doc/theory_of_operation.md:185-191 because not in retrieved but in memory. It's okay.

Potential challenge: The user asks "请仅根据下方打包的检索上下文和验证记忆，回答关于 OpenTitan I2C “Controller NACK handling”（控制器侧收到 unexpected NACK）的三个部分". So we can mention OpenTitan? It's in context. Fine.

Need final in Chinese. Use citations inline like (doc/theory_of_operation.md:88-110). Ensure every bullet has at least one citation. For suggestions, maybe each step has citation(s). Good.

Let's think if any fact not cited:
- "本包中 i2c_host_may_nack_vseq 是控制器侧 NACK 场景" cite vseq.
- "agent 使用 i2c_target_may_nack_seq" cite vseq.
- "该 vseq 使能 host_nack_handler_timeout en/val 5000" cite vseq.
- "env cfg use_intr_handler" cite env cfg.
- "scoreboard 将 Agent-Target feedback NACKs 作为 DUT 输入" cite scoreboard.
- "reference model 形成 DUT-Controller read items" cite reference model.
- "base vseq generate_agent_controller_stimulus" cite base vseq.
- "ack_stop_stim_modifier for unexp_stop not NACK" cite base vseq 949-1033. Good.

Need maybe mention "controller FSM state definitions include Idle, Active, PopFmtFifo, SetupStart, ClockStop, etc." cite rtl/i2c_controller_fsm.sv:293-404. Good.

Need maybe mention "event_nak_o output" cite ports and outputs. Good.

Need maybe mention "unhandled_nak_timeout_i input" cite ports. Good.

Need maybe mention "host_nack_handler_timeout_i/en inputs" cite ports. Good.

Need maybe mention "incr_nak_cnt" cite rtl/i2c_controller_fsm.sv:293-404.

Need maybe mention "auto_stop_q" cite same.

Need maybe mention "Idle outputs scl_d=0 if trans_started" cite same.

Need maybe mention "if host_enable_i falls and trans_started, auto_stop_d=1 state_d=ClockStop" cite rtl/i2c_controller_fsm.sv:584-670.

Need maybe mention "if unhandled_nak_cnt_expired and trans_started, auto_stop_d=1 state_d=ClockStop" cite same.

Need maybe mention "unhandled_unexp_nak = controller_events.nack.q" cite core.

Need maybe mention "fmt_flag_nak_ok from FDATA.NAKOK" cite core.

Need maybe mention "NAKOK qe part of fmt_fifo_wvalid" cite core.

Need maybe mention "TARGET_NACK_COUNT read clears" cite data/i2c.hjson:957-1027. Good.

Need maybe mention "TARGET_ACK_CTRL NBYTES/NACK" cite data/i2c.hjson:957-1027 and doc/registers.md:765-769. Good.

Need maybe mention "target NACK vseqs use TARGET_TIMEOUT_CTRL and check TARGET_NACK_COUNT" cite vseqs.

Need maybe mention "target FSM WaitForStop after host NACK" cite rtl/i2c_target_fsm.sv:814-912.

Need maybe mention "target NACK sticky" cite doc/theory_of_operation.md:214-236.

Need maybe mention "NACK_STOP in ACQ FIFO" cite doc/theory_of_operation.md:214-236.

Need maybe mention "target NACK reasons include timeout, arbitration lost, SCL low too short, SW directed" cite doc/theory_of_operation.md:214-236.

Need maybe mention "target FSM stretch states" cite rtl/i2c_target_fsm.sv:232-315 or 659-750. Good.

Need maybe mention "target FSM event_target_nack" cite rtl/i2c_target_fsm.sv:303-408. Good.

Need maybe mention "target FSM nack_transaction_d" cite multiple.

Need maybe not too long but desired oververbosity 9. We can be thorough.

Potential issue: "CIP status type" maybe CIP is external? It's in spec. OK.

Need maybe mention "controller_halt also asserted for bus timeout or arbitration lost" cite doc/theory_of_operation.md:360-399 and doc/theory_of_operation.md:88-110? The NACK section says controller_halt usually for NACK; interrupt section says also other halt-causing events. Good.

Need maybe mention "bus timeout sets CONTROLLER_EVENTS.BUS_TIMEOUT" cite doc/theory_of_operation.md:315-334. Good.

Need maybe mention "stretch_timeout interrupt not controller_halt?" It says stretch_timeout interrupt asserted; if bus timeout active, CONTROLLER_EVENTS.BUS_TIMEOUT halts. Could mention to distinguish. Cite.

Need maybe mention "scl_interference not clock stretching" maybe not necessary.

Need maybe ensure no "已跑回归". We won't.

Need maybe ensure no complete testbench. We won't.

Need maybe ensure no auto bug fix. We won't.

Let's compose final.

Potential final structure:

```
### 1. 查规格
- ...
...
### 2. 定位代码
#### 2.1 控制器侧 RTL
...
#### 2.2 控制器侧 TB/sequence
...
#### 2.3 与 target NACK 的区分
...
### 3. 下一步建议
...
### Gaps
...
```

Need maybe "Gaps" as separate. It's okay.

Let's ensure citations for Gaps:
- "本包 testplan 摘录仅展示 target_mode_arbitration_lost，未展示 controller-NACK 专门 testpoint" (data/i2c_testplan.hjson:866-925).
- "本包 registers 摘录未给出 CONTROLLER_EVENTS 字段位定义，只给 offset 和 NACK/UNHANDLED_NACK_TIMEOUT 功能描述" (doc/registers.md:21-38, doc/theory_of_operation.md:88-110).
- "本包未给出 CTRL.ENABLEHOST 字段位定义" (doc/theory_of_operation.md:88-110).
- "本包未给出 FDATA 字段位定义" (doc/theory_of_operation.md:40-79, rtl/i2c_core.sv:318-384).
- "本包 scoreboard/reference model 片段未展示 controller_halt/CONTROLLER_EVENTS.NACK 专项检查" (dv/env/i2c_scoreboard.sv:1-61, dv/env/i2c_reference_model.sv:439-511).
- "验证记忆未进入真实 controller-NACK 失败结论；相关记忆是 sample fixture stretch" (data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10, data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6, rtl/i2c_controller_fsm.sv:171-181, doc/theory_of_operation.md:185-191).
- "本包未进入 controller-NACK 波形/真实仿真日志" maybe cite memory sample fixture? Could say "除 sample fixture 外，未进入" with citations to sample fixtures. OK.

Need maybe not say "未进入" too many times.

Double-check all citations exist:
- doc/theory_of_operation.md:88-110 yes.
- doc/theory_of_operation.md:40-79 yes.
- doc/theory_of_operation.md:76-86 yes.
- doc/theory_of_operation.md:360-399 yes.
- doc/registers.md:21-38 yes.
- doc/registers.md:829-845 yes.
- doc/theory_of_operation.md:315-334 yes.
- rtl/i2c_controller_fsm.sv:8-68 yes.
- rtl/i2c_controller_fsm.sv:293-404 yes.
- rtl/i2c_controller_fsm.sv:584-670 yes.
- rtl/i2c_core.sv:318-384 yes.
- dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44 yes.
- dv/env/i2c_env_cfg.sv:1-76 yes.
- dv/env/i2c_scoreboard.sv:1-61 yes.
- dv/env/seq_lib/i2c_base_vseq.sv:749-807 yes.
- dv/env/seq_lib/i2c_base_vseq.sv:949-1033 yes.
- dv/env/i2c_reference_model.sv:439-511 yes.
- doc/theory_of_operation.md:214-236 yes.
- rtl/i2c_target_fsm.sv:232-315 yes.
- rtl/i2c_target_fsm.sv:303-408 yes.
- rtl/i2c_target_fsm.sv:395-501 yes.
- rtl/i2c_target_fsm.sv:659-750 yes.
- rtl/i2c_target_fsm.sv:814-912 yes.
- rtl/i2c_target_fsm.sv:968-1044 yes.
- dv/env/seq_lib/i2c_target_nack_acqfull_vseq.sv:1-81 yes.
- dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73 yes.
- dv/env/seq_lib/i2c_target_nack_txstretch_vseq.sv:1-87 yes.
- doc/registers.md:765-769 yes.
- data/i2c.hjson:957-1027 yes.
- data/i2c_testplan.hjson:866-925 yes.
- data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10 yes.
- data/memory/samples/sim/i2c_target_stretch_timeout.log:6-10 yes.
- data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6 yes.
- data/memory/samples/compile/vcs_compile_i2c.log:1-7 yes (maybe not needed).
- rtl/i2c_controller_fsm.sv:171-181 memory yes.
- doc/theory_of_operation.md:185-191 memory yes.

Need maybe not cite compile log. Fine.

Let's ensure no unsupported "FSM will halt again after STOP" spec says "If a NACK handling timeout occurs or CTRL.ENABLEHOST is cleared, then the FSM will halt again after the STOP condition is sent." Cite.

Need maybe mention "SCL remains asserted low" after first halt. Cite spec. RTL Idle scl_d=0 if trans_started. Cite both.

Need maybe mention "SDA released" after first halt? Spec says SCL remains asserted low; earlier says block asserts SCL and leaves SDA released in HOST_NACK_HANDLER_TIMEOUT doc. Cite doc/registers.md:829-845. Also doc/theory_of_operation.md:88-110 says SCL remains asserted low, not explicitly SDA? It says when STOP terminates, SDA/SCL released. For first halt, HOST_NACK_HANDLER_TIMEOUT says SCL asserted and SDA released. Good.

Need maybe mention "timeout bit set when timeout occurs" cite doc/theory_of_operation.md:88-110 and registers.

Need maybe mention "timeout enable bit must be set" cite doc/registers.md:829-845.

Need maybe mention "reset default 0x0" cite doc/registers.md:829-845.

Need maybe mention "HOST_NACK_HANDLER_TIMEOUT units input clock frequency" cite doc/registers.md:829-845.

Need maybe mention "CONTROLLER_EVENTS offset 0x78" cite doc/registers.md:21-38.

Need maybe mention "HOST_NACK_HANDLER_TIMEOUT offset 0x74" cite doc/registers.md:21-38 and 829-845.

Need maybe mention "controller_halt not clear by INTR_STATE.CONTROLLER_HALT" cite doc/theory_of_operation.md:88-110.

Need maybe mention "all contributing event bits must clear" cite doc/theory_of_operation.md:88-110 and 360-399.

Need maybe mention "FDATA.NAKOK not compatible with READB" cite doc/theory_of_operation.md:40-79 and 76-86.

Need maybe mention "NAKOK means no ACK expected and no interrupt" cite doc/theory_of_operation.md:40-79 and 76-86.

Need maybe mention "controller module may proceed as long as no exceptional event; unexpected NACK halts" cite doc/theory_of_operation.md:76-86.

Need maybe mention "full RX FIFO does not stop command processing" maybe not relevant but could mention in Gaps? Not needed.

Need maybe mention "target NACK path: target module NACK indicates unable to accept byte, sticky" cite doc/theory_of_operation.md:214-236.

Need maybe mention "target NACK decision appears in ACQ FIFO by end of first NACK'd transaction; NACK_STOP" cite doc/theory_of_operation.md:214-236.

Need maybe mention "target NACK vseqs are DUT-Target" cite vseqs.

Need maybe mention "target_nack_acqfull_addr enables CTRL.NACK_ADDR_AFTER_TIMEOUT" cite vseq. Good.

Need maybe mention "target_nack_txstretch disables scoreboard because environment cannot predict mid-txn NACKs" cite vseq. This is useful gap for target path. Cite.

Need maybe mention "target_nack_acqfull uses i2c_controller_base_seq agent that knows how to respond to NACK" cite vseq. But that's target DUT, agent controller. Good.

Need maybe mention "i2c_host_may_nack_vseq requires agent in TARGET-Mode" cite vseq. Good.

Potential final length: maybe 2500-3500 Chinese chars? Could be longer. Desired oververbosity 9, okay.

Let's draft carefully.

Need ensure no markdown table? Could use bullets.

Let's write:

```
### 1. 查规格
- ... (citation)
...
```

For each bullet, maybe multiple citations.

Check "每条事实都要带引用" - if bullet has multiple facts, all covered by citations? To be safe, break into atomic facts.

Example:
- “若 Controller 发送字节后第 9 bit 收到 Target/Bus NACK，通常会产生 controller_halt 中断；FDATA.NAKOK 会影响该行为。” (doc/theory_of_operation.md:88-110)
- “controller_halt 是 CIP status 类型，不通过写 INTR_STATE.CONTROLLER_HALT 清除。” (doc/theory_of_operation.md:88-110)
- “需要清除 CONTROLLER_EVENTS.NACK；若 timeout 发生，还需清除 CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT，所有贡献事件清除后中断才 deassert。” (doc/theory_of_operation.md:88-110, doc/theory_of_operation.md:360-399)

Good.

In 定位代码, facts:
- “i2c_controller_fsm 端口包含 unhandled_unexp_nak_i、unhandled_nak_timeout_i、host_nack_handler_timeout_i/en、event_nak_o、event_unhandled_nak_timeout_o。” (rtl/i2c_controller_fsm.sv:8-68)
- “incr_nak_cnt 在 unhandled_unexp_nak_i、host_enable_i、state_q==Idle、timeout_en 且未 timeout 时递增。” (rtl/i2c_controller_fsm.sv:293-404)
- “Idle 状态中，如果 unhandled_unexp_nak_i 或 unhandled_nak_timeout_i 或 halt_controller_i，FSM 停在 Idle；若 trans_started 且 unhandled_nak_cnt_expired，则 auto_stop_d=1 并进入 ClockStop。” (rtl/i2c_controller_fsm.sv:584-670)
- “若 trans_started 且 host_enable_i 为 0，FSM 也 auto_stop_d=1 并进入 ClockStop。” (rtl/i2c_controller_fsm.sv:584-670)
- “Idle 输出中，trans_started 时 scl_d=0。” (rtl/i2c_controller_fsm.sv:293-404)
- “i2c_core 将 reg2hw.controller_events.nack.q 赋给 unhandled_unexp_nak。” (rtl/i2c_core.sv:318-384)
- “i2c_core 将 FDATA.NAKOK 作为 fmt_flag_nak_ok，并参与 fmt_fifo_wvalid。” (rtl/i2c_core.sv:318-384)

Testbench:
- “i2c_host_may_nack_vseq 用 DUT-Controller 正常事务，并替换 agent 为可能随机 NACK 任意字节的 sequence。” (dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44)
- “该 vseq 使能 host_nack_handler_timeout.en=1、val=5000。” (same)
- “该 vseq 要求 agent 为 TARGET-Mode，并创建 i2c_target_may_nack_seq。” (same)
- “i2c_env_cfg 提供 use_intr_handler、wr_pct/rd_pct、bad_addr_pct 等配置。” (dv/env/i2c_env_cfg.sv:1-76)
- “scoreboard 注释将 Agent-Target feedback (NACKs, clock_stretching) 列为 DUT 输入，将 DUT-Controller transactions 列为输出。” (dv/env/i2c_scoreboard.sv:1-61)
- “base vseq 有 generate_agent_controller_stimulus 生成 Agent-Controller 事务。” (dv/env/seq_lib/i2c_base_vseq.sv:749-807)
- “base vseq 的 ack_stop_stim_modifier 用于 unexp_stop，不是 controller NACK 的专门路径。” (dv/env/seq_lib/i2c_base_vseq.sv:949-1033)
- “reference model 的 rdata_read 用于完成 DUT-Controller read items。” (dv/env/i2c_reference_model.sv:439-511)

Target distinction:
- “Target NACK 是 Target Module 在 (N)ACK phase 回复 NACK，且一旦 NACK 会 sticky 到事务结束。” (doc/theory_of_operation.md:214-236)
- “Target NACK 会在 ACQ FIFO 中体现，首个被 NACK 的事务以 NACK_STOP 结束。” (doc/theory_of_operation.md:214-236)
- “target FSM 在 TransmitAckPulse 中若 host_ack=0 则进入 WaitForStop。” (rtl/i2c_target_fsm.sv:814-912)
- “target FSM 有 nack_transaction_d/event_target_nack_o 等记录 NACK 事务。” (rtl/i2c_target_fsm.sv:303-408)
- “target FSM 有 StretchAcqFull/StretchAddr 等 stretch 状态。” (rtl/i2c_target_fsm.sv:232-315, rtl/i2c_target_fsm.sv:659-750)
- “target NACK vseqs 是 DUT-Target 自动 NACK 场景，检查 TARGET_NACK_COUNT。” (dv/env/seq_lib/i2c_target_nack_acqfull_vseq.sv:1-81, dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73, dv/env/seq_lib/i2c_target_nack_txstretch_vseq.sv:1-87)
- “TARGET_NACK_COUNT read clears, saturates.” (data/i2c.hjson:957-1027)
- “TARGET_ACK_CTRL controls mid-transfer (N)ACK.” (doc/registers.md:765-769, data/i2c.hjson:957-1027)

Next steps:
Need each step fact? It's suggestion, but cite basis.
- “建议以 i2c_host_may_nack_vseq 为控制器侧入口...” cite.
- “检查点：CONTROLLER_EVENTS.NACK、controller_halt、FSM Idle、SCL low/SDA released。” cite spec/rtl.
- “恢复路径1...” cite spec.
- “恢复路径2...” cite spec.
- “timeout...” cite spec/rtl.
- “NAKOK...” cite spec/core.
- “区分 target NACK...” cite target spec/vseqs.
- “记忆处理...” cite memory.

Gaps: as above.

Need maybe mention "不要跑回归" not in answer? We can say "以下建议不声称已跑回归". But that's a fact? Not needed.

Let's consider if using "通常" from spec. Good.

Potential issue: The spec says "If the controller_halt interrupt is asserted, the Controller FSM will halt until the interrupt condition has been cleared in the CONTROLLER_EVENTS.NACK register." But for timeout, "timeout bit will cause Controller Module to remain halted until it is cleared." We can say for NACK event clear NACK; for timeout also clear timeout. Good.

Potential issue: "Software will likely want to do one of two things" - we can say spec gives two likely paths. Good.

Potential issue: "first entry written to FMTFIFO should have FDATA.START set to create repeated start" cite. Good.

Potential issue: "clear FIFOs" spec says clear FIFOs. Which FIFOs? FMTFIFO? It says clear FIFOs to be ready. We can say "清 FIFO（按规格表述）". Good.

Potential issue: "CTRL.ENABLEHOST to 1'b0" cite. Good.

Potential issue: "timeout mechanism can automatically end transaction by creating STOP and returning to halt in idle" cite. Good.

Potential issue: "HOST_NACK_HANDLER_TIMEOUT configured delay before hardware terminate" cite. Good.

Potential issue: "When timeout occurs, CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT bit set" cite. Good.

Potential issue: "like original NACK event, timeout bit cause remain halted until cleared" cite. Good.

Potential issue: "To continue new transaction, ensure controller_halt handled, all contributing event bits cleared" cite. Good.

Potential issue: "When FSM first halts due to unexpected NACK, ongoing transaction" cite. Good.

Potential issue: "Controller stops immediately following (N)ACK bit's hold time after SCL falling edge, SCL remains low" cite. Good.

Potential issue: "If timeout or ENABLEHOST cleared, FSM halt again after STOP" cite. Good.

Potential issue: "STOP terminates transaction, FSM halted bus idle, SDA/SCL released" cite. Good.

Need maybe mention "controller_halt also for bus timeout/arbitration lost" in spec. Good.

Let's ensure final doesn't accidentally say "target NACK path is same". We distinguish.

Need maybe mention "unexpected NACK" vs "target主动NACK". The task says target NACK (目标主动 NACK) path distinguish. In I2C, controller receives NACK from target. "Target主动 NACK" could mean DUT-target NACKing external host. We'll distinguish as DUT-Target NACK generation. Good.

Potential ambiguity: "Controller NACK handling" could be controller receives NACK from target. "target NACK（目标主动 NACK）路径" likely DUT as target NACK. We'll state.

Need maybe mention "i2c_host_may_nack_vseq agent may randomly NACK any bytes transmitted to it" - that's target side NACK to DUT controller. Good.

Need maybe mention "bad_addr_pct" in env cfg can select address not matching DUT config; but for controller mode? It says DUT's configuration, likely target. Not necessary.

Let's think about memory: The memory has a failing_case log with UVM_ERROR unexpected NACK after stretch timeout. It is sample fixture. We must not treat as real. We can say: "验证记忆中的 i2c_target_stretch_timeout 日志包含 'unexpected NACK' 字样，但同包日志明确标注 SAMPLE FIXTURE / fictional，因此只能作为样例模板，不作为已确认硅前失败。" Cite data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10 and 6-10. Good. Also Verdi sample fixture. Good.

Need maybe mention "memory conclusion rtl/i2c_controller_fsm.sv:171-181 says sample fixture" cite. Good.

Need maybe mention "memory conclusion doc/theory_of_operation.md:185-191 says sample fixture" cite. Good.

Need maybe mention "no dedicated controller-NACK conclusion in memory" based on all memory entries. We can say "本包验证记忆摘录中未看到专门针对 controller-NACK 的结论，只有 stretch 相关 sample fixture。" Cite the memory entries? To support "only", cite all? We can cite representative: data/memory/samples/sim... and data/memory/samples/verdi... and rtl/i2c_controller_fsm.sv:171-181 and doc/theory_of_operation.md:185-191. Good.

Need maybe not cite compile log. Fine.

Let's consider if "每条事实" includes "本包验证记忆摘录中未看到..." It's a negative fact. We can cite the memory entries that are present. OK.

Potential issue: The user asks "任务 3：Controller NACK handling（下一步建议为主，同时查规格并定位代码）". So maybe next step should be main. We can make it detailed.

Need maybe include "可执行的验证步骤" not code. We can list check points.

Let's draft final in Chinese. Ensure no missing citations. Use path exactly.

One more thought: The citation doc/theory_of_operation.md:88-110 says "controller_halt interrupt is usually asserted (modulo the effect of FDATA.NAKOK)." The FDATA.NAKOK section says no interrupt should be raised if ACK not received. Good.

One more: "If the controller_halt interrupt is asserted, the Controller FSM will halt until the interrupt condition has been cleared in the CONTROLLER_EVENTS.NACK register." But later "The controller_halt interrupt is a CIP status type, so it doesn't clear by writing to INTR_STATE.CONTROLLER_HALT bit. Instead, CONTROLLER_EVENTS CSR tracks contributing events, and all must be cleared." Good.

One more: "When the FSM first halts due to an unexpected NACK, there is still an ongoing transaction. The Controller Module stops immediately following the (N)ACK bit's hold time after the SCL falling edge, and SCL remains asserted low." Good.

One more: "If a NACK handling timeout occurs or CTRL.ENABLEHOST is cleared, then the FSM will halt again after the STOP condition is sent." Good.

Need maybe mention "host_nack_handler_timeout_i input threshold" in RTL. Cite ports.

Need maybe mention "unhandled_nak_cnt_expired" in RTL. Cite.

Need maybe mention "halt_controller_i" input. Cite ports and Idle. Good.

Potential issue: In RTL citation 584-670, it includes "if (trans_started && unhandled_nak_cnt_expired)" inside Idle. Good.

Potential issue: In RTL citation 293-404, it includes state definitions and incr_nak_cnt. Good.

Potential issue: In RTL citation 8-68, it includes output event_unhandled_nak_timeout_o. Good.

Potential issue: In i2c_core citation 318-384, it includes comment about NAKOK and controller_halt. Good.

Need maybe mention "fmt_fifo_wvalid requires nakok qe" - that's for FDATA write. Good.

Let's write final now. Ensure final only answer. Use Chinese.

Double-check final for citations: I will include many. Need avoid line breaks breaking citation? Fine.

Potential final:

```
### 1. 查规格
- ... (doc/theory_of_operation.md:88-110)
...
```

Let's produce.
</reasoning>

### 1. 查规格

- 若 Controller Module 发送一个字节后，第 9 bit 从 Target/Bus 收到 NACK，则 `controller_halt` 中断通常会被拉起；`FDATA.NAKOK` 会影响该行为。 (doc/theory_of_operation.md:88-110)
- 当 `controller_halt` 中断被拉起时，Controller FSM 会 halt，直到 `CONTROLLER_EVENTS.NACK` 中的中断条件被清除。 (doc/theory_of_operation.md:88-110)
- `controller_halt` 是 CIP status 类型，因此不能通过写 `INTR_STATE.CONTROLLER_HALT` 清除；需要清除 `CONTROLLER_EVENTS` 中所有贡献事件位，中断才会 de-assert。 (doc/theory_of_operation.md:88-110)
- 规格给出的软件恢复路径主要有两条：其一，将 `CTRL.ENABLEHOST` 清 0 结束当前事务，并清 FIFO 以便开始新事务；其二，清 FIFO 后不结束事务，而是向 FMTFIFO 写入新的 FDATA 指示项继续传输。 (doc/theory_of_operation.md:88-110)
- 若选择第二条恢复路径，写入 FMTFIFO 的第一个 entry 应将 `FDATA.START` 置 1，以产生 repeated start。 (doc/theory_of_operation.md:88-110)
- 软件随后应清除 `CONTROLLER_EVENTS.NACK`，以便继续下一次操作。 (doc/theory_of_operation.md:88-110)
- 若软件响应不及时，Halt-on-NACK 可能有问题，因此存在 timeout 机制，可自动产生 STOP 结束事务并回到 idle halt 状态。 (doc/theory_of_operation.md:88-110)
- 该 timeout 由 `HOST_NACK_HANDLER_TIMEOUT` CSR 配置，用于设置硬件终止事务前的延迟。 (doc/theory_of_operation.md:88-110)
- timeout 发生时，`CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT` 会被置位，并且该条件也会使 `controller_halt` 中断 assert 或保持 assert。 (doc/theory_of_operation.md:88-110)
- 与原始 NACK event 类似，timeout bit 也会使 Controller Module 保持 halted，直到该 bit 被清除。 (doc/theory_of_operation.md:88-110)
- 要继续新事务，软件应确保 `controller_halt` 已被处理，且所有贡献事件位都已清除。 (doc/theory_of_operation.md:88-110)
- 当 FSM 首次因 unexpected NACK halt 时，当前事务仍在进行；Controller 在 (N)ACK bit 的 hold time 后停止，且 SCL 保持 asserted low。 (doc/theory_of_operation.md:88-110)
- 若发生 NACK handling timeout，或 `CTRL.ENABLEHOST` 被清除，FSM 会在发送 STOP condition 后再次 halt。 (doc/theory_of_operation.md:88-110)
- STOP condition 会终止事务，使 FSM halted 在 “bus idle” 状态，并释放 SDA 和 SCL。 (doc/theory_of_operation.md:88-110)
- `HOST_NACK_HANDLER_TIMEOUT` 的用途是 Host-Mode 下 unhandled NACK 的 timeout，超时后硬件自动结束事务。 (doc/registers.md:829-845)
- 若 active Controller-Transmitter transfer 收到 Target 的 NACK，会置 `CONTROLLER_EVENTS.NACK`，使 Controller FSM halt 等待软件介入，并可能拉起 `controller_halt`。 (doc/registers.md:829-845)
- 在 halted 期间，active transaction 不会被结束，不会创建 STOP condition；block 会 assert SCL 并释放 SDA。 (doc/registers.md:829-845)
- 该 timeout 可作为慢软件响应的 backstop，也可作为短 timeout 的 convenience，用于自动产生 STOP。 (doc/registers.md:829-845)
- timeout 过期后，Controller FSM 会在 bus 上产生 STOP，置 `CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT`，并回到 idle state 后 halt，直到该 bit 被清除。 (doc/registers.md:829-845)
- `HOST_NACK_HANDLER_TIMEOUT` 的 enable bit 必须置位，该功能才会工作；reset default 为 `0x0`。 (doc/registers.md:829-845)
- `HOST_NACK_HANDLER_TIMEOUT` offset 为 `0x74`，`CONTROLLER_EVENTS` offset 为 `0x78`。 (doc/registers.md:21-38)
- `controller_halt` 中断不仅可能由 NACK 触发，也可能由 bus timeout、arbitration lost 等其他 halt-causing events 触发；它是 status type，需要清除所有 triggering event latches 才会 deassert。 (doc/theory_of_operation.md:360-399)
- `FDATA.NAKOK` 表示某些 I2C command 不要求 ACK；若该 flag 被 assert，则即使没有收到 ACK，也不应 raise interrupt。 (doc/theory_of_operation.md:40-79)
- `FDATA.NAKOK` 与 `READB` 不兼容。 (doc/theory_of_operation.md:40-79)
- Controller Module 可在没有 exceptional event 时继续处理 FMT FIFO 命令；若收到 unexpected NACK、发生 bus timeout 或 arbitration lost，module 会 halt，且没有软件介入不会继续处理命令。 (doc/theory_of_operation.md:76-86)
- Bus timeout 或 stretch timeout 是另一类 timeout：`TIMEOUT_CTRL` 可配置 stretch timeout 或 bus timeout；若 active Controller 发生 bus timeout，会置 `CONTROLLER_EVENTS.BUS_TIMEOUT` 并 halt Controller。 (doc/theory_of_operation.md:315-334)

### 2. 定位代码

#### 2.1 控制器侧 RTL / CSR

- `i2c_controller_fsm` 端口包含控制器 NACK handling 相关信号：`unhandled_unexp_nak_i`、`unhandled_nak_timeout_i`、`host_nack_handler_timeout_i`、`host_nack_handler_timeout_en_i`、`event_nak_o`、`event_unhandled_nak_timeout_o`。 (rtl/i2c_controller_fsm.sv:8-68)
- `i2c_controller_fsm` 中 `incr_nak_cnt` 在 `unhandled_unexp_nak_i`、`host_enable_i`、`state_q == Idle`、`host_nack_handler_timeout_en_i` 且 `!unhandled_nak_timeout_i` 时递增。 (rtl/i2c_controller_fsm.sv:293-404)
- `i2c_controller_fsm` 的 state enum 包含 `Idle`、`Active`、`PopFmtFifo`、`SetupStart`、`ClockStop` 等 host mode 状态。 (rtl/i2c_controller_fsm.sv:293-404)
- 在 `Idle` 状态输出中，若 `trans_started`，`host_idle_o` 为 0 且 `scl_d` 为 0。 (rtl/i2c_controller_fsm.sv:293-404)
- 在 `Idle` 状态 transition 中，若 `unhandled_unexp_nak_i`、`unhandled_nak_timeout_i` 或 `halt_controller_i` 成立，FSM 会停留在 Idle 等待软件处理 unexpected NACK。 (rtl/i2c_controller_fsm.sv:584-670)
- 在 `Idle` 状态 transition 中，若 `trans_started` 且 `unhandled_nak_cnt_expired`，则 `auto_stop_d` 置 1，并进入 `ClockStop`。 (rtl/i2c_controller_fsm.sv:584-670)
- 在 `Idle` 状态 transition 中，若 `trans_started` 且 `host_enable_i` 为 0，则 `auto_stop_d` 置 1，并进入 `ClockStop`。 (rtl/i2c_controller_fsm.sv:584-670)
- `i2c_core` 将 `reg2hw.controller_events.nack.q` 赋给 `unhandled_unexp_nak`。 (rtl/i2c_core.sv:318-384)
- `i2c_core` 注释说明：作为 controller-transmitter 时，若 Target NACK 字节且未设 `NAKOK`，会 assert `controller_halt`，FSM halt 直到软件介入，并置 `controller_events.nack`。 (rtl/i2c_core.sv:318-384)
- `i2c_core` 将 `FDATA.NAKOK` 映射到 `fmt_flag_nak_ok`，并且 `fmt_fifo_wvalid` 依赖 `reg2hw.fdata.nakok.qe`。 (rtl/i2c_core.sv:318-384)

#### 2.2 控制器侧 testbench / sequence

- `i2c_host_may_nack_vseq` 是控制器侧场景：它使用 base class 产生正常 DUT-Controller 事务，并替换 agent sequence，使其可能随机 NACK 任意被发送的字节。 (dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44)
- 该 vseq 在 `i2c_init` 中使能 `host_nack_handler_timeout.en`，并将 `host_nack_handler_timeout.val` 设为 `30'd5000`。 (dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44)
- 该 vseq 要求 agent 处于 TARGET-Mode，并创建 `i2c_target_may_nack_seq` 来驱动可能 NACK 的 agent 行为。 (dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44)
- `i2c_env_cfg` 提供控制器/agent 相关配置，例如 `use_intr_handler`、`wr_pct`、`rd_pct`、`bad_addr_pct`、`min_data`、`max_data` 等。 (dv/env/i2c_env_cfg.sv:1-76)
- `i2c_scoreboard` 注释将 “Agent-Target feedback (NACK's, clock_stretching)” 列为 DUT 输入之一，并将 “Dut-Controller transactions/transfers” 列为 DUT 输出之一。 (dv/env/i2c_scoreboard.sv:1-61)
- `i2c_base_vseq` 提供 `generate_agent_controller_stimulus`，用于生成 Agent-Controller 刺激事务。 (dv/env/seq_lib/i2c_base_vseq.sv:749-807)
- `i2c_base_vseq` 的 `ack_stop_stim_modifier` 用于产生 `unexp_stop` 相关刺激，不是 controller-NACK 的专门路径。 (dv/env/seq_lib/i2c_base_vseq.sv:949-1033)
- `i2c_reference_model` 的 `rdata_read` 用于根据 RXFIFO 读数据完成 DUT-Controller read item 的 expectation。 (dv/env/i2c_reference_model.sv:439-511)

#### 2.3 与 target NACK（DUT 作为 Target 主动 NACK）路径的区分

- Target NACK 是 Target Module 在 (N)ACK phase 回复 NACK，表示无法接受该 byte 或 command；该 NACK response 在事务内 sticky。 (doc/theory_of_operation.md:214-236)
- Target NACK 的决策会体现在 ACQ FIFO 中；首个被 NACK 的事务总会以 `NACK_STOP` signal 结束。 (doc/theory_of_operation.md:214-236)
- Target NACK 的原因包括 stretch timeout、target arbitration lost、controller SCL low period 过短、software directed NACK 等。 (doc/theory_of_operation.md:214-236)
- `i2c_target_fsm` 中 `TransmitAckPulse` 若观察到 `host_ack` 为 0，会进入 `WaitForStop`，表示 host NACK 后等待 STOP。 (rtl/i2c_target_fsm.sv:814-912)
- `i2c_target_fsm` 使用 `nack_transaction_d`、`event_target_nack_o` 等信号记录 target 侧 NACK transaction。 (rtl/i2c_target_fsm.sv:303-408)
- `i2c_target_fsm` 包含 `StretchAddr`、`StretchTx`、`StretchAcqFull`、`StretchAcqSetup` 等 target clock-stretch 状态，这些属于 target 路径。 (rtl/i2c_target_fsm.sv:232-315)
- `i2c_target_fsm` 中 `stretch_tx` 与 TX FIFO valid、unhandled TX stretch event、ACQ FIFO depth 相关，用于 target read path 的 stretch 判断。 (rtl/i2c_target_fsm.sv:659-750)
- `i2c_target_fsm` 中 `AddrAckWait`、`AcquireAckWait` 等状态会根据 `nack_addr_after_timeout_i`、`nack_transaction_q`、stretch 条件决定 ACK/NACK 或进入 stretch/WaitForStop。 (rtl/i2c_target_fsm.sv:659-750)
- `i2c_target_fsm` 的 `Idle` 状态中，若 `target_enable_i` 突然 drop，会立即回到 `Idle`；注释说明 host mode 会尝试 graceful termination，而 target 不采用同样处理。 (rtl/i2c_target_fsm.sv:968-1044)
- `i2c_target_nack_acqfull_vseq` 是 DUT-Target 自动 NACK 场景：填满 ACQFIFO，等待 `TARGET_TIMEOUT_CTRL` 超时后 NACK，并检查 `TARGET_NACK_COUNT`。 (dv/env/seq_lib/i2c_target_nack_acqfull_vseq.sv:1-81)
- `i2c_target_nack_acqfull_addr_vseq` 是 DUT-Target 场景，使能 `CTRL.NACK_ADDR_AFTER_TIMEOUT`，并在 ACQFIFO full 时检查 address-byte NACK 行为。 (dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73)
- `i2c_target_nack_txstretch_vseq` 是 DUT-Target 场景，使能 `CTRL.TX_STRETCH_CTRL_EN`，通过 read transaction 和 `TARGET_TIMEOUT_CTRL` 超时检查 NACK。 (dv/env/seq_lib/i2c_target_nack_txstretch_vseq.sv:1-87)
- `TARGET_NACK_COUNT` 记录 I2C target 自上次读取以来 NACK 新 transaction 的次数；读取会清除它，达到最大值后保持。 (data/i2c.hjson:957-1027)
- `TARGET_ACK_CTRL` 用于 mid-transfer (N)ACK phase handling，包括 `NBYTES` 和 `NACK` 字段。 (doc/registers.md:765-769)
- `TARGET_ACK_CTRL` 的 `NACK` 字段用于 software directed NACK；若 software 选择 NACK，后续 NACKing 行为与 stretch timeout 类似。 (data/i2c.hjson:957-1027)

### 3. 下一步建议

- 建议以 `i2c_host_may_nack_vseq` 作为 controller-NACK 的 directed 入口，因为它已经让 DUT 作为 Controller，agent 作为 Target 并可能随机 NACK 字节。 (dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44)
- 建议先建立最小 controller-NACK 场景：DUT-Controller 发起 write，agent-Target 对 address byte 或 data byte 返回 NACK，且对应 FDATA 不设置 `NAKOK`。 (dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44)
- 在该场景下，建议检查 `CONTROLLER_EVENTS.NACK` 是否置位，因为 RTL 将 `controller_events.nack.q` 作为 `unhandled_unexp_nak`。 (rtl/i2c_core.sv:318-384)
- 建议检查 `controller_halt` 是否按规格 assert，因为 unexpected NACK 通常会触发该 status interrupt。 (doc/theory_of_operation.md:88-110)
- 建议检查 Controller FSM 是否进入/停留在 `Idle`，并且若 `trans_started` 则 SCL 保持 low；这与规格中 first halt 后 transaction 未结束、SCL asserted low 的描述一致。 (rtl/i2c_controller_fsm.sv:584-670)
- 建议检查 first halt 后 SDA 是否 released，因为 `HOST_NACK_HANDLER_TIMEOUT` 规格说明 halted 期间 block assert SCL 并 leave SDA released。 (doc/registers.md:829-845)
- 建议验证恢复路径 1：清 FIFO 后将 `CTRL.ENABLEHOST` 清 0，检查是否自动产生 STOP，FSM 是否回到 bus idle，SDA/SCL 是否释放，然后清除 `CONTROLLER_EVENTS.NACK` 再发起新事务。 (doc/theory_of_operation.md:88-110)
- 建议验证恢复路径 2：清 FIFO 后不结束事务，而是向 FMTFIFO 写入新的 FDATA，且第一个 entry 的 `FDATA.START` 置 1 以产生 repeated start，然后清除 `CONTROLLER_EVENTS.NACK` 并检查传输继续。 (doc/theory_of_operation.md:88-110)
- 建议验证 timeout 路径：配置 `HOST_NACK_HANDLER_TIMEOUT.EN=1` 和较短 `VAL`，在收到 NACK 后故意不清 `CONTROLLER_EVENTS.NACK`，检查 `CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT` 是否置位、`controller_halt` 是否保持、FSM 是否自动进入 `ClockStop` 并产生 STOP。 (doc/theory_of_operation.md:88-110)
- 建议在 timeout 路径中确认 RTL 的 timeout 计数条件：`incr_nak_cnt` 需要 `unhandled_unexp_nak_i`、`host_enable_i`、`state_q == Idle`、timeout enable 且尚未 timeout。 (rtl/i2c_controller_fsm.sv:293-404)
- 建议在 timeout 后检查所有 contributing event bits 都清除后 `controller_halt` 才 de-assert，因为该中断是 status type。 (doc/theory_of_operation.md:88-110)
- 建议增加 `FDATA.NAKOK` 路径：对预期会 NACK 的 byte 设置 `NAKOK`，检查该 NACK 不产生 `controller_halt`/`CONTROLLER_EVENTS.NACK`，FSM 继续处理后续 FMTFIFO 项；同时避免将 `NAKOK` 与 `READB` 组合，因为规格说明二者不兼容。 (doc/theory_of_operation.md:40-79)
- 建议在 RTL 检查点中确认 `fmt_flag_nak_ok` 来自 `FDATA.NAKOK`，且 `fmt_fifo_wvalid` 依赖 `nakok.qe`，以便定位 NAKOK 配置是否正确进入 FMTFIFO。 (rtl/i2c_core.sv:318-384)
- 建议将 target-NACK 用例与 controller-NACK 用例分开统计：`i2c_target_nack_acqfull_vseq`、`i2c_target_nack_acqfull_addr_vseq`、`i2c_target_nack_txstretch_vseq` 验证的是 DUT-Target 主动 NACK，应检查 `TARGET_NACK_COUNT`、ACQFIFO `NACK_STOP` 等 target 侧结果，而不是 `CONTROLLER_EVENTS.NACK`。 (dv/env/seq_lib/i2c_target_nack_acqfull_vseq.sv:1-81)
- 建议在 scoreboard/reference model 检查中明确区分两类 NACK：controller 侧应检查 `controller_halt`、`CONTROLLER_EVENTS.NACK`、`CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT` 和 bus STOP；target 侧应检查 ACQFIFO、`TARGET_NACK_COUNT`、`TARGET_ACK_CTRL` 等。 (dv/env/i2c_scoreboard.sv:1-61)
- 建议不要将验证记忆中的 `i2c_target_stretch_timeout` 日志当作真实 controller-NACK 失败单；该日志明确标注为 SAMPLE FIXTURE / fictional VCS/UVM sim log，不是真实 run。 (data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10)
- 建议将 memory 中 “unexpected NACK after stretch timeout” 的 UVM_ERROR 仅视为样例模板，因为同包日志标注为 sample fixture，且相关 Verdi/compile/conclusion 条目也都是 sample fixture 或 stretch 相关。 (data/memory/samples/sim/i2c_target_stretch_timeout.log:6-10)
- 建议在后续真实回归前，先确认是否存在专门的 controller-NACK 波形或日志；本包 memory 中只有 stretch 相关 sample fixture，没有已确认的 controller-NACK 失败结论。 (data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6)
- 建议若需要追溯 memory 中 stretch 相关结论，应注明其 sample fixture 属性，例如 controller FSM stretch detect 结论和 target stretch 结论都标注为 sample fixture。 (rtl/i2c_controller_fsm.sv:171-181)

### Gaps

- 本包提供的 testplan 摘录中未看到 controller-NACK 专门 testpoint，仅看到 `target_mode_arbitration_lost` 等 target 侧 testpoint。 (data/i2c_testplan.hjson:866-925)
- 本包提供的 registers 摘录未给出 `CONTROLLER_EVENTS` 的完整字段位定义，只给出 offset 以及 `NACK`/`UNHANDLED_NACK_TIMEOUT` 的功能描述。 (doc/registers.md:21-38)
- 本包未给出 `CTRL.ENABLEHOST` 的字段位定义，只有功能描述中引用该 bit 用于结束事务。 (doc/theory_of_operation.md:88-110)
- 本包未给出 `FDATA` 的完整字段位定义，只有功能描述和 `i2c_core` 中 `FDATA.NAKOK` 到 `fmt_flag_nak_ok` 的连线。 (doc/theory_of_operation.md:40-79)
- 本包提供的 scoreboard/reference model 片段未展示针对 `controller_halt`、`CONTROLLER_EVENTS.NACK` 或 `CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT` 的专项检查逻辑。 (dv/env/i2c_scoreboard.sv:1-61)
- 本包验证记忆未进入真实 controller-NACK 失败结论；相关 memory 条目是 clock-stretch 相关的 sample fixture，不应作为已确认硅前失败。 (data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10)
- 本包 memory 中的 stretch 相关结论也标注为 sample fixture，因此不能直接用于确认 controller-NACK 行为。 (doc/theory_of_operation.md:185-191)