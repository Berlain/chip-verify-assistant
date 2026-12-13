# OpenTitan I2C 一期验收（三段任务）

本文是 verif-assistant 一期验收记录：验证助手，不是闭环。对每个问题只做三件事——查规格、定位相关 RTL / testbench、给出可执行的下一步验证建议。不编写完整 testbench，不跑回归，不自动修 bug。

> **历史 27B 记录，不得结转。** 下文保留当时的打包器直出，以及 2026-11-28 DashScope `qwen3.8-27b` 联网评测的原始记录，模型 id 与判定都不再改写。一期离线验收现以本地 `qwen4-35b-A3B` 为准。这些 `qwen3.8-27b` 结果，包括已冻结的 DSH 云端替身，只作历史对照，不能当作新模型的 4.1、4.2、C2 或 RTL 评测通过。4.1 仍须先在新模型上完成。

**这些答案不是本地 qwen3.8-27b（本次未启动）或任何云端模型生成的。** 每题都先用现有 `pack_context`（默认 32K 输入：约 20K 检索 / 6K 验证记忆 / 6K 说明预留，8K 输出预留）对 `data/index/i2c_chunks.jsonl` 和 `data/memory/verif_memory.jsonl` 打包，然后**只根据打包结果**陈述事实；引用一律是包内的路径 + 行号。这与 harness 将来交给本地 Qwen 的 payload 相同。包里没有的内容会在 Gaps 中写明，不会从索引或源码树补写。

打包命令等价于：

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli \
  --pack data/index/i2c_chunks.jsonl \
  --query "<query>" --budget 32000
