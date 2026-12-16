# prog_counter 规格

8 位可编程分频计数器，异步低有效复位。

## 接口

- `clk` / `rst_n`：时钟与异步低有效复位，复位后计数、分频计数与
  中断标志均为 0。
- `en_i`：使能。`en_i=0` 时计数与分频计数都保持不变。
- `prescale_i[3:0]`：分频系数。使能时每 `prescale_i + 1` 个时钟周期
  产生一次计数 tick（`prescale_i=0` 时每周期 tick）。
- `load_i` / `load_data_i[7:0]`：装载。`load_i=1` 的周期把
  `load_data_i` 装入计数器并清零分频计数；装载优先于使能计数，
  同周期使能不额外加一。
- `count_o[7:0]`：当前计数值。
- `terminal_o`：组合输出，`count_o == 8'hFF` 时为 1。
- `irq_o`：溢出中断标志，粘性。计数在 tick 时从 `8'hFF` 回绕到
  `8'h00` 的周期置 1；仅回绕 tick 置位，停在 `8'hFF` 本身不置位。
- `irq_clear_i`：`irq_clear_i=1` 的周期清除 `irq_o`。

## 时序要点

- 分频 tick 只在使能且分频计数到达 `prescale_i` 的周期发生。
- 装载清零分频计数，装载后的第一次 tick 在 `prescale_i + 1` 个
  使能周期后发生。
- 回绕只发生在 tick 周期：`prescale_i > 0` 且计数停在 `8'hFF` 时，
  非 tick 周期计数与中断标志都不变。
