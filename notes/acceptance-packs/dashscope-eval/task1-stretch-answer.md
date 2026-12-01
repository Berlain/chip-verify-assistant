<reasoning>
我们需要回答中文，且必须只根据打包材料和验证记忆。任务：Target clock stretching。需要三个小节：查规格、定位代码、下一步建议。硬性规则：每条事实带引用 path:start-end，与包内 citation 一致。只能使用包内事实。包内没有写 Gaps。不要完整 testbench，不声称跑回归，不自动修 bug。验证记忆中标注 sample fixture / SAMPLE FIXTURE 的失败用例和日志只是样例模板，不是真实回归结果，不得当作已确认硅前失败。说明桶仅系统说明。引用路径保持原文。

需要仔细收集所有可用引用：
Spec:
- doc/theory_of_operation.md:185-191 Target Clock Stretching: target can pause by holding SCL low; 3 cases: after target receives address but before pushing to ACQ FIFO; before (N)ACK bit completes during write; after ACK bit sent by controller-transmitter during read; note CTRL.NACK_ADDR_AFTER_TIMEOUT makes possible stretch immediately before ACK bit of address but undocumented.
- doc/theory_of_operation.md:193-196 Stretching after address read: start -> address/RW written into ACQ FIFO; if no space, target stretches after ACK bit and waits for software; acq_stretch interrupt.
- doc/theory_of_operation.md:198-203 Stretching during write: if controller tries to write data byte into ACQ FIFO when no space, clock stretched before rising edge of SCL on ACK bit; also if Target ACK Control Mode enabled and Auto ACK Counter reached 0; acq_stretch interrupt.
- doc/theory_of_operation.md:205-212 Stretching during read: start and read command may stretch if TX FIFO empty; if more than 1 entry in ACQ FIFO; if unhandled event in TARGET_EVENTS; tx_stretch interrupt.
- doc/theory_of_operation.md:124-132 Target Module: supports clock stretching; Target ACK Control can stretch until software decide; can observe SMBus max cumulative target clock extension.
- doc/registers.md:792-807 TARGET_ACK_CTRL.NBYTES: remaining bytes target may ACK automatically; if CTRL.ACK_CTRL_EN=1, target stretches at (N)ACK phase if CSR 0; reset to 0 at beginning of each Write transfer; writes accepted while stretching; always ACK address if ACQ FIFO space; data bytes stop at (N)ACK and stretch when 0; count decreases per ACK'd data byte; full ACQ FIFO can halt at beginning of new byte; ACK control additional sync point during (N)ACK instead of after; TARGET_TIMEOUT_CTRL applies, stretching past timeout automatic NACK; SMBus mid-transfer (N)ACK.
- doc/registers.md:724-732 TARGET_TIMEOUT_CTRL: internal stretching timeout control; when stretched beyond this time send NACK for incoming data bytes or release SDA for outgoing data bytes; address byte behavior configurable via CTRL.ACK_ADDR_AFTER_TIMEOUT; count accumulates stretching time over transaction; equivalent SMBus cumulative target clock extension time.
- doc/registers.md:880-889 TARGET_EVENTS: latched events that can cause target module to stretch clock at beginning of read transfer; these events cause TX FIFO-related stretching even when TX FIFO has data; bits set must be written 1 to clear tx_stretch interrupt; gate to prevent responding with unrelated leftover data.
- doc/theory_of_operation.md:360-399 Controller Module interrupts: normal clock stretching does not count as SCL interference; if target holds SCL low and stretched any given SCL cycle for more than TIMEOUT_CTRL.VAL clock ticks, stretch timeout interrupt asserted. Also scl_interference not raised for stretching; may raised if target allows SCL high then pulls low before end of current clock cycle.
- README.md:17-49 Features: automatic clock stretching in target mode; target only compatible with controllers that support clock stretching; interrupts in target mode for TX FIFO empty during read, TX FIFO nonempty at end of read, TX overflow and ACQ FIFO full, controller sending STOP after ACK, controller ceasing to send SCL pulses.
- data/i2c.hjson:957-1027: TARGET_TIMEOUT_CTRL fields? It has desc Clock stretching timeout value in units input clock; EN enable timeout feature and send NACK once timeout reached. TARGET_NACK_COUNT: number of times target NACK'd new transaction since last read; reading clears; useful when ACQ FIFO full; max stays. TARGET_ACK_CTRL NBYTES and NACK: NACK when stretching on (N)ACK phase due to NBYTES 0, writing 1 causes NACK; NACK behavior same as stretch timeout; rest of transaction NACK'd including subsequent transfers; address byte subsequent transfers follow CTRL.NACK_ADDR_AFTER_TIMEOUT; auto clears. ACQ_FIFO_NEXT_DATA: pending data byte; only valid while stretching in (N)ACK phase indicated by STATUS.ACK_CTRL_STRETCH.
- data/i2c_testplan.hjson:500-574: host_mode_clock_stretching: host-mode support for targets clock-stretching; verify robust long/short; restriction THIGH >= 4; target deassertion may not synchronous; agent may release SCL asynchronously; stimulus DUT/Agent Host/Target; random clk_i and timing; ensure coverage around lower bound THIGH; agent stretch SCL randomized; checking data correct, transactions complete, documented restrictions. target_mode_tx_stretch_ctrl: TX_STRETCH_CTRL feature prevents TX? stimulus target/host; enable and write TX FIFO prior to transfer; transactions with multiple transfers RSTART; checking TARGET_EVENTS.TX_PENDING high for new reads when enabled; target holds SCL low and does not continue until TX_PENDING cleared.

RTL:
- rtl/i2c_target_fsm.sv:8-73 module ports: scl_i, scl_o, sda_i, sda_o, target_enable_i, tx_fifo_rvalid_i, tx_fifo_rready_o, tx_fifo_rdata_i, acq_fifo_wvalid_o, acq_fifo_wdata_o, acq_fifo_depth_i, acq_fifo_full_o, target_idle_o, t_r_i, tsu_dat_i, thd_dat_i, nack_timeout_i, nack_timeout_en_i, nack_addr_after_timeout_i, arbitration_lost_i, bus_timeout_i, unhandled_tx_stretch_event_i, ack_ctrl_mode_i, auto_ack_cnt_o, auto_ack_load_i, auto_ack_load_value_i, sw_nack_i, ack_ctrl_stretching_o, acq_fifo_next_data_o, target_address0_i, target_mask0_i, target_address1_i, target_mask1_i, event_target_nack_o, event_cmd_complete_o, event_tx_stretch_o, event_unexp_stop_o, event_tx_arbitration_lost_o, event_tx_bus_timeout_o, event_read_cmd_received_o.
- rtl/i2c_target_fsm.sv:66-142 internal: tcount, stretch_active_cnt, actively_stretching, ack_ctrl_stretching, nack_transaction_q, scl_d, sda_d, restart_det_q, address_match, xact_for_us, xfer_for_us, input_byte, acq_fifo_plenty_space, acq_fifo_full_or_last_space, stretch_addr, stretch_rx, stretch_tx, nack_timeout, expect_stop, auto_ack_cnt_q, can_auto_ack, bit_idx, bit_ack, rw_bit, host_ack.
- rtl/i2c_target_fsm.sv:131-237: counter functions; stretch_active_cnt increments when actively_stretching, clears on start_detect_i && target_idle_o; auto_ack_cnt_q loads when auto_ack_load_i && ack_ctrl_stretching; can_auto_ack = !ack_ctrl_mode_i || auto_ack_cnt_q > 0; ack_ctrl_stretching_o; acq_fifo_next_data_o = input_byte; nack_transaction; scl_i_q; restart/xact/xfer; bit_ack = bit_idx==8; bit counter; address match.
- rtl/i2c_target_fsm.sv:232-315: address match; input_byte shift on posedge SCL; host_ack register; artificial acq_fifo_wready to ensure space for stop/repeat start and NACK; acq_fifo_remainder, acq_fifo_plenty_space >2, acq_fifo_full_or_last_space <=1; state definitions include StretchAddrAck, StretchAddrAckSetup, StretchAddr, StretchTx, StretchTxSetup, StretchAcqFull, StretchAcqSetup; rw_bit_q; tx_fifo_rdata bit reverse.
- rtl/i2c_target_fsm.sv:488-583: AcquireAckHold: auto_ack_cnt_d decrement; acq_fifo_wvalid_o = ~stretch_rx; acq_fifo_wdata_o = {AcqData, input_byte}; StretchAddrAck: scl_d=0, actively_stretching=stretch_addr; if nack_timeout, nack_transaction_d=1, record AcqNackStart if space; StretchAddrAckSetup: sda_d=0, scl_d=0; StretchAddr: scl_d=0, actively_stretching=stretch_addr; if nack_timeout record; else if !stretch_addr write AcqRestart/AcqStart; StretchTx: scl_d=0, actively_stretching=stretch_tx; if nack_timeout nack_transaction_d=1; StretchTxSetup: sda_d = tx_fifo_rdata[bit_idx], transmitting_o=1; StretchAcqFull: target stretches when acq_fifo full (cut).
- rtl/i2c_target_fsm.sv:738-827: AddrAckHold: if nack_transaction_q WaitForStop; else if stretch_addr StretchAddr; else if rw_bit_q TransmitWait; else AcquireByte. TransmitWait: if stretch_tx StretchTx else TransmitSetup. Transmit states. TransmitAckPulse.
- rtl/i2c_target_fsm.sv:814-912: TransmitAckPulse; WaitForStop; AcquireByte; AcquireAckWait: if nack_transaction_q WaitForStop; else if stretch_rx StretchAcqFull; else AcquireAckSetup; AcquireAckSetup/Pulse/Hold; StretchAddrAck: if nack_timeout WaitForStop else if !stretch_addr StretchAddrAckSetup; StretchAddrAckSetup -> AddrAckSetup; StretchAddr: if nack_timeout WaitForStop else if !stretch_addr ... (cut)
- rtl/i2c_target_fsm.sv:902-983: StretchAddrAckSetup; StretchAddr: if nack_timeout WaitForStop else if !stretch_addr state_d = rw_bit_q ? StretchTx : AcquireByte; StretchTx: event_tx_stretch_o=1; if nack_timeout WaitForStop else if !stretch_tx state_d=StretchTxSetup, load tSetupData, event_tx_stretch_o=0; StretchTxSetup -> TransmitSetup; StretchAcqFull: if nack_timeout || (sw_nack_i && !can_auto_ack) WaitForStop; else if ~stretch_rx StretchAcqSetup, load tSetupData; StretchAcqSetup -> AcquireAckSetup.
- rtl/i2c_controller_fsm.sv:8-68 module ports: host_enable_i, halt_controller_i, fmt_fifo, rx_fifo, host_idle_o, timing, sda_interference_i, stretch_timeout_i, timeout_enable_i, host_nack_handler_timeout_i/en, event_stretch_timeout_o etc.
- rtl/i2c_controller_fsm.sv:128-208: tcount; clk_stretch: stretch_idle_cnt increments when stretch_en && !scl_i; comments: TARGET can stretch when host drives SCL 0; HOST cannot know until release SCL; min 3-cycle round trip (1 output flop, 2 input synchronizer); really 1+t_r+2; stretch_predict_cnt_threshold = 2 + t_r_i; stretch_predict_cnt_expired when stretch_idle_cnt == threshold; unhandled_nak_cnt.
- rtl/i2c_controller_fsm.sv:293-404: state definitions; state_outputs: stretch_en=0; Idle; SetupStart: stretch_en=trans_started; if trans_started && !scl_i && scl_i_q ctrl_symbol_failed; else if tcount_q==1 log_start; HoldStart.
- rtl/i2c_controller_fsm.sv:664-759: SetupStart: if trans_started && !scl_i && !scl_i_q && stretch_predict_cnt_expired remain SetupStart; HoldStart; ClockPulse: if !scl_i && !scl_i_q && stretch_predict_cnt_expired remain; ClockLowAck; ClockPulseAck: if !scl_i && !scl_i_q && stretch_predict_cnt_expired remain; etc.