```

或 MCP 工具 `pack_context`。本次三题的统计与全文备份在 `notes/acceptance-packs/`（审查用，不是验收正文）。

第三题选用 **Controller NACK handling**。理由：它有独立的 Theory of Operation 章节和专用 CSR `HOST_NACK_HANDLER_TIMEOUT`，检索包里同时有 `i2c_controller_fsm` 与 `i2c_host_may_nack_vseq`，与第 1 题（目标拉低 SCL 拉伸）和第 2 题（控制器如何驱动 / 采样 `cio_scl_i`）不重复。

验证记忆中的失败用例和 VCS 日志是**明确标注的 sample fixture**，不是真实回归结果；文中仅作为“记忆里有这类日志模板”，不当作已确认的硅前失败。

---

## 任务 1：Target clock stretching

### Query used

`target clock stretching`

### Pack stats

| 桶 | 已用 / 预算 | 未用 | 条数 |
| --- | --- | --- | --- |
| 检索 (retrieved) | **19985 / 20000** | 15 | 34（dropped 94，超预算跳过，未截断） |
| 验证记忆 (memory) | **679 / 6000** | 5321 | 5（dropped 0） |
| 说明 (instructions) | 预留 **6000**，本服务未填 | — | — |
| 模型输出 | 预留 **8000**，打包未占用 | — | — |

检索按 `source_type`：spec 12 条 / 4059 tokens，rtl 12 条 / 8073 tokens，testbench 10 条 / 7853 tokens。记忆：conclusion 2、failing_case 2、tool_result 1。输入预算 32K，未使用 64K 上限，也未填 256K 窗口。程序检查：检索与记忆中**每一条都带 path:start-end 引用**。

规格 + RTL 足以回答“何时、如何拉伸 SCL”；testbench 覆盖 TX_STRETCH_CTRL 与 ACQ 满后 NACK 两条路径。判定：**通过**（见 Gaps）。

### 查规格

目标可通过把 SCL 拉低来暂停事务。本设计在三种情况下拉伸时钟：

1. 收到地址之后、写入 ACQ FIFO 之前；
2. 写传输中，(N)ACK 位发送完成之前；
3. 读传输中，controller-transmitter 发出 ACK 之后。

（`doc/theory_of_operation.md:185-191`）

注释还提到 `CTRL.NACK_ADDR_AFTER_TIMEOUT` 理论上可在地址 ACK 位之前拉伸，但“this feature has not received sufficient DV, so it is left mostly undocumented”（同上）。Features 也写了目标模式的自动 clock stretching，并声明目标只兼容支持拉伸的控制器（`README.md:17-49`）。

三种情况的软件可见行为：

- **地址之后**：若 ACQ FIFO 没有空间收下地址和 R/W 位，目标在 ACK 位之后拉伸，并产生 `acq_stretch` 中断，等待软件腾出空间（`doc/theory_of_operation.md:193-196`）。
- **写过程中**：控制器要写入数据字节而 ACQ 无空间时，在 ACK 位的 SCL 上升沿之前拉伸。若启用 Target ACK Control Mode 且 Auto ACK Counter 已到 0，也会拉伸。同样产生 `acq_stretch`（`doc/theory_of_operation.md:198-203`）。`TARGET_ACK_CTRL.NBYTES` 进一步规定：`CTRL.ACK_CTRL_EN=1` 且该计数为 0 时，在字节的 (N)ACK 相位拉伸；写传输开始时计数清 0；只有在目标正在拉伸时软件写该 CSR 才会被接受；地址字节在 ACQ 有空间时总是 ACK；拉伸超过 `TARGET_TIMEOUT_CTRL` 会自动 NACK（`doc/registers.md:792-807`）。
- **读过程中**：TX FIFO 空、ACQ FIFO 多于 1 项（可能有未处理的 STOP/RESTART/START）、或 `TARGET_EVENTS` 中有未处理事件时拉伸，并产生 `tx_stretch`（`doc/theory_of_operation.md:205-212`）。`TARGET_EVENTS` 会在读传输开头导致拉伸，即使 TX FIFO 已有数据；置位的 bit 必须写 1 才能清除 `tx_stretch`（`doc/registers.md:880-889`）。

`TARGET_TIMEOUT_CTRL`：目标内部拉伸超时。累计整笔事务的拉伸时间（相当于 SMBus cumulative target clock extension）。超时后，对输入数据字节发 NACK，对输出数据释放 SDA；地址字节行为由 `CTRL.ACK_ADDR_AFTER_TIMEOUT` 配置（`doc/registers.md:724-732`）。

控制器侧相关规格（同包）：正常的目标拉伸不会触发 `scl_interference`；若目标把某个 SCL 周期拉低超过 `TIMEOUT_CTRL.VAL` 个 clock tick，则断言 stretch timeout 中断（`doc/theory_of_operation.md:360-399`）。测试计划 `host_mode_clock_stretching` 要求验证 Host-Mode 对长短拉伸都稳健，并写明实现限制 **THIGH >= 4** 才能保证拉伸可被检测到，Agent 释放 SCL 可以与 Host 时钟异步；对应测试名为 `i2c_host_stretch_timeout`（`data/i2c_testplan.hjson:500-574`）。`target_mode_tx_stretch_ctrl` 要求在 `TX_STRETCH_CTRL` 使能时，新的 read 置位 `TARGET_EVENTS.TX_PENDING`，目标一直拉低 SCL 直到该 bit 被清除；对应测试 `i2c_target_tx_stretch_ctrl`（同上）。

验证记忆中的样例结论与上述三种情况一致（`doc/theory_of_operation.md:185-191`，memory conclusion）。

### 定位代码

- **目标 FSM 端口**（`rtl/i2c_target_fsm.sv:8-73`）：`scl_i` / `scl_o`，`acq_fifo_*`（含 `acq_fifo_full_o`），`tx_fifo_rvalid_i`，`nack_timeout_i` / `nack_timeout_en_i` / `nack_addr_after_timeout_i`，`unhandled_tx_stretch_event_i`，ACK Control 相关的 `ack_ctrl_mode_i`、`auto_ack_cnt_o`、`sw_nack_i`、`ack_ctrl_stretching_o`，以及 `event_tx_stretch_o`、`event_target_nack_o`、`event_read_cmd_received_o`。与规格中的 ACQ 满、TX 空、超时 NACK、ACK 控制拉伸和 `tx_stretch` 事件一一对应。
- **控制器 FSM 如何发现目标在拉伸**（`rtl/i2c_controller_fsm.sv:128-208`，记忆结论亦指向 `:171-181`）：Host 模式下 `stretch_en && !scl_i` 时累加 `stretch_idle_cnt`。目标可在 Host 把 SCL 驱到 0 的任何时候拉伸，但 Host 只有在释放 SCL、准备产生下一个脉冲之后才能观察到。最小往返是 1 拍输出 flop + `t_r` + 2 拍输入同步器；`stretch_predict_cnt_expired` 在约 `(4 + t_r)` 周期后置位，此时若 `!scl_i` 就判定目标在拉伸。**实现要求 `thigh >= 4`，否则可能漏检。** 同一片段还开始定义 `unhandled_nak_cnt`（与第 3 题相关，不是本问核心）。
- **Testbench**：`i2c_target_tx_stretch_ctrl_vseq`（`dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:1-90` 及 `:79-173`）使能 `CTRL.TX_STRETCH_CTRL_EN`，只做 read，等待 `tx_stretch` 中断并检查 `TARGET_EVENTS.TX_PENDING`，且在该 bit 置位期间 `vif.scl_io` 必须为 0。`i2c_target_nack_acqfull_addr_vseq`（`dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73`）把 `ctrl.nack_addr_after_timeout` 置 1，在 ACQ 满、目标因等 FIFO 空间而拉伸时，若 stretch-timeout 到期则自动 NACK；并 backdoor 检查 `target_nack_count`，同时关闭 `AcqWriteStableBeforeHandshake_A`（注释说明 ACQ 满拉伸且超时后 pending `wvalid` 会撤掉，断言不再成立）。

### 下一步建议

1. **跑 / 核对 `i2c_target_tx_stretch_ctrl`**：按测试计划与现有 sequence，使能 `CTRL.TX_STRETCH_CTRL_EN`，预填 TX FIFO，插入带 RSTART 的多 transfer 读；检查 `tx_stretch` 中断、`TARGET_EVENTS.TX_PENDING` 置位期间 SCL 保持低，清除后才继续（`data/i2c_testplan.hjson:500-574`；`dv/env/seq_lib/i2c_target_tx_stretch_ctrl_vseq.sv:1-90`）。
2. **覆盖 Host 检测目标拉伸的边界**：按 `host_mode_clock_stretching`，在 **THIGH 下界（含 THIGH >= 4）** 附近配置 timing，让 Agent 做长短拉伸，并让 SCL 释放与 Host 时钟异步；确认事务仍能完成，且与文档限制一致。包内只给出测试名 `i2c_host_stretch_timeout`，**该 vseq 正文未进入本包**（`data/i2c_testplan.hjson:500-574`；RTL 依据 `rtl/i2c_controller_fsm.sv:128-208`）。
3. **ACQ 满 → 拉伸 → 超时自动 NACK**：沿用 `i2c_target_nack_acqfull_addr_vseq` 的设定（`nack_addr_after_timeout=1`，不在 iteration 之间清空 ACQ），检查 `target_nack_count`，并确认超时路径与 `TARGET_TIMEOUT_CTRL` 的自动 NACK 描述一致（`dv/env/seq_lib/i2c_target_nack_acqfull_addr_vseq.sv:1-73`；`doc/registers.md:724-732`、`:792-807`）。
4. **按三种拉伸原因分别观察中断**：地址/写路径应看到 `acq_stretch`，读路径（TX 空、ACQ>1、未清的 `TARGET_EVENTS`）应看到 `tx_stretch`；不要把合法拉伸误判为 `scl_interference`，但要把“拉低超过 `TIMEOUT_CTRL.VAL`”的 `stretch_timeout` 单独测到（`doc/theory_of_operation.md:193-212`、`:360-399`）。记忆里的样例日志模板是 `STRETCH_TIMEOUT` 时 `cio_scl_i` 仍为 0，随后 unexpected NACK（sample fixture，`data/memory/samples/sim/i2c_target_stretch_timeout.log:6-10`），可作日志检查清单，不是已确认的失败单。

### Gaps

- ToO 中 “Target Module Stretch Timeout”（约 `:352-355`）和 “Bus Timeout or Stretch Timeout”（`:315-334`）未进入本 20K 包；超时行为只能引用 CSR `TARGET_TIMEOUT_CTRL` 和中断章节里对 `TIMEOUT_CTRL.VAL` 的句子。
- 测试计划点名的 `i2c_host_stretch_timeout` sequence 正文、以及更短的 `i2c_target_stretch_vseq`，都未打进本包。
- `CTRL.NACK_ADDR_AFTER_TIMEOUT` 被规格称为 DV 不足、文档很少；包内没有该字段的完整寄存器说明。
- “Target ACK Control Mode” 正文被交叉引用，但独立章节未进入本包。
- 因多样性打包，部分 testbench（如 `i2c_env_cov`、部分 `i2c_base_vseq`）与本题关系较弱，挤占了更专门的 stretch vseq 空间。

---

## 任务 2：Controller FSM 与 `cio_scl_i`

### Query used

`cio_scl_i controller FSM`

### Pack stats

| 桶 | 已用 / 预算 | 未用 | 条数 |
| --- | --- | --- | --- |
| 检索 | **19982 / 20000** | 18 | 32（dropped 96） |
| 验证记忆 | **784 / 6000** | 5216 | 6（dropped 0） |
| 说明 | 预留 **6000**，未填 | — | — |
| 模型输出 | 预留 **8000** | — | — |

检索：rtl 11 / 7209、spec 11 / 6270、testbench 10 / 6503。记忆：conclusion 2、tool_result 2、failing_case 2。每条均有引用。规格（SCL 生成与采样约束）+ RTL（端口连接与拉伸检测）足以回答“如何驱动 / 采样 SCL”。判定：**通过**（见 Gaps）。

### 查规格

控制器与目标模块的内部状态机生成 SCL/SDA。SCL 由状态直接译码，转换时可能出现短毛刺；因此 **FSM 的 SCL/SDA 输出在送出前会再打一拍 flop**，给两条线增加一个 module clock 的延迟。若 module 时钟远高于线速度（例如 24 MHz）则无妨；若只高约 2 倍，状态机可能采样到尚未更新的 SDA。规格建议内部时钟**远高于**线速度，并且**至少 24 倍**于 I2C 线速度，以便 timing 参数更准，并吸收“规定值与实际值还差几个周期”的误差（`doc/theory_of_operation.md:582-594`）。

中断章节补充了控制器眼里的 SCL 行为：目标可以在脉冲之间把 SCL 拉低做 clock stretching，这不算 `scl_interference`；但若已经开始的 SCL 脉冲中途被拉低，则视为干扰并断言 `scl_interference`。目标把某个 SCL 周期拉低超过 `TIMEOUT_CTRL.VAL` 个 tick 时，断言 stretch timeout 中断（`doc/theory_of_operation.md:360-399`）。测试计划 `host_mode_clock_stretching` 再次强调 **THIGH >= 4** 才能保证检测到拉伸，且 Agent 释放 SCL 可与 Host 时钟异步（本包中该段出现在 `data/i2c_testplan.hjson:620-673` / 相邻 testplan 块；第 1 题包内更完整的是 `:500-574`）。第 2 题包里的 testplan 片段还包含目标在 ACQ 满或超过 `TARGET_TIMEOUT_CTRL` 时自动 NACK 的检查点（`data/i2c_testplan.hjson:565-624`），与 SCL 采样是相邻主题，不是本问的驱动路径本身。

验证记忆中的样例结论（`rtl/i2c_controller_fsm.sv:171-181`）与编译日志模板（`data/memory/samples/compile/vcs_compile_i2c.log:1-7`）都写明：控制器 FSM 并不直接看到 `cio_scl_i` 这个名字，`i2c.sv` 把它接到 `i2c_controller_fsm.scl_i`。

### 定位代码

- **顶层端口与开漏驱动**（`rtl/i2c.sv:8-128`、`:103-184`）：端口为 `cio_scl_i`、`cio_scl_o`、`cio_scl_en_o`。内部 `i2c_core` 例化为 `.scl_i(cio_scl_i)`、`.scl_o(scl_int)`。输出赋值是 **`assign cio_scl_o = 1'b0;`** 与 **`assign cio_scl_en_o = ~scl_int;`**（开漏：真正“驱动 SCL”的是 enable，数据输出恒 0）。同文件有 `ASSERT_KNOWN(CioSclKnownO_A, cio_scl_o)` 和 `ASSERT_KNOWN(CioSclEnKnownO_A, cio_scl_en_o)`。
- **控制器 FSM 端口**（`rtl/i2c_controller_fsm.sv:8-68`）：`input scl_i`、`output scl_o`，以及 `thigh_i`、`t_r_i`、`stretch_timeout_i` / `timeout_enable_i`、`host_nack_handler_timeout_i` 等。顶层把 `cio_scl_i` 接到这里的 `scl_i`（见上，及记忆结论）。
- **何时判定总线被拉低（拉伸检测）**（`rtl/i2c_controller_fsm.sv:128-208`）：与第 1 题相同的 `clk_stretch` 计数、`stretch_predict_cnt_expired` 和 `thigh >= 4` 限制。Host 释放 SCL 并经过输出 flop + 总线上升 + 输入同步之后，若 `scl_i` 仍为 0，则认为目标在拉伸。
- **Testbench 连接**：`dv/tb/tb.sv:5-122` 把 `cio_scl` 接到 DUT 的 `cio_scl_i`，`cio_scl_en` 接到 `cio_scl_en_o`，并注释 `cio_scl_o` 为 hardcoded to 0。`dv/sva/i2c_bind.sv:4-32` 把 `i2c_protocol_cov` 绑在 DUT 上，其 `.scl(cio_scl_i)`。`i2c_glitch_vseq`（`dv/env/seq_lib/i2c_glitch_vseq.sv:1-71` 等）在本包中，可用于 SCL 毛刺 / 干扰类刺激，但本片段不是专门的 stretch 检测序列。

