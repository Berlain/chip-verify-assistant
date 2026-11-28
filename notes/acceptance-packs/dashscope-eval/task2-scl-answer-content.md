## 1. 查规格

- **SCL 开漏 / 顶层驱动约束**：包内可见的 SCL 开漏描述来自顶层 RTL 注释与 assign：`cio_scl_o` 固定为 0，`cio_scl_en_o = ~scl_int`；注释说明标准/快速/快速+模式下输出按 open-drain 模拟，高电平等效 tri-state，使能时只能拉低。`rtl/i2c.sv:103-184`

- **TB 中的 pad / 上拉模型**：testbench 用 `i2c_port_conv` 连接 `cio_scl_en`、`cio_scl` 到 `scl`，并用 weak pull-up 建模外部上拉。`dv/tb/tb.sv:5-122`

- **SCL 生成与采样约束**：规格说明 SCL/SDA 由内部 controller/target FSM 生成；由于 FSM 状态直接解码 SCL，可能产生短 glitch，因此内部状态机输出的 SCL/SDA 会先经过 flop 再发出，增加 1 个模块时钟周期延迟；建议模块时钟远高于 I2C 线速，推荐至少 24x。`doc/theory_of_operation.md:582-594`

- **Controller FSM 的 SCL 输入/输出与延迟变量**：controller FSM 有 `scl_i` 输入和 `scl_o` 输出；内部有 `scl_i_q`（`scl_i` 延迟一个时钟）和 `sda_i_q`。`rtl/i2c_controller_fsm.sv:8-68`、`rtl/i2c_controller_fsm.sv:61-134`

- **SCL 时序生成**：controller FSM 使用 `tcount_sel` 选择 `tSetupStart`、`tHoldStart`、`tClockStart`、`tClockLow`、`tClockPulse`、`tClockHigh`、`tHoldBit`、`tClockStop`、`tSetupStop` 等时序计数，用于控制 SCL/SDA 时序。`rtl/i2c_controller_fsm.sv:61-134`、`rtl/i2c_controller_fsm.sv:128-208`

- **目标拉伸 / SCL interference 规格**：target 可以合法地通过拉低 SCL 做 clock stretching，但必须在 SCL pulse 开始前拉低；如果 SCL pulse 已经开始后才被拉低，则视为 SCL pulse 中断，应作为 exception 并触发 `scl_interference`。正常 stretch 不算 interference，但如果 target 把 SCL 拉低超过 `TIMEOUT_CTRL.VAL`，会触发 stretch timeout。`doc/theory_of_operation.md:360-399`

- **相关中断语义**：`INTR_STATE` 中，`stretch_timeout` 是 host-mode 中断，表示 target 拉伸超过允许超时；`scl_interference` 表示 SCL 过早下降；`sda_unstable` 表示传输期间 SDA 不恒定；`controller_halt` 表示 controller FSM halt，需要检查 `CONTROLLER_EVENTS`。`doc/registers.md:59-69`

- **TB 覆盖注释对 host-mode stretch 的描述**：覆盖注释说明 host-mode stretch 可表现为 `cio_scl_en_o` 未断言但 `cio_scl_i` 仍为低，表示 target 正在拉伸；如果拉伸周期超过 timeout，则 `intr_stretch_timeout` 被触发。`dv/env/i2c_env_cov.sv:274-355`

- **NACK halt 时 SCL 状态**：controller 因 unexpected NACK halt 后，事务未结束，SCL 保持 asserted low；如果 NACK handling timeout 发生或 `CTRL.ENABLEHOST` 清除，FSM 会发 STOP，然后回到 bus idle，SDA/SCL 释放。`doc/theory_of_operation.md:88-110`、`doc/registers.md:829-845`

- **halt 事件 latch**：`CONTROLLER_EVENTS` latch 说明 controller halt 原因，包括 `NACK`、`UNHANDLED_NACK_TIMEOUT`、`BUS_TIMEOUT`、`ARBITRATION_LOST`。`data/i2c.hjson:1016-1095`

- **多控制器 / bus free 约束**：controller FSM 有 `bus_free_i` 输入，用于判断是否可以开始新传输；多控制器 monitor 规格说明 monitor 会跟踪 bus free/busy，`MULTI_CONTROLLER_MONITOR_EN=0` 时 bus monitor 报告 bus 总是 free，controller FSM 不会被阻塞。`rtl/i2c_controller_fsm.sv:8-68`、`doc/registers.md:184-197`