Testbench:
- dv/env/i2c_env_cov.sv:1-54: interrupt covergroup: cp_stretch_timeout intr_state[7] host target stretches beyond timeout; cp_tx_stretch intr_state[10] target stretching clocks for read command, level status; cp_acq_stretch intr_state[12] ACQ FIFO full, level status; cp_host_timeout intr_state[14] host stops sending clock.
- dv/env/i2c_env_cov.sv:274-355: covergroup i2c_scl_stretch_cg: host mode stretch detected if cio_scl_en_o not asserted but cio_scl_i low; if cycles exceed timeout intr_stretch_timeout raised; target mode SCL stretch due to three scenarios: ACQ full address or write data indicated by intr_acq_stretch; read transaction TX FIFO empty and ACQ FIFO has read transaction indicated by intr_tx_stretch; read transaction ACQ FIFO more than one entry indicated by intr_tx_stretch. Coverpoints acq_fifo_size, tx_fifo_size.
- dv/env/seq_lib/i2c_base_vseq.sv:79-141: timing properties including t_timeout max time target may stretch, e_timeout; host_timeout_ctrl; read_byte_q; expected_intr.
- dv/env/seq_lib/i2c_base_vseq.sv:378-463: initialization: host_timeout_ctrl, clear fifos, enable clear interrupts; wait_for_target_idle; get_timing_values: timing_cfg.enbTimeOut=e_timeout, tTimeOut=t_timeout, derived timing; tClockLow -1 due flopped.
- dv/env/seq_lib/i2c_base_vseq.sv:595-676: print_time_property includes t_timeout, e_timeout.
- dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:1-90: test checks TX_STRETCH_CTRL feature (CSR.CTRL.TX_STRETCH_CTRL_EN); stimulates read transfers after filling TXFIFO; awaits tx_stretch interrupt, checks TARGET_EVENTS.TX_PENDING set; clears pending; checks pending interrupt not asserted again; checks SCL remains low until bit cleared; pre_start: only read, min_xfer_len=3, ack_ctrl_en=0; initialization: enable ctrl.tx_stretch_ctrl_en; body: count_edge_intr(TxStretch), spinwait tx_pending=1, check scl_io=0, wait SCL release fatal if while TX_PENDING, spinwait tx_pending=0.
- dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:79-173: hooks; proc_intr_cmdcomplete checks tx_stretch poscnt/negcnt equal transfer_cnt; proc_intr_txstretch checks target_events.tx_pending=1, scl_io=0, poscnt transfer_cnt+1, negcnt transfer_cnt, clears tx_pending; proc_intr_acqthreshold reads ACQ FIFO to prevent >1 entry.
- dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73: directed test exercises automatic-nack'ing; extends acqfull; enables CTRL.NACK_ADDR_AFTER_TIMEOUT; neglects clearing ACQFIFO between runs; expects DUT automatically stretch into NACK; testpoint: NACK when ACQFIFO full; stimulate writes fill ACQFIFO then allow TARGET_TIMEOUT_CTRL elapse; check nack; check nack all remaining bytes; TARGET_NACK_COUNT records NACK'd bytes; reading clears; NACK on address-byte from stretch-timeout; pre_start: stim_cnt_limit <=255, seq_runtime_us=0, ral.ctrl.nack_addr_after_timeout=1, assertion off AcqWriteStableBeforeHandshake_A; end_of_stim_hook: backdoor check target_nack_count == stim_cnt; don't cleanup acqfifo.
- dv/env/i2c_scoreboard.sv:1-61: scoreboard for i2c transfers; DUT outputs include DUT-Target feedback NACKs, clock_stretching; CSR accesses influence bus traffic by clock-stretching, nack-ing due FIFO level, timing-out.
- dv/env/seq_lib/i2c_glitch_vseq.sv:1-71: glitch sequence forces internal variables, FSM state transitions; includes state definitions and arrays including StretchTx, StretchTxSetup, StretchAcqFull, StretchAddr, AddrAckWait etc; invalid start states StretchAcqSetup, StretchAddrAck, StretchAddrAckSetup.

Memory:
- memory conclusion: Controller FSM detects target stretch on scl_i (cio_scl_i) (rtl/i2c_controller_fsm.sv:171-181): controller FSM does not see cio_scl_i by that name: i2c.sv ties cio_scl_i to i2c_controller_fsm.scl_i. Stretch detected only after host releases SCL and min round-trip delay; if scl_i still low target stretching. thigh >=4. sample fixture.
- memory failing_case: i2c_target_stretch_timeout: stretch timeout then unexpected NACK (data/memory/samples/sim/i2c_target_stretch_timeout.log:6-10): sample? It says failing_case but not explicitly SAMPLE FIXTURE? The log citation has UVM_ERROR. Need not treat as real. The memory tool_result explicitly SAMPLE FIXTURE. We can mention as sample fixture only, not real.
- memory tool_result: VCS sim log sample fixture fictional.
- memory conclusion: Target stretches SCL in three documented cases (doc/theory_of_operation.md:185-191) sample fixture.
- memory failing_case: Verdi text export sample fixture, signals cio_scl_i=0, cio_scl_o=0, stretch_timeout=1, acq_fifo_full=1, stretch_predict_cnt_expired=1; source window approx lines 160-181.

Need answer with citations. Need be careful: every fact must have citation. We can structure with bullet facts and citations. For code location, cite RTL and testbench. For next steps, executable verification steps, not complete testbench. We can propose steps based on pack: use existing sequences, covergroups, CSRs, check signals. Need not claim ran regression. Need include Gaps: e.g. exact assignment of stretch_addr/stretch_rx/stretch_tx combinational logic not in pack; exact intr status mapping? We have covergroup and spec. Exact RTL for acq_stretch interrupt generation not in pack? We have event_tx_stretch_o, but not acq_stretch event generation. We can say not in pack. Exact CTRL.TX_STRETCH_CTRL_EN field doc? We have testplan and vseq, but not register doc for CTRL.TX_STRETCH_CTRL_EN? It is referenced in vseq and testplan. We can cite vseq/testplan. Exact STATUS.ACK_CTRL_STRETCH? We have data/i2c.hjson:957-1027 mentions indicated by STATUS.ACK_CTRL_STRETCH. But no full register doc. Need cite that.

Need ensure citations exactly path:start-end. Use e.g. doc/theory_of_operation.md:185-191. For multiple facts, each bullet with citation. If a sentence contains multiple facts, maybe each fact needs citation. We can make concise.

Need address:
1. 查规格：目标在何时、如何拉伸 SCL？软件可见行为、相关 CSR / 中断是什么？
- When: 3 cases from ToO 185-191. Also detailed:
  - after address read: if no ACQ FIFO space, stretches after ACK bit and waits software; acq_stretch (193-196).
  - during write: if controller tries to write data byte into ACQ FIFO no space, stretches before rising edge of SCL on ACK bit; also ACK Control Mode auto ack counter 0; acq_stretch (198-203).
  - during read: if TX FIFO empty; if ACQ FIFO >1; if unhandled TARGET_EVENTS; tx_stretch (205-212).