### 下一步建议

1. **核对开漏连接与已知值断言**：仿真或形式检查 `cio_scl_o` 恒 0、`cio_scl_en_o = ~scl_int`、`cio_scl_i` → `i2c_controller_fsm.scl_i`；确认 `CioSclKnownO_A` / `CioSclEnKnownO_A` 在复位后保持（`rtl/i2c.sv:8-128`、`:103-184`；`dv/tb/tb.sv:5-122`）。
2. **专门测控制器的拉伸检测窗口**：按 FSM 注释，在释放 SCL 后、`stretch_predict_cnt_expired` 之前 `scl_i` 仍低不应提前判拉伸；到期后仍低才算拉伸。必须覆盖 **thigh < 4（若被允许）与 thigh >= 4 边界**，并让对端异步释放 SCL（`rtl/i2c_controller_fsm.sv:128-208`；`data/i2c_testplan.hjson:500-574` 在第 1 题包中，本包 testplan 亦强调相关 NACK/拉伸超时检查）。对应测试名仍是 `i2c_host_stretch_timeout`，**其 vseq 正文未进入本包**。
3. **区分合法拉伸与 `scl_interference`**：目标在脉冲间隙拉低 SCL 不应触发 `scl_interference`；脉冲进行中被拉低则应触发。可结合已 bind 到 `cio_scl_i` 的 `i2c_protocol_cov` 以及 `i2c_glitch_vseq` 观察干扰路径（`doc/theory_of_operation.md:360-399`；`dv/sva/i2c_bind.sv:4-32`；`dv/env/seq_lib/i2c_glitch_vseq.sv:1-71`）。
4. **核对时钟比**：按应用笔记，确认测试配置里 module clock 至少是线速度的 24 倍，避免 1 拍输出 flop 让 FSM 误采样 SDA/SCL（`doc/theory_of_operation.md:582-594`）。Programmer's Guide 里的 timing 校准细节**未进入本包**，只能引用到这一交叉链接。