---

## 2. 定位代码

### 2.1 `cio_scl_i` 到 controller FSM 的可见连接

- 顶层 `i2c` 端口包含 `input cio_scl_i`、`output logic cio_scl_o`、`output logic cio_scl_en_o`。`rtl/i2c.sv:8-128`

- 顶层 `i2c` 将 `cio_scl_i` 连接到 `i2c_core` 的 `.scl_i(cio_scl_i)`，并将 `i2c_core` 的 `.scl_o(scl_int)` 作为内部 SCL 信号。`rtl/i2c.sv:8-128`

- 顶层 open-drain 输出逻辑为：`cio_scl_o = 1'b0`，`cio_scl_en_o = ~scl_int`。因此 `scl_int=0` 时使能拉低，`scl_int=1` 时释放高电平。`rtl/i2c.sv:103-184`

- controller FSM 的 SCL 输入/输出端口为 `input scl_i` 和 `output logic scl_o`。`rtl/i2c_controller_fsm.sv:8-68`

- 包内未直接给出 `i2c_core` 内部如何实例化 `i2c_controller_fsm` 以及 `i2c_core.scl_i` 到 `i2c_controller_fsm.scl_i` 的完整连线；验证记忆样例给出线索：controller FSM 看到的是 `scl_i`，`cio_scl_i` 最终对应到该 `scl_i`。该记忆标注为 sample fixture，不作为真实回归结论。`rtl/i2c_controller_fsm.sv:171-181`

### 2.2 FSM 如何驱动 SCL

- controller FSM 在 `state_outputs` 中用 `scl_d` 表达每个状态希望 SCL 为低/释放：默认 `scl_d = 1'b1`；`Idle` 中如果 `trans_started` 则 `scl_d = 1'b0`，否则 `scl_d = 1'b1`；`SetupStart` 和 `HoldStart` 中 `scl_d = 1'b1`。`rtl/i2c_controller_fsm.sv:293-404`

- 规格说明内部 FSM 的 SCL/SDA 输出会经过 flop 后发出，因此 FSM 内部状态变化到外部 pin 会有 1 个模块时钟周期延迟。`doc/theory_of_operation.md:582-594`

- 顶层将内部 `scl_int` 反相为 `cio_scl_en_o`，且 `cio_scl_o` 固定 0；所以 controller 实际通过 open-drain enable 拉低 SCL，高电平由释放 + 外部上拉/pad 模型产生。`rtl/i2c.sv:103-184`、`dv/tb/tb.sv:5-122`

- NACK halt 场景下，RTL 中 `Idle` 状态在 `trans_started` 时保持 `scl_d = 1'b0`，与规格中 “halt 时 SCL 保持低” 对应。`rtl/i2c_controller_fsm.sv:293-404`、`doc/theory_of_operation.md:88-110`

- 如果 NACK 未被软件处理且 timeout 到期，`Idle` 状态会进入 `ClockStop` 并加载 `tClockStop`，用于自动产生 STOP。`rtl/i2c_controller_fsm.sv:584-670`

### 2.3 FSM 如何采样 SCL

- controller FSM 用 `scl_i` 直接参与状态判断，例如 `stretch_idle_cnt` 在 `stretch_en && !scl_i` 时递增。`rtl/i2c_controller_fsm.sv:128-208`

- `scl_i_q` 是 `scl_i` 的前一拍寄存器，用于检测 SCL 边沿/变化。`rtl/i2c_controller_fsm.sv:61-134`、`rtl/i2c_controller_fsm.sv:200-309`

- `SetupStart` 状态使用 `scl_i` 和 `scl_i_q` 判断是否遇到 early clock / stretch：  
  - 如果 `trans_started && !scl_i && scl_i_q`，说明 repeated Start 前 SCL 过早为低，置 `ctrl_symbol_failed`。`rtl/i2c_controller_fsm.sv:293-404`  
  - 如果 `trans_started && !scl_i && !scl_i_q && stretch_predict_cnt_expired`，说明观察到 target stretch，FSM 保持在 `SetupStart` 并重新加载 `tSetupStart`。`rtl/i2c_controller_fsm.sv:584-670`

