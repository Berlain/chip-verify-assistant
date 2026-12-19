# uart_parity_v1 追踪矩阵：规格语义项 ↔ 金 TB 检查点

检查点名即金 TB 中 `$display` 标签，可直接 grep。CLKS_PER_BIT=8，
帧长 11 bit = 88 拍。TX 波形逐 bit 采样与直驱 RX 独立验证
校验位生成与校验，避免回环下奇偶性错误互相抵消。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| UP1 | reset：异步，tx_o=1、busy/done/valid/parity_err/frame_err=0、rx_data=0、帧作废 | `tx idle high/not busy/done low after reset`、`rx data zero/valid low/parity err low/frame err low after reset`、`async reset tx idle/busy low/rx data/parity err low`、`loopback after async reset` |
| UP2 | 接受边沿：busy 置位、tx_o 拉低（起始位）；帧长恰 11×CLKS_PER_BIT | `busy/start bit right after accept`、`no done before stop bit`、`busy during stop bit`、`done pulse at frame end`、`busy drops at frame end`、`done pulse lasts one cycle`、`waveform frame one done` |
| UP3 | 8E1、LSB 先行、数据正确（非回文图样） | `tx data bit lsb first`（0x03 逐 bit）、`loopback odd/even popcount byte`（0x01/0x96）、`direct rx byte`（0x5A） |
| UP4 | TX 偶校验位：数据+校验位高电平总数为偶 | `tx even parity bit low for 0x03`（偶 popcount→0，与停止位区分）、`tx even parity bit high for 0x01`（奇 popcount→1） |
| UP5 | busy 期间 tx_start 忽略、不排队、done/valid 各一脉冲 | `busy start ignored byte/done count/valid count`（扰动数据 0xA5）、`busy start no parity error` |
| UP6 | rx_valid 每正确帧恰一脉冲；回环无校验/帧错误 | `one valid pulse odd/even byte`、`no parity error odd/even byte`、`one done pulse odd byte`、`direct rx valid pulse`、`valid pulse ended after frame` |
| UP7 | 校验错误：parity_err 一脉冲、无 valid、rx_data 不变 | `parity error pulse`、`no valid on parity error`、`no frame error on parity error`、`rx data unchanged on parity error`、`parity pulse ended after frame` |
| UP8 | 停止位低：frame_err 一脉冲、无 valid、rx_data 不变 | `frame error pulse`、`no parity error on frame error`、`no valid on frame error`、`rx data unchanged on frame error` |
| UP9 | 校验错且停止位低：双错误同周期脉冲、无 valid | `both errors parity pulse`、`both errors frame pulse`、`no valid on both errors`、`rx data unchanged on both errors` |
| UP10 | 短低毛刺（2 拍）被拒：无 valid/parity/frame 脉冲、数据保持 | `glitch gives no valid/no parity error/no frame error`、`rx data holds after glitch` |
| UP11 | 连续帧（停止位后短间隔起始位）连续接收 | `back to back first/second byte`、`back to back two valid pulses`、`back to back no parity error` |
| UP12 | TX/RX 独立：回环同时收发、直驱 RX 时 TX 空闲 | 回环各检查点（UP3/UP5/UP6）；直驱段 `direct rx byte` 等 |

未覆盖（规格已声明未定义或不适用）：X/Z 输入；波特率偏差
容忍；帧错误后 rx_i 长低/break；校验位采样点附近的毛刺；
CLKS_PER_BIT 取其他值的实例化；综合时序/面积。