### Gaps

- `i2c_host_stretch_timeout` vseq 正文未进本包。
- Programmer's Guide “timing-parameter-tuning-algorithm” 被应用笔记引用，但该节未打包。
- `TIMEOUT_CTRL` 寄存器本文化未作为独立块进入本包（只有中断章节中的 `TIMEOUT_CTRL.VAL`）。
- 词法 / 多样性打包带入了与本题弱相关的 Controller NACK Handling、`HOST_NACK_HANDLER_TIMEOUT`、部分 target NACK sequence，挤占了更多 `i2c_controller_fsm` 状态转移片段（例如更完整的 ClockPulse / ClockHigh 输出逻辑可能被 drop）。
- 记忆里的 stretch-timeout 失败样例与本题的采样路径相关，但是 fixture，不是真实失败单。

---

## 任务 3：Controller NACK handling

### 选题与理由

选用 **controller NACK handling**（查询 `controller NACK handling`）。它不是第 1 题的目标 SCL 拉伸，也不是第 2 题的 `cio_scl_i` 驱动 / 采样；规格有独立小节，CSR、控制器 FSM、Host-mode sequence 在 32K 包里都找得到。

### Pack stats

| 桶 | 已用 / 预算 | 未用 | 条数 |
| --- | --- | --- | --- |
| 检索 | **19959 / 20000** | 41 | 32（dropped 96） |
| 验证记忆 | **784 / 6000** | 5216 | 6（dropped 0） |
| 说明 | 预留 **6000**，未填 | — | — |
| 模型输出 | 预留 **8000** | — | — |