- bus monitor 也使用 SCL 采样 START/STOP：`start_det_trigger` 与 `stop_det_trigger` 都基于 `scl_i_q && scl_i` 以及 SDA 变化。`rtl/i2c_bus_monitor.sv:87-180`

- TB 中 `i2c_protocol_cov` 被 bind 到 `i2c`，其 `.scl` 直接连接 `cio_scl_i`，可用于协议级 SCL/SDA 事件检查。`dv/sva/i2c_bind.sv:4-32`

### 2.4 FSM 如何检测 target 拉伸

- `stretch_en` 表示当前 FSM 处于 target 可能拉伸 SCL 的状态，阻止 controller FSM 继续。`rtl/i2c_controller_fsm.sv:61-134`

- `SetupStart` 中，如果 `trans_started`，则 `stretch_en = 1'b1`，因为 repeated Start 前 SCL 可能仍被 target 拉低。`rtl/i2c_controller_fsm.sv:293-404`

- `stretch_idle_cnt` 在 `stretch_en && !scl_i` 时递增，用于计数 SCL 被拉低的周期。`rtl/i2c_controller_fsm.sv:128-208`

- `stretch_cnt_threshold = 31'd2 + 31'(t_r_i)`；当 `stretch_idle_cnt == stretch_cnt_threshold` 时，`stretch_predict_cnt_expired` 置 1。RTL 注释说明这是为了覆盖释放 SCL 后观察总线效果的 round-trip 延迟，并提到需要 `thigh >= 4` 以避免漏检 stretch。`rtl/i2c_controller_fsm.sv:128-208`

- 在 `SetupStart` 的 state transition 中，如果 `trans_started && !scl_i && !scl_i_q && stretch_predict_cnt_expired`，FSM 保持 `SetupStart`，不继续下降计数，直到看到 SCL 高。`rtl/i2c_controller_fsm.sv:584-670`

- controller FSM 有 `event_stretch_timeout_o` 和 `event_scl_interference_o` 输出端口，以及 `stretch_timeout_i`、`timeout_enable_i` 输入端口；包内未给出这两个 event 的完整组合逻辑赋值。`rtl/i2c_controller_fsm.sv:8-68`

- 规格上，正常 stretch 不触发 `scl_interference`；如果 SCL pulse 已开始后被拉低，则触发 `scl_interference`；如果 stretch 超过 `TIMEOUT_CTRL.VAL`，触发 stretch timeout。`doc/theory_of_operation.md:360-399`、`doc/registers.md:59-69`

- `ctrl_symbol_failed` 会参与 `event_arbitration_lost_o`：`event_arbitration_lost_o = event_sda_unstable_o || sda_interference_i || ctrl_symbol_failed`。`rtl/i2c_controller_fsm.sv:200-309`

---

## 3. 下一步建议

- **建立最小信号观察集**：建议至少观察 `cio_scl_i`、`cio_scl_o`、`cio_scl_en_o`、`scl_int`，以及 controller FSM 内部 `scl_i_q`、`stretch_en`、`stretch_idle_cnt`、`stretch_predict_cnt_expired`、`state_q`。这些信号均在包内出现。`rtl/i2c.sv:8-128`、`rtl/i2c.sv:103-184`、`rtl/i2c_controller_fsm.sv:61-134`、`rtl/i2c_controller_fsm.sv:128-208`、`rtl/i2c_controller_fsm.sv:293-404`

- **验证 open-drain 低驱动行为**：检查当内部 `scl_int=0` 时，`cio_scl_en_o=1` 且 `cio_scl_o=0`，总线被拉低；当 `scl_int=1` 时，`cio_scl_en_o=0`，controller 释放 SCL，高电平由 pad 模型/上拉产生。`rtl/i2c.sv:103-184`、`dv/tb/tb.sv:5-122`

- **验证正常 SCL pulse 的采样**：在 host-mode 正常传输中，检查 controller 释放 SCL 后 `scl_i` 是否按预期变高，以及 `scl_i_q` 是否延迟一拍更新；确认 FSM 不会因为 1 周期输出延迟误采样尚未更新的总线状态。`doc/theory_of_operation.md:582-594`、`rtl/i2c_controller_fsm.sv:200-309`

