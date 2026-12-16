# uart 规格

简化 UART 收发器，8 数据位、无校验、1 停止位（8N1），每位
`CLKS_PER_BIT` 个时钟周期（题集配置为 8）。异步低有效复位，
`rx_i` 假定与 `clk` 同步。

## 发送

- 空闲时 `tx_o=1`、`tx_busy_o=0`。
- `tx_start_i` 在空闲周期为 1 时锁存 `tx_data_i` 并开始发送：
  起始位 0 持续 `CLKS_PER_BIT` 周期，随后数据位低位先行
  （LSB first）每位 `CLKS_PER_BIT` 周期，最后停止位 1 持续
  `CLKS_PER_BIT` 周期。
- 发送期间 `tx_busy_o=1`；停止位完整结束的周期 `tx_done_o` 脉冲
  1 周期，`tx_busy_o` 回 0。`tx_done_o` 不得在停止位结束前出现。
- 忙时 `tx_start_i` 被忽略。

## 接收

- 空闲时检测 `rx_i` 下降沿进入起始位确认：半位时间后复查，
  若已回到 1 视为毛刺并回到空闲，不产生任何输出脉冲。
- 确认起始位后在每位中点采样 8 个数据位，低位先行组装。
- 停止位采样为 1：`rx_data_o` 更新为接收字节，`rx_valid_o`
  脉冲 1 周期。
- 停止位采样为 0：`frame_err_o` 脉冲 1 周期，不产生 `rx_valid_o`，
  `rx_data_o` 不更新。
- `rx_valid_o` / `frame_err_o` 均为单周期脉冲。