检索：spec 12 / 5788、testbench 10 / 7461、rtl 10 / 6710。记忆 6 条均为与拉伸相关的 sample fixture，对本题只是弱相关。每条均有引用。规格 + 控制器 FSM + `i2c_host_may_nack_vseq` 足以回答控制器如何对待 unexpected NACK。判定：**通过**（见 Gaps；注意包内大量 *target* NACK 序列不要误当作 controller 路径）。

### 查规格

若控制器发出一个字节且第 9 位是来自 Target/Bus 的 NACK，通常断言 `controller_halt`（受 `FDATA.NAKOK` 调节）。一旦 `controller_halt` 断言，Controller FSM 停住，直到 `CONTROLLER_EVENTS.NACK` 被清除。软件通常有两条路：

1. 把 `CTRL.ENABLEHOST` 置 0 结束当前事务，并清空 FIFO，准备新事务；
2. 清空 FIFO 后向 FMTFIFO 写入新的 FDATA，且**第一条应置 `FDATA.START`，以产生 repeated start**，从而不结束事务就开新 transfer。

然后清除 `CONTROLLER_EVENTS.NACK` 才能继续。`controller_halt` 是 CIP status 类型，**写 `INTR_STATE.CONTROLLER_HALT` 不会清除**；必须把 `CONTROLLER_EVENTS` 里所有贡献事件都清掉，中断才会撤（`doc/theory_of_operation.md:88-110`）。中断章节重复了“第 9 位 NACK → `controller_halt`（受 NAKOK 调节）”，并说明总线超时或仲裁丢失也会走同一 halt 中断（`doc/theory_of_operation.md:360-399`）。

Controller Module 还说明：默认每个发送字节都要 ACK，否则报异常；若命令本身不需要 ACK，应在 FBYTE 上置 `FDATA.NAKOK`，收不到 ACK 时不应打断。unexpected NACK、总线超时或发送时丢仲裁时，模块 halt，没有软件介入就不会继续处理 FMT FIFO 命令。RX FIFO 满**不会**停止命令处理，可能溢出（`doc/theory_of_operation.md:76-86`）。

若软件响应慢，可用 `HOST_NACK_HANDLER_TIMEOUT` 在超时后自动发 STOP 并回到 idle 再 halt。超时置位 `CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT`，同样会（保持）断言 `controller_halt`，清掉之前不能开新事务（`doc/theory_of_operation.md:88-110`；CSR 正文 `doc/registers.md:829-845`）。CSR 还写明：halt 期间事务并未结束（没有 STOP），块把 **SCL 拉住、SDA 释放**；使能 bit 必须打开该功能才生效。

时序：FSM 因 unexpected NACK 第一次停下时，事务仍在进行；模块停在 (N)ACK 位 hold time 之后、SCL 下降沿之后，**SCL 保持为低**。若处理超时或 `CTRL.ENABLEHOST` 被清掉，则在送出 STOP 之后再次 halt；STOP 结束事务，FSM 停在 bus idle，SDA 和 SCL 都释放（`doc/theory_of_operation.md:88-110`）。

同包还有 **Target NACKs** 规格（`doc/theory_of_operation.md:214-236`）：这是目标模块发出 NACK、sticky 到事务结束、`NACK_STOP` 进 ACQ FIFO 等行为，**不是**控制器的 halt-on-NACK。下文建议不要把 `i2c_target_nack_*` 序列当成第 3 题的主路径。