- How: target pauses by holding SCL low (185-191). Target ACK control: stretches at (N)ACK phase if NBYTES=0 and ACK_CTRL_EN=1; writes to NBYTES only accepted while stretching; full ACQ FIFO can halt at beginning of new byte; TARGET_TIMEOUT_CTRL applies; timeout automatic NACK (792-807). TARGET_TIMEOUT_CTRL: if stretched beyond time, send NACK for incoming data bytes or release SDA for outgoing; count accumulates over transaction; address behavior via CTRL.ACK_ADDR_AFTER_TIMEOUT (724-732). TARGET_EVENTS: latched events cause stretching at beginning of read, even if TX FIFO data; must write 1 to clear tx_stretch (880-889). TARGET_ACK_CTRL.NACK: writing 1 while stretching at (N)ACK due NBYTES=0 causes NACK, same as timeout, rest transaction NACK'd, auto clears (data/i2c.hjson:957-1027). TARGET_NACK_COUNT: number NACK'd new transactions since last read, read clears, useful when ACQ full (data/i2c.hjson:957-1027). ACQ_FIFO_NEXT_DATA valid while stretching in (N)ACK phase indicated by STATUS.ACK_CTRL_STRETCH (data/i2c.hjson:957-1027).
- Software visible behavior: interrupts: acq_stretch for address/write ACQ full (193-196,198-203); tx_stretch for read (205-212); host stretch_timeout if target stretches beyond TIMEOUT_CTRL.VAL (360-399). Target mode interrupts list in README: TX FIFO empty during read, TX FIFO nonempty at end of read, TX overflow and ACQ FIFO full, controller sending STOP after ACK, controller ceasing to send SCL pulses (README:17-49). Covergroup maps intr_state[10] tx_stretch level status, [12] acq_stretch level status, [7] stretch_timeout host (i2c_env_cov.sv:1-54).
- CSR: TARGET_ACK_CTRL.NBYTES, NACK; TARGET_TIMEOUT_CTRL; TARGET_EVENTS; TARGET_NACK_COUNT; ACQ_FIFO_NEXT_DATA; STATUS.ACK_CTRL_STRETCH; CTRL.ACK_CTRL_EN, CTRL.NACK_ADDR_AFTER_TIMEOUT, CTRL.TX_STRETCH_CTRL_EN (from vseq/testplan). Need cite CTRL.ACK_CTRL_EN from registers.md:792-807; CTRL.NACK_ADDR_AFTER_TIMEOUT from ToO 185-191 and target_nack_acqfull vseq; CTRL.TX_STRETCH_CTRL_EN from vseq 1-90 and testplan 500-574.
- Also note undocumented feature: CTRL.NACK_ADDR_AFTER_TIMEOUT can stretch immediately before ACK bit of address but not sufficiently DV/undocumented (ToO 185-191). Could mention in Gaps or spec.

2. 定位代码：相关 RTL（目标 FSM、控制器如何检测拉伸）和 testbench / sequence.
- Target FSM: module i2c_target_fsm ports and stretch states. Cite rtl/i2c_target_fsm.sv:8-73, 66-142, 232-315, 488-583, 738-827, 814-912, 902-983.
  - Ports include scl_o, acq_fifo_depth_i, tx_fifo_rvalid_i, ack_ctrl_mode_i, auto_ack_cnt_o, sw_nack_i, ack_ctrl_stretching_o, event_tx_stretch_o (8-73).
  - Internal stretch signals: actively_stretching, stretch_addr, stretch_rx, stretch_tx, ack_ctrl_stretching, stretch_active_cnt (66-142).
  - stretch_active_cnt increments when actively_stretching, clears on start & idle; auto_ack load only while ack_ctrl_stretching; can_auto_ack (131-237).
  - ACQ space logic: acq_fifo_plenty_space >2, acq_fifo_full_or_last_space <=1; artificial wready for stop/restart/NACK (232-315).
  - State definitions include StretchAddrAck, StretchAddr, StretchTx, StretchAcqFull etc (232-315).
  - AddrAckHold chooses StretchAddr if stretch_addr, TransmitWait if read, AcquireByte if write (738-827).
  - AcquireAckWait chooses StretchAcqFull if stretch_rx or nack_transaction (814-912).
  - StretchAddr: scl_d=0, actively_stretching=stretch_addr; if !stretch_addr write start/restart or go to StretchTx/AcquireByte; if nack_timeout WaitForStop (488-583, 902-983).
  - StretchTx: scl_d=0, actively_stretching=stretch_tx, event_tx_stretch_o=1; if !stretch_tx -> StretchTxSetup; if nack_timeout WaitForStop (488-583, 902-983).
  - StretchAcqFull: if nack_timeout or sw_nack_i && !can_auto_ack -> WaitForStop; else if ~stretch_rx -> StretchAcqSetup (902-983).
  - StretchAddrAck: scl_d=0, actively_stretching=stretch_addr; if nack_timeout record AcqNackStart (488-583, 814-912).
- Controller detection: i2c_controller_fsm. Cite rtl/i2c_controller_fsm.sv:8-68, 128-208, 293-404, 664-759.
  - Ports stretch_timeout_i, timeout_enable_i, event_stretch_timeout_o (8-68).
  - stretch_idle_cnt increments when stretch_en && !scl_i; threshold = 2 + t_r_i; stretch_predict_cnt_expired when count reaches threshold; comments min round trip and thigh >=4 (128-208).
  - stretch_en in SetupStart = trans_started (293-404).
  - States remain when !scl_i && !scl_i_q && stretch_predict_cnt_expired in SetupStart, ClockPulse, ClockPulseAck (664-759).
  - Memory conclusion: i2c.sv ties cio_scl_i to controller scl_i, detection after release and delay, thigh >=4; sample fixture. Cite memory path rtl/i2c_controller_fsm.sv:171-181. But note memory says sample fixture. We can cite as memory but mark sample fixture? The rule: memory sample fixture failures/logs not real. This conclusion is sample fixture. We can use facts? It says only use packed materials; memory is packed. But if sample fixture, maybe can mention as sample fixture not real. It's a conclusion, not failure. But to be safe, we can say “验证记忆（样例 fixture）指出...”. But every fact needs citation. We can include.
- Testbench/sequence:
  - i2c_env_cov.sv:1-54 interrupt coverpoints for stretch_timeout, tx_stretch, acq_stretch, host_timeout.
  - i2c_env_cov.sv:274-355 i2c_scl_stretch_cg: host mode stretch detection, target mode three scenarios, coverpoints acq/tx fifo size.
  - i2c_base_vseq.sv:79-141, 378-463, 595-676: t_timeout/e_timeout, host_timeout_ctrl, wait_for_target_idle, get_timing_values.
  - i2c_target_tx_stretch_ctrl_vseq.sv:1-90,79-173: directed TX stretch ctrl, checks TARGET_EVENTS.TX_PENDING, SCL low, tx_stretch interrupt.
  - i2c_target_nack_acqfull_addr_vseq.sv:1-73: ACQ full stretch timeout NACK, NACK_ADDR_AFTER_TIMEOUT, TARGET_NACK_COUNT.
  - i2c_scoreboard.sv:1-61: scoreboard considers DUT-Target clock_stretching and CSR influence.
  - i2c_glitch_vseq.sv:1-71: glitch state list includes stretch states, invalid start states.
  - testplan: data/i2c_testplan.hjson:500-574 host_mode_clock_stretching and target_mode_tx_stretch_ctrl.

3. 下一步建议：可执行验证步骤.
Need propose not complete testbench. Use existing pack items. Could list:
- For target ACQ stretch: configure target mode, fill ACQ FIFO to no space (or watermark 0), start write/address; check SCL held low in StretchAddr/StretchAcqFull states (rtl paths), acq_stretch interrupt (intr_state[12] per covergroup), then read ACQ FIFO and check release; check TARGET_NACK_COUNT if timeout. Cite spec and code and vseq.
- For read TX stretch: enable/disable TX_STRETCH_CTRL, write TX FIFO, start read; check TARGET_EVENTS.TX_PENDING, tx_stretch interrupt, SCL low until clear; use i2c_target_tx_stretch_ctrl_vseq pattern. Cite vseq/testplan.
- For ACK control stretch: enable ACK_CTRL_EN, set NBYTES=0, write data; check stretch at (N)ACK, ACQ_FIFO_NEXT_DATA valid, STATUS.ACK_CTRL_STRETCH, write NBYTES while stretching or NACK; check NACK behavior and TARGET_NACK_COUNT. Cite registers and RTL.
- For timeout: program TARGET_TIMEOUT_CTRL (VAL/EN) and CTRL.NACK_ADDR_AFTER_TIMEOUT; let stretch exceed; check automatic NACK, TARGET_NACK_COUNT, host stretch_timeout if DUT host. Cite registers, ToO, vseq, covergroup.
- For host detection: configure DUT host and agent target stretch; random thigh around lower bound 4, asynchronous SCL release; check host remains in stretch states, no data corruption, stretch_timeout if beyond TIMEOUT_CTRL; use testplan host_mode_clock_stretching. Cite testplan, controller FSM.
- Coverage: sample i2c_scl_stretch_cg and i2c_interrupts_cg; cover acq/tx fifo empty/not empty, intr acq/tx/stretch_timeout. Cite env cov.
- Assertions/monitor: check SCL low while stretch states and TX_PENDING; avoid SCL release while pending; use vseq checks. But not write code.
- Gaps: exact combinational definitions of stretch_addr/stretch_rx/stretch_tx not in pack; exact intr generation logic for acq_stretch/tx_stretch in i2c_core not in pack; full register docs for CTRL fields and STATUS.ACK_CTRL_STRETCH not fully in pack except references; real regression results not available; sample fixture logs not real.

Need ensure every fact has citation. In next steps, if we say “可以检查 SCL held low in StretchAddr” that's based on RTL. Need cite. If we say “program TARGET_TIMEOUT_CTRL” cite registers. If we say “use existing sequence” cite vseq. Good.

