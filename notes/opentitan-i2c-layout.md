# OpenTitan I2C 验收源（一期）

仓库：https://github.com/lowRISC/opentitan
网页规格：https://opentitan.org/book/hw/ip/i2c/

## 路径
- 规格/文档：`hw/ip/i2c/doc/`
  - theory_of_operation.md
  - programmers_guide.md
  - registers.md
  - interfaces.md
  - checklist.md
- 寄存器与测试计划：`hw/ip/i2c/data/`（i2c.hjson, i2c_testplan.hjson）
- RTL：`hw/ip/i2c/rtl/`
  - i2c.sv, i2c_core.sv, i2c_pkg.sv
  - i2c_controller_fsm.sv, i2c_target_fsm.sv
  - i2c_bus_monitor.sv, i2c_fifos.sv, i2c_fifo_sync_sram_adapter.sv
  - i2c_reg_top.sv, i2c_reg_pkg.sv
- DV / testbench：`hw/ip/i2c/dv/`（env, tb, tests, sva, cov）

全仓后期进检索库；一期任务先盯 I2C 这一个 IP。