Programmer's Guide “Controller Module Operations” 在本包中**只有标题一行**（`doc/programmers_guide.md:115-115`），没有操作步骤。

### 定位代码

- **控制器 FSM 在 Idle 对 unhandled NACK 的处理**（`rtl/i2c_controller_fsm.sv:584-670`）：若 `host_enable_i` 且存在 `unhandled_unexp_nak_i` 或 `unhandled_nak_timeout_i` 或 `halt_controller_i`，FSM 停在此处，**当前事务不结束，SCL 保持当前状态**。注释给出软件路径：关掉控制器，或先清理 / 填充 FMT FIFO 再清 `CONTROLLER_EVENTS.NACK`。若超时功能打开且软件太慢，则强制发 Stop；短超时也可用来在 unexpected NACK 时自动 Stop。当 `trans_started && unhandled_nak_cnt_expired` 时，`auto_stop_d = 1`，转到 `ClockStop`。同一模块端口列表（`rtl/i2c_controller_fsm.sv:8-68`）包含 `fmt_flag_nak_ok_i`、`unhandled_unexp_nak_i`、`unhandled_nak_timeout_i`、`host_nack_handler_timeout_i` 和 `event_nak_o`。
- **Host-mode sequence**（`dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44`）：在常规 DUT-Controller 事务上，把 Agent 换成可随机 NACK 任何发向它的字节的 sequence（`i2c_target_may_nack_seq`）。初始化时屏蔽若干噪音中断（含 `stretch_timeout`），并**打开** `host_nack_handler_timeout.en`，`val` 设为 `30'd5000`，注释写明超时要长于 handler latency。
- 包内还有 `i2c_core.sv:318-384`、`i2c_target_nack_acqfull_*`、`i2c_target_nack_txstretch_vseq` 等。后三者是**目标**在 ACQ 满 / TX 拉伸下的 NACK，用来对照则可，不应替代 `i2c_host_may_nack_vseq`。本包 testplan 片段（`data/i2c_testplan.hjson:866-925`）讲的是目标在读传输中丢失仲裁后 NACK 并等待 STOP，也不是 Host halt-on-NACK。

### 下一步建议

1. **以 `i2c_host_may_nack_vseq` 为主路径**：Agent 随机 NACK DUT-Controller 发出的字节；确认 `host_nack_handler_timeout` 已使能且阈值（sequence 里是 5000）大于软件处理延迟，避免测试还没处理完就被自动 STOP（`dv/env/seq_lib/i2c_host_may_nack_vseq.sv:1-44`；`doc/registers.md:829-845`）。
2. **检查 halt 时的总线与 CSR**：unexpected NACK 且未置 `FDATA.NAKOK` 时，应断言 `controller_halt`，`CONTROLLER_EVENTS.NACK` 置位，SCL 保持低、SDA 释放、没有 STOP；写 `INTR_STATE.CONTROLLER_HALT` 不应撤中断，必须清 `CONTROLLER_EVENTS`（`doc/theory_of_operation.md:88-110`、`:360-399`；`rtl/i2c_controller_fsm.sv:584-670`）。
3. **两条软件恢复路径都要打到**： (a) `CTRL.ENABLEHOST=0`，清空 FIFO，期望随后出现 STOP、FSM 停在 bus idle 且 SCL/SDA 释放；(b) 清空后向 FMTFIFO 写入以 `FDATA.START` 开头的新命令（repeated start），再清 `CONTROLLER_EVENTS.NACK`，事务不结束（`doc/theory_of_operation.md:88-110`）。
4. **超时自动 STOP**：缩短 `HOST_NACK_HANDLER_TIMEOUT.VAL`（或故意延迟软件清 NACK），确认发出 STOP、`CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT` 置位、FSM 回 idle 仍 halt，直到该 bit 被清除（`doc/theory_of_operation.md:88-110`；`doc/registers.md:829-845`；FSM 中 `unhandled_nak_cnt_expired` → `ClockStop`，`rtl/i2c_controller_fsm.sv:584-670`）。另测 `FDATA.NAKOK`：不期望 ACK 的命令不应因缺 ACK 而 halt（`doc/theory_of_operation.md:76-86`）。不要用包内的 `i2c_target_nack_*` 序列替代上述 Host 路径（那些对应 `doc/theory_of_operation.md:214-236`）。

### Gaps

- Programmer's Guide 的 Controller 操作步骤几乎完全没进包（只剩标题 `doc/programmers_guide.md:115-115`）。
- `CONTROLLER_EVENTS`、`FDATA.NAKOK`、`CTRL.ENABLEHOST` 没有独立的寄存器字段块，只能用 ToO / CSR `HOST_NACK_HANDLER_TIMEOUT` 中的交叉引用。
- 进入 20K 包的 testplan 片段是目标仲裁丢失 NACK，不是 Host NACK handler；Host 侧要靠 sequence 与规格，而不是这份 testplan 切片。
- 多样性带来大量目标 NACK / ACQ-full 序列和部分 `i2c_target_fsm`，相关但容易干扰答题；更完整的 `unhandled_nak` 计数器实现（在 `i2c_controller_fsm.sv` 更靠前的片段）只在第 1 题包里看到开头。
- 本问的验证记忆全是 clock-stretch fixture，没有专门的 controller-NACK 结论或真实 VCS 日志。