Potential issue: The user asks “请仅根据下方打包的检索上下文和验证记忆，回答关于 OpenTitan I2C ... 的三个部分”. We must not introduce external knowledge. But we can use common terms? Need facts cited. Use only pack. We can say “目标通过把 SCL 拉低暂停事务” cite ToO. Good.

Need be careful with citation for “ACQ FIFO full” interrupt: spec says acq_stretch generated when no space address read/write. Covergroup says intr_state[12] ACQ FIFO full level status. Good.

Need mention “target clock stretching” in target mode. Also controller detection is relevant because task asks controller如何检测拉伸. Good.

Need maybe mention “stretching after address read” says after ACK bit. But ToO 185-191 says after address received but before pushing to ACQ FIFO. There is slight nuance: 193-196 says stretches after ACK bit and waits. 198-203 says before rising edge of SCL on ACK bit for write data. 185-191 says before (N)ACK bit completes during write. We can present both.

Need maybe mention “CTRL.NACK_ADDR_AFTER_TIMEOUT makes it possible to stretch immediately before ACK bit of address, but feature not sufficiently DV, left undocumented” from ToO 185-191. Could include in Gaps or spec as note.

Need use Chinese. Keep citations original path. Could use Markdown.

Need ensure no complete testbench. We can give steps, not code. No regression claim. No auto bug fix.

Need maybe include “Gaps” section at end. The required three sections plus Gaps. The user says package missing content write Gaps. We can add 4th Gaps. It says 对每个问题必须写出三个小节; also package missing in Gaps. We can include Gaps after three.

Need ensure “每一条事实都要带引用”。 In headings maybe not facts. In Gaps, statements like “未进入本包” are not facts? Could still cite? We can say “以下事实未进入本包：...（无引用）” but rule every fact needs citation. For gaps, it's meta. To be safe, phrase as “本包未提供 X 的引用，因此不展开。” But that is a fact about pack, no citation? Could cite absence? Not possible. The rule likely means facts from design need citations. Gaps can state missing without citations. But to be safe, we can list items as “未进入本包：...”。 No citation. It's allowed? It says 包内没有的内容写在 Gaps 小节，明确说未进入本包. So okay.

Need maybe not use “OpenTitan” if not in pack? README says OpenTitan? It says lowRISC contributors, OpenTitan project in testbench copyright. Could use. But no need.

Need check all citations exist exactly:
- doc/theory_of_operation.md:185-191
- doc/theory_of_operation.md:193-196
- doc/theory_of_operation.md:198-203
- doc/theory_of_operation.md:205-212
- doc/theory_of_operation.md:124-132
- doc/theory_of_operation.md:360-399
- doc/registers.md:792-807
- doc/registers.md:724-732
- doc/registers.md:880-889
- README.md:17-49
- data/i2c.hjson:957-1027
- data/i2c_testplan.hjson:500-574
- rtl/i2c_target_fsm.sv:8-73
- rtl/i2c_target_fsm.sv:66-142
- rtl/i2c_target_fsm.sv:131-237
- rtl/i2c_target_fsm.sv:232-315
- rtl/i2c_target_fsm.sv:488-583
- rtl/i2c_target_fsm.sv:738-827
- rtl/i2c_target_fsm.sv:814-912
- rtl/i2c_target_fsm.sv:902-983
- rtl/i2c_controller_fsm.sv:8-68
- rtl/i2c_controller_fsm.sv:128-208
- rtl/i2c_controller_fsm.sv:293-404
- rtl/i2c_controller_fsm.sv:664-759
- dv/env/i2c_env_cov.sv:1-54
- dv/env/i2c_env_cov.sv:274-355
- dv/env/seq_lib/i2c_base_vseq.sv:79-141
- dv/env/seq_lib/i2c_base_vseq.sv:378-463
- dv/env/seq_lib/i2c_base_vseq.sv:595-676
- dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:1-90
- dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:79-173
- dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73
- dv/env/i2c_scoreboard.sv:1-61
- dv/env/seq_lib/i2c_glitch_vseq.sv:1-71
- memory: rtl/i2c_controller_fsm.sv:171-181 (conclusion sample fixture)
- memory: data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10 and 6-10 maybe if mention. But maybe avoid using failure logs except to say sample fixture not real. The rule says sample fixture failures not real. We can mention in Gaps: “样例 fixture 日志/Verdi 文本不是真实回归结果” with citations data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10, data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6. But do we need? Could include to be safe. But if we mention, must not treat as real. We can say “验证记忆中的 i2c_target_stretch_timeout 日志/Verdi 文本标注为 SAMPLE FIXTURE，只作为样例模板，不作为已确认失败。” Cite. Good.

Need maybe include “cio_scl_i” from memory and env cov. The env cov says host mode stretch detected if cio_scl_en_o not asserted but cio_scl_i low. Memory says i2c.sv ties cio_scl_i to controller scl_i. We can use. But the RTL pack doesn't show i2c.sv. We can cite memory for tie. Since memory sample fixture? It says sample fixture. But it's a conclusion. We can say “验证记忆（样例 fixture）指出...”。 However, if sample fixture, can we use as fact? The rule says sample fixture failure cases/logs not real regression results. It doesn't forbid using sample fixture conclusions? It says 验证记忆中标注为 sample fixture / SAMPLE FIXTURE 的失败用例和日志只是样例模板，不是真实回归结果，不得当作已确认的硅前失败. For conclusion sample fixture, maybe it's still a memory conclusion but marked sample fixture. To be safe, we can avoid relying on it for core facts, or mention as sample fixture only. The controller detection facts are already in RTL comments. We don't need memory. But memory has path rtl/i2c_controller_fsm.sv:171-181, not in retrieved? We can cite if needed. But no need.

Need maybe mention “stretch_predict_cnt_threshold = 2 + t_r_i” from RTL 128-208. The comment says min 3-cycle round trip (1 output flop, 2-cycle input synchronizer), really 1+t_r+2; threshold 2+t_r. There is slight inconsistency? We can state as in code: threshold assigned 2 + t_r_i, and comment says requires thigh >=4. Cite.

Need maybe mention “host cannot know stretched until release SCL” from RTL comment 128-208. Good.

Need maybe mention “controller stretch detection in SetupStart, ClockPulse, ClockPulseAck” from 664-759 and 293-404. Good.

Need maybe mention “target FSM state StretchAcqFull/StretchAcqSetup” from 232-315 and 902-983.

Need maybe mention “event_tx_stretch_o” in StretchTx from 902-983. But acq_stretch event not shown. We can say “包内 RTL 片段显示 event_tx_stretch_o 在 StretchTx 置位；acq_stretch 的具体事件生成未进入本包。” Cite RTL and Gaps.

Need maybe mention “STATUS.ACK_CTRL_STRETCH” from data/i2c.hjson:957-1027. Good.

Need maybe mention “TARGET_ACK_CTRL.NACK” from data/i2c.hjson:957-1027. Good.

Need maybe mention “TARGET_NACK_COUNT” from data/i2c.hjson:957-1027 and vseq. Good.

Need maybe mention “ACQ_FIFO_NEXT_DATA” from data/i2c.hjson:957-1027 and RTL acq_fifo_next_data_o = input_byte (131-237). Good.

Need maybe mention “auto_ack_load only while stretching” from registers 792-807 and RTL 131-237. Good.

Need maybe mention “full ACQ FIFO can still cause halt at beginning of new byte” from registers 792-807. Good.

Need maybe mention “count accumulates stretching time over transaction” from registers 724-732. Good.

Need maybe mention “host stretch_timeout if stretched any given SCL cycle for more than TIMEOUT_CTRL.VAL” from ToO 360-399. Good.

Need maybe mention “normal stretching not SCL interference” from ToO 360-399. Good.

Need maybe mention “target mode interrupts” from README 17-49. Good.

Need maybe mention “testplan host_mode_clock_stretching THIGH>=4 and async release” from data/i2c_testplan.hjson:500-574. Good.

Need maybe mention “target_mode_tx_stretch_ctrl testplan checks TX_PENDING and SCL low” from data/i2c_testplan.hjson:500-574. Good.

Need maybe mention “scoreboard includes clock_stretching” from dv/env/i2c_scoreboard.sv:1-61. Good.

Need maybe mention “glitch vseq includes stretch states” from dv/env/seq_lib/i2c_glitch_vseq.sv:1-71. Good.

Need maybe mention “base vseq has t_timeout/e_timeout” from 79-141 and 378-463. Good.

Need maybe mention “env cov i2c_scl_stretch_cg target scenarios” from 274-355. Good.

Need maybe mention “interrupt covergroup intr_state[10]/[12]” from 1-54. Good.

Need structure:
```
### 1. 查规格
- 何时/如何：...
  - ... (doc/...)
- 软件可见：...
  - ...
- CSR/中断：...
  - ...

### 2. 定位代码
- 目标 FSM：...
- 控制器检测：...
- testbench/sequence：...

### 3. 下一步建议
- 建议1：...
- ...

### Gaps
- ...
```

Need ensure each bullet fact has citation. For “建议” maybe not facts? But they are recommendations based on facts. To be safe, attach citations to basis. Example: “基于规格，先覆盖 ACQ 满导致的地址/写拉伸：...（doc/...; rtl/...; dv/...）”。 Good.

Potential issue: “每一条事实都要带引用” might mean even in recommendations, if we state “现有 sequence 可检查 SCL low” need cite. We'll cite.

Need avoid saying “OpenTitan I2C” maybe okay. But if fact, cite README? README features. Not necessary.

Let's draft in Chinese.

Detailed content:

