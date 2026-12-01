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