---

## 总览

| 任务 | 查询 | 检索 | 记忆 | 规格+RTL 是否够用 | 引用 | 预算 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1. 目标 clock stretching | `target clock stretching` | 19985/20000 | 679/6000 | 是（三种拉伸 + target/controller FSM + 专用 vseq） | 全部有 | 未超 | **通过** |
| 2. 控制器 FSM 与 `cio_scl_i` | `cio_scl_i controller FSM` | 19982/20000 | 784/6000 | 是（开漏连接、flop 延迟、拉伸检测窗口） | 全部有 | 未超 | **通过** |
| 3. Controller NACK handling | `controller NACK handling` | 19959/20000 | 784/6000 | 是（halt 语义 + FSM Idle + host_may_nack vseq）；须与 target NACK 分开 | 全部有 | 未超 | **通过** |

共同缺口：说明桶仍空（留给 harness 系统提示）；记忆桶因样例条目较短只用了约 0.7–0.8K；部分点名的 vseq / 寄存器章节因 20K 检索上限和多样性策略未进入对应包。本地 qwen3.8-27b 未运行，本文不是模型输出。

---

## DashScope 联网评测（2026-11-28，历史 qwen3.8-27b 结果）

本次是对**已有打包上下文**的 **DashScope 联网评测**，不是离线本地 qwen3.8-27b 验收，也未改写上文的 pack-only 答案。三题均复用 `notes/acceptance-packs/` 中已有 retrieved / memory 备份，未重新打包。评测脚本在说明桶内加入了约 455 字符的系统提示（远低于预留 6K），要求只根据打包材料作答、引用 path:start-end、区分 sample fixture，并写出查规格 / 定位代码 / 下一步建议与 Gaps。

| 项 | 值 |
| --- | --- |
| 日期 | 2026-11-28 19:27–19:37（Asia/Shanghai，UTC+8） |
| API | `https://dashscope.aliyuncs.com/compatible-mode/v1`（OpenAI 兼容） |
| 请求的模型 id | `qwen3.8-27b`（按用户给出的名称首次尝试，未先改名） |
| 实际使用的模型 id | `qwen3.8-27b`（三次 HTTP 200；响应里的 `model` 字段同名） |
| 参数 | `temperature=0`，`max_tokens=8000`，超时 600s；瞬时网络错误最多再试 2 次（本次未触发） |
| 原始请求（无 Authorization）与响应 | `notes/acceptance-packs/dashscope-eval/` |
| 可见答案摘录 | 同目录 `task*-answer-content.md`（完整响应含长段 `reasoning_content`，见 `task*-answer.md` / `task*-response.json`） |

Token 用量（DashScope 返回）：

| 任务 | prompt | completion（其中 reasoning） | total | 时延 | finish_reason |
| --- | ---: | ---: | ---: | ---: | --- |
| 1. target clock stretching | 28747 | 19488（14513） | 48235 | 197s | stop |
| 2. cio_scl_i controller FSM | 29689 | 20310（15808） | 49999 | 249s | stop |
| 3. controller NACK handling | 27791 | 18596（13195） | 46387 | 189s | stop |

三次调用均成功。输入侧 prompt tokens 约 28–30K，落在默认 32K 输入预算附近。输出侧：模型默认开启 thinking，`max_tokens=8000` **并未限制 reasoning**，三次 completion 都到了约 18–20K（其中 13–15K 为 thinking）。可见答案本身均以 `stop` 结束，未见截断。这是联网 API 行为，不是打包失败。

判定规则与上文 pack-only 相同：答案是否站得住、引用是否都在包内、有无编造未引用事实。已知打包缺口（testplan/ToO 切片不全、第 3 题缺少 NACK 记忆、说明桶原本为空、memory 检索无 stemming）本身不导致一期失败，但若伤害了模型作答会记在下面。

### 任务 1：Target clock stretching — **通过**

模型正确写出三种拉伸条件（地址后 / 写 (N)ACK 前 / 读时 controller ACK 后），以及 `acq_stretch`、`tx_stretch`、`TARGET_TIMEOUT_CTRL`、ACK Control Mode、`TARGET_EVENTS` 和 “正常拉伸不是 `scl_interference`、超时才报 `stretch_timeout`”。定位覆盖 `i2c_target_fsm` 的 Stretch* 状态、控制器 `stretch_idle_cnt` / `stretch_predict_cnt_expired` / `thigh >= 4`，以及 `i2c_target_tx_stretch_ctrl_vseq`、`i2c_target_nack_acqfull_addr_vseq` 和 testplan `host_mode_clock_stretching`。下一步建议与 pack-only 写的四条主路径一致，并补充了 coverage / glitch 状态边界。样例日志被明确标成 fixture，未当成真实失败。35 处 path:start-end 引用全部能在本包中精确对上。