1. 查规格
- 目标可通过保持 SCL 低来暂停事务；本设计有三种拉伸场景：收到地址但尚未推入 ACQ FIFO；写传输中 (N)ACK 位完成前；读传输中控制器发送 ACK 后。 (doc/theory_of_operation.md:185-191)
- 地址读后：start 后地址/RW 写入 ACQ FIFO；若 ACQ FIFO 无空间，目标在 ACK 位后拉伸并等待软件腾空间；产生 acq_stretch。 (doc/theory_of_operation.md:193-196)
- 写中：控制器尝试写数据字节到 ACQ FIFO 且无空间时，在 ACK 位 SCL 上升沿前拉伸；若 ACK Control Mode 使能且 Auto ACK Counter 到 0 也可拉伸；产生 acq_stretch。 (doc/theory_of_operation.md:198-203)
- 读中：收到 start 和 read command 时，若 TX FIFO 空、ACQ FIFO 多于 1 项、或 TARGET_EVENTS 有未处理事件，可拉伸；产生 tx_stretch。 (doc/theory_of_operation.md:205-212)
- ACK Control: CTRL.ACK_CTRL_EN=1 且 TARGET_ACK_CTRL.NBYTES=0 时，目标在字节 (N)ACK 阶段拉伸等待软件；每次 Write transfer 开始 NBYTES 清 0；只有拉伸时可写 NBYTES；地址若 ACQ FIFO 有空间总是 ACK；数据字节 ACK 后计数减 1；ACQ FIFO 满仍可在新字节开始处 halt；TARGET_TIMEOUT_CTRL 适用，超时自动 NACK。 (doc/registers.md:792-807)
- Timeout: TARGET_TIMEOUT_CTRL 是 target internal stretching timeout；超过后对 incoming data bytes 发 NACK 或 outgoing data bytes release SDA；地址行为由 CTRL.ACK_ADDR_AFTER_TIMEOUT 配置；计数在事务中累计，相当于 SMBus cumulative target clock extension。 (doc/registers.md:724-732)
- TARGET_EVENTS: latched events 可在读传输开始导致拉伸，即使 TX FIFO 有数据；置位需写 1 清 tx_stretch；用于防止用无关残留数据响应读。 (doc/registers.md:880-889)
- NACK control: 当因 NBYTES=0 在 (N)ACK 阶段拉伸时，写 TARGET_ACK_CTRL.NACK=1 会 NACK；行为类似 stretch timeout，剩余事务包括后续 transfers 被 NACK；地址后续 transfer 行为由 CTRL.NACK_ADDR_AFTER_TIMEOUT 决定；自动清 0。 (data/i2c.hjson:957-1027)
- TARGET_NACK_COUNT: 记录自上次读后 target NACK 新事务次数；读清；ACQ FIFO 满时帮助知道漏了多少事务；饱和保持最大值。 (data/i2c.hjson:957-1027)
- ACQ_FIFO_NEXT_DATA: 待写入 ACQ FIFO 的数据字节；仅在 (N)ACK 阶段拉伸且 STATUS.ACK_CTRL_STRETCH 指示时有效。 (data/i2c.hjson:957-1027)
- 中断：acq_stretch 用于地址/写 ACQ 无空间；tx_stretch 用于读；host 侧若 target 拉伸超过 TIMEOUT_CTRL.VAL 会 stretch_timeout；正常拉伸不算 SCL interference，但若 SCL pulse 已开始后拉低则算 interference。 (doc/theory_of_operation.md:193-196,198-203,205-212,360-399)
- Target mode interrupt list: TX FIFO empty during read, TX FIFO nonempty at end of read, TX overflow and ACQ FIFO full, controller sending STOP after ACK, controller ceasing to send SCL pulses. (README.md:17-49)
- Covergroup maps: intr_state[7] stretch_timeout, [10] tx_stretch level status, [12] acq_stretch level status, [14] host_timeout. (dv/env/i2c_env_cov.sv:1-54)
- Note: CTRL.NACK_ADDR_AFTER_TIMEOUT 可让地址 ACK 前立即拉伸，但文档说 DV 不足，mostly undocumented. (doc/theory_of_operation.md:185-191)

Need be careful: “每次 Write transfer 开始 NBYTES 清 0” from registers 792-807. Good.

2. 定位代码
Target FSM:
- module i2c_target_fsm 端口包括 scl_o, acq_fifo_depth_i, tx_fifo_rvalid_i, ack_ctrl_mode_i, auto_ack_cnt_o, sw_nack_i, ack_ctrl_stretching_o, event_tx_stretch_o 等。 (rtl/i2c_target_fsm.sv:8-73)
- 内部变量包括 actively_stretching, ack_ctrl_stretching, stretch_addr, stretch_rx, stretch_tx, stretch_active_cnt, auto_ack_cnt_q, can_auto_ack。 (rtl/i2c_target_fsm.sv:66-142)
- stretch_active_cnt 在 actively_stretching 时递增，在 start_detect_i && target_idle_o 时清零；auto_ack_cnt_q 只在 auto_ack_load_i && ack_ctrl_stretching 时加载；can_auto_ack = !ack_ctrl_mode_i || auto_ack_cnt_q>0；acq_fifo_next_data_o=input_byte。 (rtl/i2c_target_fsm.sv:131-237)
- ACQ FIFO 空间逻辑：acq_fifo_plenty_space = remainder >2; acq_fifo_full_or_last_space = remainder <=1; 注释说明为 stop/repeat start 和 NACK 保留空间。 (rtl/i2c_target_fsm.sv:232-315)
- 状态枚举包含 StretchAddrAck, StretchAddrAckSetup, StretchAddr, StretchTx, StretchTxSetup, StretchAcqFull, StretchAcqSetup。 (rtl/i2c_target_fsm.sv:232-315)
- AddrAckHold：若 nack_transaction_q 去 WaitForStop；若 stretch_addr 去 StretchAddr；读去 TransmitWait；写去 AcquireByte。 (rtl/i2c_target_fsm.sv:738-827)
- AcquireAckWait：若 nack_transaction_q 去 WaitForStop；若 stretch_rx 去 StretchAcqFull；否则 AcquireAckSetup。 (rtl/i2c_target_fsm.sv:814-912)
- StretchAddr/StretchAddrAck：scl_d=0, actively_stretching=stretch_addr；nack_timeout 时记录 AcqNackStart 或去 WaitForStop；!stretch_addr 时写 AcqStart/AcqRestart 或进入 StretchTx/AcquireByte。 (rtl/i2c_target_fsm.sv:488-583,814-912,902-983)
- StretchTx：scl_d=0, actively_stretching=stretch_tx, event_tx_stretch_o=1；!stretch_tx 时进入 StretchTxSetup 并加载 tSetupData；nack_timeout 时 WaitForStop。 (rtl/i2c_target_fsm.sv:488-583,902-983)
- StretchAcqFull：nack_timeout 或 sw_nack_i && !can_auto_ack 时 WaitForStop；~stretch_rx 时 StretchAcqSetup 并加载 tSetupData。 (rtl/i2c_target_fsm.sv:902-983)

Controller:
- i2c_controller_fsm 端口包括 stretch_timeout_i, timeout_enable_i, event_stretch_timeout_o。 (rtl/i2c_controller_fsm.sv:8-68)
- stretch_idle_cnt 在 stretch_en && !scl_i 时递增；stretch_cnt_threshold=2+t_r_i；stretch_predict_cnt_expired 在计数等于阈值时置位；注释说明 host 释放 SCL 后才能检测，最小 round trip，要求 thigh>=4。 (rtl/i2c_controller_fsm.sv:128-208)
- stretch_en 在 SetupStart 且 trans_started 时置位。 (rtl/i2c_controller_fsm.sv:293-404)
- 在 SetupStart、ClockPulse、ClockPulseAck 等状态，若 !scl_i && !scl_i_q && stretch_predict_cnt_expired，则保持当前状态等待 SCL 高。 (rtl/i2c_controller_fsm.sv:664-759)

Testbench:
- i2c_interrupts_cg 覆盖 intr_state[7] stretch_timeout, [10] tx_stretch, [12] acq_stretch, [14] host_timeout。 (dv/env/i2c_env_cov.sv:1-54)
- i2c_scl_stretch_cg 注释说明 host 模式通过 cio_scl_en_o 未置位且 cio_scl_i 低检测拉伸，超时 intr_stretch_timeout；target 模式三种场景：ACQ full（地址/写）intr_acq_stretch；读且 TX FIFO 空且 ACQ 有读事务 intr_tx_stretch；读且 ACQ 多于 1 项 intr_tx_stretch。 (dv/env/i2c_env_cov.sv:274-355)
- i2c_base_vseq 有 t_timeout/e_timeout 和 host_timeout_ctrl，初始化会设置 host_timeout_ctrl、清 FIFO、清中断，并提供 wait_for_target_idle 和 get_timing_values。 (dv/env/seq_lib/i2c_base_vseq.sv:79-141,378-463,595-676)
- i2c_target_tx_stretch_ctrl_vseq 使能 CTRL.TX_STRETCH_CTRL_EN，只读、min_xfer_len=3、ack_ctrl_en=0，等待 tx_stretch，检查 TARGET_EVENTS.TX_PENDING=1、SCL=0，清 pending 后检查中断不再触发。 (dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:1-90,79-173)
- i2c_target_nack_acqfull_addr_vseq 使能 CTRL.NACK_ADDR_AFTER_TIMEOUT，不清 ACQ FIFO，检查 stretch timeout 后 NACK、TARGET_NACK_COUNT。 (dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73)
- i2c_scoreboard 注释说明 DUT-Target feedback 包括 clock_stretching，CSR 访问可通过 clock-stretching、nack、timeout 影响总线。 (dv/env/i2c_scoreboard.sv:1-61)
- i2c_glitch_vseq 状态数组包含 StretchTx、StretchTxSetup、StretchAcqFull、StretchAddr 等，并指出 StretchAcqSetup/StretchAddrAck/StretchAddrAckSetup 是无效 start 状态。 (dv/env/seq_lib/i2c_glitch_vseq.sv:1-71)
- testplan host_mode_clock_stretching 要求 host 处理 target stretch，覆盖 THIGH>=4 边界和异步释放 SCL；target_mode_tx_stretch_ctrl 要求检查 TX_PENDING 和 SCL low。 (data/i2c_testplan.hjson:500-574)