- **验证 target stretch 检测**：构造 target 在 controller 释放 SCL 后保持 SCL 低的场景，检查 `stretch_en=1` 且 `scl_i=0` 时 `stretch_idle_cnt` 递增；检查 `stretch_idle_cnt` 达到 `2 + t_r_i` 后 `stretch_predict_cnt_expired=1`；检查 `SetupStart` 在 `trans_started && !scl_i && !scl_i_q && stretch_predict_cnt_expired` 时保持。`rtl/i2c_controller_fsm.sv:128-208`、`rtl/i2c_controller_fsm.sv:584-670`、`doc/theory_of_operation.md:360-399`

- **验证 stretch timeout 边界**：按规格分别在 `TIMEOUT_CTRL.VAL` 之前和之后保持 SCL 低；之前不应报 stretch timeout，之后应触发 stretch timeout 相关状态/中断。可观察顶层 `intr_stretch_timeout_o` 和 controller FSM 端口 `event_stretch_timeout_o`（如果该内部信号可观测）。`doc/theory_of_operation.md:360-399`、`doc/registers.md:59-69`、`rtl/i2c.sv:8-128`、`rtl/i2c_controller_fsm.sv:8-68`

- **区分 stretch 与 SCL interference**：构造 target 在 SCL pulse 已开始后才拉低 SCL 的场景；按规格这应被视为 SCL interference，而不是正常 stretch。建议观察 `event_scl_interference_o` 端口，以及 `ctrl_symbol_failed` / `event_arbitration_lost_o` 相关内部信号。`doc/theory_of_operation.md:360-399`、`doc/registers.md:59-69`、`rtl/i2c_controller_fsm.sv:8-68`、`rtl/i2c_controller_fsm.sv:293-404`、`rtl/i2c_controller_fsm.sv:200-309`

- **验证 NACK halt 时的 SCL 状态**：让 target NACK 一个 host write byte，检查 controller halt 期间 SCL 保持低、SDA 释放；如果启用 `HOST_NACK_HANDLER_TIMEOUT` 且超时，检查 FSM 发 STOP 后回到 Idle，并检查 `CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT`。`doc/theory_of_operation.md:88-110`、`doc/registers.md:829-845`、`data/i2c.hjson:1016-1095`、`rtl/i2c_controller_fsm.sv:293-404`、`rtl/i2c_controller_fsm.sv:584-670`

- **复用已有 bind / coverage 入口**：`i2c_protocol_cov` 已 bind 到 `i2c` 并采样 `cio_scl_i` / `cio_sda_i`；host-mode stretch coverage 已使用 `cio_scl_en_o`、`cio_scl_i`、`intr_stretch_timeout` 等信号。建议先基于这些已有观察点做定向检查，再补充 FSM 内部信号。`dv/sva/i2c_bind.sv:4-32`、`dv/env/i2c_env_cov.sv:274-355`

---

## Gaps

- `i2c_core` 内部如何实例化 `i2c_controller_fsm`，以及 `i2c_core.scl_i` 到 `i2c_controller_fsm.scl_i` 的完整连线未进入本包；本包只给出顶层 `cio_scl_i` 到 `i2c_core.scl_i` 的连接。`rtl/i2c.sv:8-128`

- controller FSM 中 `scl_o` 的完整 flop/assign 逻辑未进入本包；本包只给出 `scl_o` 端口、部分 `scl_d` state output，以及规格说明输出会经过 flop。`rtl/i2c_controller_fsm.sv:8-68`、`rtl/i2c_controller_fsm.sv:293-404`、`doc/theory_of_operation.md:582-594`

- `event_stretch_timeout_o` 和 `event_scl_interference_o` 的完整组合逻辑赋值未进入本包；本包只给出端口声明和部分相关内部信号，如 `ctrl_symbol_failed`、`event_arbitration_lost_o`。`rtl/i2c_controller_fsm.sv:8-68`、`rtl/i2c_controller_fsm.sv:200-309`、`rtl/i2c_controller_fsm.sv:293-404`

- 单独的 SCL open-drain 规格章节未进入本包；本包中可见的开漏描述来自顶层 RTL 注释和 TB pad 模型。`rtl/i2c.sv:103-184`、`dv/tb/tb.sv:5-122`

- `scl_i` 输入同步器的实际 RTL 代码未进入本包；本包只有 controller FSM 注释说明存在 1-cycle output flop 与 2-cycle input synchronizer 的 round-trip 延迟。`rtl/i2c_controller_fsm.sv:128-208`