已知缺口的影响有限：ToO 中 Stretch Timeout / Bus Timeout 专节仍未进包，模型改用 CSR `TARGET_TIMEOUT_CTRL` 与中断章节，做法与 pack-only 相同；`i2c_host_stretch_timeout` vseq 正文仍不在包内，模型没有假装引用它。memory 对 stretch / stretching 无 stemming 未明显伤及本题（相关结论和 fixture 都打进了包）。

### 任务 2：Controller FSM 与 `cio_scl_i` — **通过**

模型抓住了开漏连接（`cio_scl_o` 恒 0、`cio_scl_en_o = ~scl_int`）、FSM 输出再打一拍 flop、内部时钟建议至少 24 倍线速、以及 `stretch_en && !scl_i` 计数、`stretch_cnt_threshold = 2 + t_r`、注释中的 round-trip 与 `thigh >= 4`。定位从顶层 `cio_scl_i` → `i2c_core.scl_i` 写到 FSM 的 `scl_i` / `scl_i_q` 与 `SetupStart` 保持等待。下一步建议覆盖开漏检查、拉伸检测窗口、timeout 边界、以及合法拉伸与 `scl_interference` 的区分。20 处引用全部在包内。

比 pack-only 更谨慎的一点：模型写明本包**只看到**顶层到 `i2c_core.scl_i` 的连线，`i2c_core` 内部再接到 `i2c_controller_fsm.scl_i` 的完整例化未进包；记忆结论只作 sample fixture 线索，不当成真。这与包内容相符。轻微不足：没有像 pack-only 那样点名缺失的 `i2c_host_stretch_timeout` vseq，也没有把 “module clock ≥ 24×” 单独列为一条建议（规格里已写到）。多样性带进的 NACK halt 时 SCL 保持低被用作相关观察点，没有明显跑题或编造。

### 任务 3：Controller NACK handling — **通过**

halt 语义完整：第 9 位 NACK（受 `FDATA.NAKOK` 调节）→ `controller_halt` / `CONTROLLER_EVENTS.NACK`；status 中断不能靠写 `INTR_STATE.CONTROLLER_HALT` 清除；两条软件恢复路径（`CTRL.ENABLEHOST=0` 清 FIFO 并发 STOP，或先清 FIFO 再以 `FDATA.START` 做 repeated start）；`HOST_NACK_HANDLER_TIMEOUT` 超时自动 STOP 并置 `UNHANDLED_NACK_TIMEOUT`；第一次 halt 时事务未结束、SCL 拉低、SDA 释放。定位以 `i2c_controller_fsm` Idle 中的 `unhandled_unexp_nak_i` / `unhandled_nak_cnt_expired` → `ClockStop`，以及 `i2c_host_may_nack_vseq`（`val=5000`）为主路径，并专门用一节把 `i2c_target_nack_*`、ACQ `NACK_STOP`、`TARGET_NACK_COUNT` 划到 **target NACK**，避免混用。下一步建议覆盖最小 NACK 场景、两条恢复路径、超时、`NAKOK` 与 `READB` 不兼容。34 处引用全部在包内。

已知缺口 **未伤害作答**：本包记忆全是 clock-stretch fixture，没有专门的 controller-NACK 记忆项；模型多次写明这些是 SAMPLE FIXTURE，不得当作真实 controller-NACK 失败单。Gaps 也记录了 testplan 切片是目标仲裁丢失、以及 `CONTROLLER_EVENTS` / `CTRL.ENABLEHOST` / `FDATA` 没有完整字段块。Programmer's Guide 几乎只有标题这一已知缺口，模型未单独点名，但不影响主结论。

### 评测总览

| 任务 | 查询 | API | 模型 id | 引用是否在包内 | 与 pack-only 是否相符 | 编造未引用事实 | 判定 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1. 目标 clock stretching | `target clock stretching` | 成功 | `qwen3.8-27b` | 35/35 精确命中 | 是 | 未发现 | **通过** |
| 2. 控制器 FSM 与 `cio_scl_i` | `cio_scl_i controller FSM` | 成功 | `qwen3.8-27b` | 20/20 精确命中 | 是（对 `i2c_core` 内连线更谨慎） | 未发现 | **通过** |
| 3. Controller NACK handling | `controller NACK handling` | 成功 | `qwen3.8-27b` | 34/34 精确命中 | 是；正确区分 target NACK | 未发现 | **通过** |

**结论：** 三次 DashScope 联网调用全部成功，模型 id 为 `qwen3.8-27b`。在已打包的 32K 上下文上，三道一期任务的可见答案均可视为通过。已知打包缺口没有单独把任一题打成失败。本文新增部分只记录这次联网评测，不替代、不覆盖上文的 pack-only 历史答案。