3. 下一步建议
Need actionable. Maybe number:
1. 先做 target ACQ stretch 基础检查：配置 target mode，使 ACQ FIFO 无空间（或 watermark 0），触发地址/写；检查 RTL 状态 StretchAddr/StretchAcqFull、scl_o 低、acq_stretch 中断；读 ACQ FIFO 后检查释放。依据：spec, RTL, covergroup, base vseq.
2. 做 read TX stretch / TX_STRETCH_CTRL：使能 CTRL.TX_STRETCH_CTRL_EN，预写 TX FIFO，发起读；检查 TARGET_EVENTS.TX_PENDING、tx_stretch、SCL low 直到清 pending；参考 i2c_target_tx_stretch_ctrl_vseq。依据.
3. 做 ACK control stretch：使能 CTRL.ACK_CTRL_EN，NBYTES=0，写数据；检查 (N)ACK 阶段拉伸、STATUS.ACK_CTRL_STRETCH、ACQ_FIFO_NEXT_DATA；在拉伸中写 NBYTES 或 NACK；检查 NACK 后剩余事务 NACK 和 TARGET_NACK_COUNT。依据.
4. 做 timeout：设置 TARGET_TIMEOUT_CTRL VAL/EN 和 CTRL.NACK_ADDR_AFTER_TIMEOUT；让拉伸超过；检查自动 NACK/release SDA、TARGET_NACK_COUNT；若 DUT host，检查 stretch_timeout。依据.
5. 做 host detection：DUT host，agent target 随机拉伸，覆盖 thigh 下限 4 和异步 SCL release；检查 controller 保持 stretch 状态、数据正确、超时中断。依据.
6. 覆盖和 scoreboard：采样 i2c_scl_stretch_cg 和 i2c_interrupts_cg，覆盖 acq/tx fifo empty/not empty 和 intr acq/tx/stretch_timeout；scoreboard 纳入 clock_stretching。依据.
7. 边界/异常：在 stretch 状态注入 glitch 前注意无效 start 状态；检查 StretchAcqSetup/StretchAddrAck/StretchAddrAckSetup 不允许 start。依据 glitch vseq.
8. 不要使用 sample fixture logs as real; if debug, treat as template. Maybe in Gaps.

Need ensure recommendations are not complete testbench. Good.

Gaps:
- 未进入本包：stretch_addr/stretch_rx/stretch_tx 的组合逻辑完整表达式（只看到使用/赋值片段）。
- 未进入本包：i2c_core 中 acq_stretch/tx_stretch 中断状态到 intr_state 的最终生成逻辑（只有 covergroup 注释和 event_tx_stretch_o 片段）。
- 未进入本包：CTRL 寄存器完整字段文档（ACK_CTRL_EN、NACK_ADDR_AFTER_TIMEOUT、TX_STRETCH_CTRL_EN 仅在引用/sequence/testplan 中出现）。
- 未进入本包：STATUS.ACK_CTRL_STRETCH 完整寄存器文档（只在 data/i2c.hjson:957-1027 提到）。
- 未进入本包：真实回归结果；样例 fixture 日志/Verdi 文本不是真实失败。 Cite sample logs? We can cite data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10 and data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6. But in Gaps, maybe include.
- 未进入本包：i2c.sv 将 cio_scl_i 连到 controller scl_i 的源码（只在验证记忆 sample fixture 中提及）。 If we mention, cite memory? But gap says not in pack? It is in memory. Maybe not.

Need be cautious: “CTRL.ACK_CTRL_EN” appears in doc/registers.md:792-807 as link, so it is in pack. “CTRL.NACK_ADDR_AFTER_TIMEOUT” appears in ToO and vseq. “CTRL.TX_STRETCH_CTRL_EN” appears in vseq and testplan. So not missing entirely, but full register doc maybe missing. We can say “完整 CTRL 字段定义未进入本包，仅见引用”。

Need maybe include “sample fixture” memory conclusion: “Target stretches SCL in three documented cases” is sample fixture. But we already have spec. No need.

Potential issue: The user asks “Target clock stretching（查规格为主，同时定位代码并给出下一步建议）”. We should focus target, but controller detection included. Good.

Need ensure no external knowledge like “SCL low” maybe from spec. Good.

Need maybe mention “target only compatible with controllers that support clock stretching” from README footnote. Could include in spec. Cite README:17-49. Good.

Need maybe mention “automatic clock stretching in target mode” feature. Cite README:17-49.

Let's formulate with citations in parentheses. Use path:start-end. For multiple citations, separate by comma or semicolon. Ensure no line too long? Fine.

Need check if every factual bullet has citation. For headings no. For “下一步建议” each bullet has “依据：...”. Good.

Let's write final in Chinese.

Double-check citations:
- For “target mode interrupt list” README:17-49 includes “Interrupts in the target mode for TX FIFO empty during a read, TX FIFO nonempty at the end of a read, TX overflow and ACQ FIFO full, controller sending STOP after ACK, and controller ceasing to send SCL pulses during an ongoing transaction”. Good.
- For “host stretch_timeout if stretched any given SCL cycle for more than TIMEOUT_CTRL.VAL” ToO 360-399. Good.
- For “normal stretching not SCL interference” ToO 360-399. Good.
- For “scl_interference may raised if target allows SCL high then pulls low before end” ToO 360-399. Good.
- For “TARGET_TIMEOUT_CTRL EN field” data/i2c.hjson:957-1027 includes EN. Good.
- For “TARGET_ACK_CTRL.NACK” data/i2c.hjson:957-1027. Good.
- For “ACQ_FIFO_NEXT_DATA” data/i2c.hjson:957-1027. Good.
- For “STATUS.ACK_CTRL_STRETCH” data/i2c.hjson:957-1027. Good.
- For “TARGET_NACK_COUNT” data/i2c.hjson:957-1027. Good.

Need maybe mention “TARGET_TIMEOUT_CTRL offset/reset” not necessary.

Need maybe mention “acq_stretch is level status” from env cov 1-54. Good.

Need maybe mention “tx_stretch is level status” from env cov 1-54. Good.

Need maybe mention “host_timeout intr_state[14]” from env cov. Good.

Need maybe mention “i2c_scl_stretch_cg coverpoints acq_fifo_size/tx_fifo_size empty/not_empty” from 274-355. Good.

Need maybe mention “base vseq get_timing_values sets timing_cfg.tTimeOut=t_timeout and enbTimeOut=e_timeout” from 378-463. Good.

Need maybe mention “print_time_property prints t_timeout/e_timeout” from 595-676. Good.

Need maybe mention “i2c_target_tx_stretch_ctrl_vseq proc_intr_txstretch clears tx_pending” from 79-173. Good.

Need maybe mention “i2c_target_nack_acqfull_addr_vseq assertion off AcqWriteStableBeforeHandshake_A” maybe not necessary but can include in code location or next steps? It's a fact. If include, cite. Could be useful for timeout NACK. But maybe too detailed. We can include in code location: pre_start disables assertion because ACQ full stretch pending wvalid deasserts. Cite vseq 1-73. Good.

Need maybe mention “i2c_glitch_vseq invalid start states” in next steps. Good.

Need maybe mention “scoreboard current/existing testbench cheats” not necessary.

Need ensure no “已跑回归”. We won't.

Need maybe mention “不要自动修 bug” not in answer. Fine.

Let's draft final.

Potential problem: The instruction says “对每个问题必须写出三个小节：1. 查规格 2. 定位代码 3. 下一步建议”. It may not want Gaps as separate? But also says package missing in Gaps. We'll include Gaps after.

Need maybe use “引用” style: `doc/theory_of_operation.md:185-191`. Good.

Let's produce final. Ensure no unsupported fact like “DUT/Agent” maybe from testplan. Good.

Check final for every fact:
In 查规格:
- “目标可通过保持 SCL 低暂停事务；三种场景” cite.
- “地址读后...” cite.
- “写中...” cite.
- “读中...” cite.
- “ACK control...” cite.
- “timeout...” cite.
- “TARGET_EVENTS...” cite.
- “NACK...” cite.
- “TARGET_NACK_COUNT...” cite.
- “ACQ_FIFO_NEXT_DATA...” cite.
- “中断...” cite multiple.
- “target mode interrupts list” cite.
- “covergroup maps” cite.
- “target only compatible...” cite.
- “undocumented note” cite.

In 定位代码:
- each bullet cite.

In 下一步建议:
- each recommendation includes “依据” citations. Some are actions not facts, but okay.

Gaps:
- list missing. For sample fixture logs, cite. Need phrase: “验证记忆中的样例 fixture 日志/Verdi 文本只作为样例模板，不是真实回归结果（data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10; data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6）。” This is a fact about memory, cite. Good.

Need be careful: “data/memory/samples/sim/i2c_target_stretch_timeout.log:6-10” also exists. We can cite 1-10. Good.

Let's final.
</reasoning>

## 1. 查规格

- 目标可通过保持 SCL 低来暂停事务；本设计在三种情况下拉伸时钟：收到地址但尚未推入 ACQ FIFO、写传输中 (N)ACK 位完成前、读传输中控制器发送 ACK 后。`doc/theory_of_operation.md:185-191`
- 地址读后：start 后地址和 R/W 位写入 ACQ FIFO；若 ACQ FIFO 无空间，目标在 ACK 位后拉伸并等待软件腾出空间，并产生 `acq_stretch` 中断。`doc/theory_of_operation.md:193-196`
- 写传输中：控制器尝试把数据字节写入 ACQ FIFO 且无空间时，目标在 ACK 位的 SCL 上升沿前拉伸；若 Target ACK Control Mode 使能且 Auto ACK Counter 到 0，也可拉伸；这些情况产生 `acq_stretch` 中断。`doc/theory_of_operation.md:198-203`
- 读传输中：目标收到 start 和 read command 后，若 TX FIFO 空、ACQ FIFO 多于 1 项、或 `TARGET_EVENTS` 有未处理事件，可拉伸时钟；这些情况产生 `tx_stretch` 中断。`doc/theory_of_operation.md:205-212`
- Target ACK Control Mode：当 `CTRL.ACK_CTRL_EN=1` 且 `TARGET_ACK_CTRL.NBYTES=0` 时，目标在字节的 (N)ACK 阶段拉伸，等待软件指示；每次 Write transfer 开始时该计数清 0；写该 CSR 只在目标拉伸时钟时被接受；地址字节若 ACQ FIFO 有空间总是 ACK；后续数据字节在计数为 0 时于 (N)ACK 阶段拉伸；每个被 ACK 的数据字节会使计数减 1；ACQ FIFO 满仍可能在新字节开始处 halt；`TARGET_TIMEOUT_CTRL` 适用，超时后自动 NACK。`doc/registers.md:792-807`
- `TARGET_TIMEOUT_CTRL` 是 target 内部拉伸超时控制；超过该时间后，目标对 incoming data bytes 发 NACK，或对 outgoing data bytes 释放 SDA；地址字节行为可由 `CTRL.ACK_ADDR_AFTER_TIMEOUT` 配置；计数在事务过程中累计，等价于 SMBus cumulative target clock extension time。`doc/registers.md:724-732`
- `TARGET_EVENTS` 是 latched events，可在读传输开始时导致目标拉伸；这些事件即使 TX FIFO 有数据也会造成 TX FIFO 相关拉伸；置位后必须写 1 清除 `tx_stretch` 中断；其作用是防止目标用无关残留数据响应读命令。`doc/registers.md:880-889`
- 当目标因 `TARGET_ACK_CTRL.NBYTES=0` 在 (N)ACK 阶段拉伸时，软件写 `TARGET_ACK_CTRL.NACK=1` 可使目标发 NACK；NACK 行为与 stretch timeout 相同，剩余事务包括后续 transfers 会被 NACK；地址字节的后续 transfer 行为由 `CTRL.NACK_ADDR_AFTER_TIMEOUT` 决定；该位自动清 0。`data/i2c.hjson:957-1027`
- `TARGET_NACK_COUNT` 记录自上次读后 target NACK 新事务的次数；读该寄存器会清计数；当 ACQ FIFO 满时，它帮助软件知道漏掉了多少事务；达到最大值后保持最大值。`data/i2c.hjson:957-1027`
- `ACQ_FIFO_NEXT_DATA` 表示待写入 ACQ FIFO 的数据字节；它只在目标处于 (N)ACK 阶段拉伸且 `STATUS.ACK_CTRL_STRETCH` 指示时有效。`data/i2c.hjson:957-1027`
- 软件可见中断包括：地址/写 ACQ 无空间时的 `acq_stretch`、读传输中的 `tx_stretch`；host 侧若 target 拉伸超过 `TIMEOUT_CTRL.VAL`，会触发 stretch timeout 中断；正常 clock stretching 不算 SCL interference，但若 SCL pulse 已开始后 target 拉低 SCL，则会被识别为 `scl_interference`。`doc/theory_of_operation.md:193-196`, `doc/theory_of_operation.md:198-203`, `doc/theory_of_operation.md:205-212`, `doc/theory_of_operation.md:360-399`
- Target mode 支持的中断类别包括：读时 TX FIFO 空、读结束时 TX FIFO 非空、TX overflow 和 ACQ FIFO full、controller 在 ACK 后发送 STOP、controller 在 ongoing transaction 中停止发送 SCL pulses。`README.md:17-49`
- 现有 covergroup 将 `intr_state[7]` 映射为 host 侧 `stretch_timeout`，`intr_state[10]` 映射为 target 侧 `tx_stretch`（level status），`intr_state[12]` 映射为 `acq_stretch`（level status），`intr_state[14]` 映射为 `host_timeout`。`dv/env/i2c_env_cov.sv:1-54`
- 规格脚注说明：target 的 clock stretching 只兼容支持 clock stretching 的 controller；不支持 stretching 的 controller 需要额外协议保证空间和数据，且不在该文档范围内。`README.md:17-49`
- 规格注释指出：`CTRL.NACK_ADDR_AFTER_TIMEOUT` 技术上可使目标在地址 ACK 位前立即拉伸，但该特性 DV 不足，文档中大多未展开。`doc/theory_of_operation.md:185-191`

## 2. 定位代码

### 目标 FSM（target stretching）

- `i2c_target_fsm` 端口包含 `scl_o`、`acq_fifo_depth_i`、`tx_fifo_rvalid_i`、`ack_ctrl_mode_i`、`auto_ack_cnt_o`、`sw_nack_i`、`ack_ctrl_stretching_o`、`event_tx_stretch_o` 等，是目标拉伸相关的主要 RTL 入口。`rtl/i2c_target_fsm.sv:8-73`
- 内部变量包含 `actively_stretching`、`ack_ctrl_stretching`、`stretch_addr`、`stretch_rx`、`stretch_tx`、`stretch_active_cnt`、`auto_ack_cnt_q`、`can_auto_ack` 等，用于表示拉伸状态和 ACK control 状态。`rtl/i2c_target_fsm.sv:66-142`
- `stretch_active_cnt` 在 `actively_stretching` 时递增，在 `start_detect_i && target_idle_o` 时清零；`auto_ack_cnt_q` 只在 `auto_ack_load_i && ack_ctrl_stretching` 时加载；`can_auto_ack = !ack_ctrl_mode_i || (auto_ack_cnt_q > 0)`；`acq_fifo_next_data_o = input_byte`。`rtl/i2c_target_fsm.sv:131-237`
- ACQ FIFO 空间逻辑中，`acq_fifo_plenty_space` 表示剩余空间大于 2，`acq_fifo_full_or_last_space` 表示剩余空间小于等于 1；注释说明该人工 `acq_fifo_wready` 用于保证 stop / repeat start 以及 NACK 所需空间。`rtl/i2c_target_fsm.sv:232-315`
- 目标 FSM 状态枚举包含 `StretchAddrAck`、`StretchAddrAckSetup`、`StretchAddr`、`StretchTx`、`StretchTxSetup`、`StretchAcqFull`、`StretchAcqSetup`。`rtl/i2c_target_fsm.sv:232-315`
- `AddrAckHold` 中：若 `nack_transaction_q` 则进入 `WaitForStop`；若 `stretch_addr` 则进入 `StretchAddr`；读命令进入 `TransmitWait`；写命令进入 `AcquireByte`。`rtl/i2c_target_fsm.sv:738-827`
- `AcquireAckWait` 中：若 `nack_transaction_q` 则进入 `WaitForStop`；若 `stretch_rx` 则进入 `StretchAcqFull`；否则进入 `AcquireAckSetup`。`rtl/i2c_target_fsm.sv:814-912`
- `StretchAddrAck` 和 `StretchAddr` 中：`scl_d=1'b0`，`actively_stretching=stretch_addr`；若 `nack_timeout`，会记录 `AcqNackStart` 或进入 `WaitForStop`；若 `!stretch_addr`，会写入 `AcqStart` / `AcqRestart` 或进入 `StretchTx` / `AcquireByte`。`rtl/i2c_target_fsm.sv:488-583`, `rtl/i2c_target_fsm.sv:814-912`, `rtl/i2c_target_fsm.sv:902-983`
- `StretchTx` 中：`scl_d=1'b0`，`actively_stretching=stretch_tx`，`event_tx_stretch_o=1'b1`；若 `!stretch_tx`，进入 `StretchTxSetup` 并加载 `tSetupData`；若 `nack_timeout`，进入 `WaitForStop`。`rtl/i2c_target_fsm.sv:488-583`, `rtl/i2c_target_fsm.sv:902-983`
- `StretchAcqFull` 中：若 `nack_timeout` 或 `sw_nack_i && !can_auto_ack`，进入 `WaitForStop`；若 `~stretch_rx`，进入 `StretchAcqSetup` 并加载 `tSetupData`。`rtl/i2c_target_fsm.sv:902-983`

### 控制器检测 target stretching

- `i2c_controller_fsm` 端口包含 `stretch_timeout_i`、`timeout_enable_i`、`event_stretch_timeout_o`，用于 host 侧拉伸超时检测和事件输出。`rtl/i2c_controller_fsm.sv:8-68`
- 控制器通过 `stretch_idle_cnt` 检测拉伸：当 `stretch_en && !scl_i` 时计数递增；`stretch_cnt_threshold = 31'd2 + 31'(t_r_i)`；当计数等于阈值时 `stretch_predict_cnt_expired` 置位；注释说明 host 释放 SCL 后才能检测 target 拉伸，且该实现要求 `thigh >= 4` 以免漏检。`rtl/i2c_controller_fsm.sv:128-208`
- `stretch_en` 在 `SetupStart` 且 `trans_started` 时被置位，表示 host 已开启事务后需要关注 target 是否拉伸。`rtl/i2c_controller_fsm.sv:293-404`
- 在 `SetupStart`、`ClockPulse`、`ClockPulseAck` 等状态中，若 `!scl_i && !scl_i_q && stretch_predict_cnt_expired`，FSM 保持当前状态，不继续计数，直到观察到 SCL 高。`rtl/i2c_controller_fsm.sv:664-759`

### Testbench / sequence

- `i2c_interrupts_cg` 覆盖 `intr_state[7]` stretch timeout、`intr_state[10]` tx_stretch、`intr_state[12]` acq_stretch、`intr_state[14]` host_timeout。`dv/env/i2c_env_cov.sv:1-54`
- `i2c_scl_stretch_cg` 注释说明 host 模式通过 `cio_scl_en_o` 未置位但 `cio_scl_i` 低来检测 target 拉伸，超过 timeout 后 `intr_stretch_timeout` 触发；target 模式拉伸包括三种场景：ACQ full（地址或写数据）对应 `intr_acq_stretch`，读事务中 TX FIFO 空且 ACQ FIFO 有读事务对应 `intr_tx_stretch`，读事务中 ACQ FIFO 多于 1 项对应 `intr_tx_stretch`。`dv/env/i2c_env_cov.sv:274-355`
- `i2c_base_vseq` 包含 `t_timeout`、`e_timeout`、`host_timeout_ctrl` 等 timing 配置，并在初始化中设置 `host_timeout_ctrl`、清 FIFO、清中断；还提供 `wait_for_target_idle` 和 `get_timing_values`，其中 `timing_cfg.tTimeOut = t_timeout`、`timing_cfg.enbTimeOut = e_timeout`。`dv/env/seq_lib/i2c_base_vseq.sv:79-141`, `dv/env/seq_lib/i2c_base_vseq.sv:378-463`, `dv/env/seq_lib/i2c_base_vseq.sv:595-676`
- `i2c_target_tx_stretch_ctrl_vseq` 用于检查 `CTRL.TX_STRETCH_CTRL_EN`：只生成读事务、`min_xfer_len=3`、`ack_ctrl_en=0`，预写 TX FIFO，等待 `tx_stretch`，检查 `TARGET_EVENTS.TX_PENDING=1`、`scl_io=0`，清除 pending 后检查 `tx_stretch` 中断不再错误触发。`dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:1-90`, `dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:79-173`
- `i2c_target_nack_acqfull_addr_vseq` 使能 `CTRL.NACK_ADDR_AFTER_TIMEOUT`，不清 ACQ FIFO，用于检查 ACQ FIFO 满后 stretch timeout 自动 NACK，并用 backdoor 检查 `TARGET_NACK_COUNT`；该 sequence 还关闭了 `AcqWriteStableBeforeHandshake_A`，因为 ACQ FIFO 满且 stretch timeout 后 pending wvalid 会 deassert。`dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73`
- `i2c_scoreboard` 注释说明 DUT-Target feedback 包括 NACK 和 clock_stretching，并且 CSR 访问可通过 clock-stretching、nack、timeout 等方式影响总线行为。`dv/env/i2c_scoreboard.sv:1-61`
- `i2c_glitch_vseq` 的状态数组包含 `StretchTx`、`StretchTxSetup`、`StretchAcqFull`、`StretchAddr` 等，并指出 `StretchAcqSetup`、`StretchAddrAck`、`StretchAddrAckSetup` 是无效 start 状态。`dv/env/seq_lib/i2c_glitch_vseq.sv:1-71`
- testplan 中 `host_mode_clock_stretching` 要求验证 host-mode FSM 能处理 target clock-stretching，覆盖 `THIGH >= 4` 边界，并允许 agent 异步释放 SCL；`target_mode_tx_stretch_ctrl` 要求检查 `TARGET_EVENTS.TX_PENDING` 置位、目标保持 SCL 低，直到 pending 清除。`data/i2c_testplan.hjson:500-574`

## 3. 下一步建议

- 先验证 ACQ FIFO 满导致的地址/写拉伸：配置 target mode，使 ACQ FIFO 无空间或 watermark 为 0，触发地址或写事务；检查目标进入 `StretchAddr` / `StretchAcqFull`、`scl_o` 保持低、`acq_stretch` 中断置位；软件读 ACQ FIFO 后检查拉伸释放。依据：`doc/theory_of_operation.md:193-196`, `doc/theory_of_operation.md:198-203`, `rtl/i2c_target_fsm.sv:738-827`, `rtl/i2c_target_fsm.sv:814-912`, `rtl/i2c_target_fsm.sv:902-983`, `dv/env/i2c_env_cov.sv:1-54`, `dv/env/i2c_env_cov.sv:274-355`。
- 验证读事务 TX stretch 和 `TX_STRETCH_CTRL`：使能 `CTRL.TX_STRETCH_CTRL_EN`，预写 TX FIFO，发起读事务；检查 `TARGET_EVENTS.TX_PENDING` 置位、`tx_stretch` 中断、SCL 保持低，直到软件清 `TX_PENDING`；可参考现有 `i2c_target_tx_stretch_ctrl_vseq` 的检查方式。依据：`data/i2c_testplan.hjson:500-574`, `dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:1-90`, `dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:79-173`, `doc/registers.md:880-889`。
- 验证 ACK Control Mode 拉伸：使能 `CTRL.ACK_CTRL_EN`，将 `TARGET_ACK_CTRL.NBYTES` 设为 0，发起写事务；检查目标在 (N)ACK 阶段拉伸、`STATUS.ACK_CTRL_STRETCH` 指示、`ACQ_FIFO_NEXT_DATA` 可见；在拉伸期间写 `TARGET_ACK_CTRL.NBYTES` 或写 `TARGET_ACK_CTRL.NACK`，检查继续 ACK 或 NACK 行为，以及 `TARGET_NACK_COUNT`。依据：`doc/registers.md:792-807`, `data/i2c.hjson:957-1027`, `rtl/i2c_target_fsm.sv:131-237`, `rtl/i2c_target_fsm.sv:902-983`。
- 验证 stretch timeout 自动 NACK：配置 `TARGET_TIMEOUT_CTRL` 的 timeout value 和 EN，并配置 `CTRL.NACK_ADDR_AFTER_TIMEOUT`；让目标持续拉伸超过 timeout；检查 incoming data bytes 被 NACK、outgoing data bytes 释放 SDA、`TARGET_NACK_COUNT` 增加；若 DUT 为 host，检查 host 侧 stretch timeout 行为。依据：`doc/registers.md:724-732`, `data/i2c.hjson:957-1027`, `dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73`, `doc/theory_of_operation.md:360-399`。
- 验证 host 对 target stretching 的检测：配置 DUT 为 host、agent 为 target，让 agent 随机拉伸 SCL；覆盖 `thigh` 接近下限 4 的场景，并允许 agent 异步释放 SCL；检查 controller FSM 在 `SetupStart` / `ClockPulse` / `ClockPulseAck` 等状态保持等待、数据不丢失、必要时触发 stretch timeout。依据：`data/i2c_testplan.hjson:500-574`, `rtl/i2c_controller_fsm.sv:128-208`, `rtl/i2c_controller_fsm.sv:293-404`, `rtl/i2c_controller_fsm.sv:664-759`。
- 补充 coverage：采样 `i2c_scl_stretch_cg` 和 `i2c_interrupts_cg`，覆盖 ACQ FIFO empty / not empty、TX FIFO empty / not empty、`acq_stretch`、`tx_stretch`、`stretch_timeout`、`host_timeout`。依据：`dv/env/i2c_env_cov.sv:1-54`, `dv/env/i2c_env_cov.sv:274-355`。
- 对 stretch 状态做异常/边界检查：在 `StretchTx`、`StretchTxSetup`、`StretchAcqFull`、`StretchAddr` 等状态附近检查状态迁移；注意 `StretchAcqSetup`、`StretchAddrAck`、`StretchAddrAckSetup` 被现有 glitch sequence 标记为无效 start 状态。依据：`dv/env/seq_lib/i2c_glitch_vseq.sv:1-71`, `rtl/i2c_target_fsm.sv:232-315`。
- 将 clock stretching 纳入 scoreboard 预期：scoreboard 已把 DUT-Target 的 clock_stretching 列为 DUT 输出之一，后续检查应把 CSR 引起的 stretch、NACK、timeout 与总线波形一起融合到 transfer-level 比较中。依据：`dv/env/i2c_scoreboard.sv:1-61`。

## Gaps

- 未进入本包：`stretch_addr`、`stretch_rx`、`stretch_tx` 的完整组合逻辑表达式；本包只看到它们在 FSM 状态迁移和输出中的使用片段。
- 未进入本包：`i2c_core` 中 `acq_stretch` / `tx_stretch` 中断状态到 `intr_state` 的最终生成逻辑；本包只有 covergroup 注释和 `event_tx_stretch_o` 的 RTL 片段。
- 未进入本包：`CTRL` 寄存器完整字段文档；本包中 `CTRL.ACK_CTRL_EN`、`CTRL.NACK_ADDR_AFTER_TIMEOUT`、`CTRL.TX_STRETCH_CTRL_EN` 主要出现在规格引用、sequence 和 testplan 中。
- 未进入本包：`STATUS.ACK_CTRL_STRETCH` 的完整寄存器文档；本包只在 `data/i2c.hjson:957-1027` 中作为 `ACQ_FIFO_NEXT_DATA` 有效条件被提及。
- 未进入本包：真实回归结果；验证记忆中的样例 fixture 日志和 Verdi 文本只作为样例模板，不是真实回归结果。`data/memory/samples/sim/i2c_target_stretch_timeout.log:1-10`, `data/memory/samples/verdi/i2c_stretch_timeout.failure.txt:1-6`