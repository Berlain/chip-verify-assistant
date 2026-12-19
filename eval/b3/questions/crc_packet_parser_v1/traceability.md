# 追踪矩阵：crc_packet_parser_v1 规格语义项 ↔ 金 TB 检查点

金 TB 检查数 111，errors=0；变异体 6/6 被杀，见 `../selfcheck.md`。
检查点名即金 TB 中 `chk` 的标签，可直接 grep。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| CP1 | reset：异步低有效，ready=1、valid/脉冲/计数清零，半包与待输出包作废 | `ready high in reset`、`out_valid low in reset`、`counters zero in reset`、`async reset drops output immediately`、`async reset clears counters`、`parser works after async reset` |
| CP2 | 猎同步：非 0xA5 字节静默丢弃、不计数 | `no output from garbage`、`garbage not counted` |
| CP3 | CRC-8 多项式 0x07/init 0/覆盖长度+载荷，匹配时 pkt_ok 单周期脉冲、首字节同周期呈现 | `pkt_ok pulse after good CRC`、`pkt_ok is one cycle`、`first byte presented`（m1 多项式变异体由此杀） |
| CP4 | 输出流：顺序、out_last 恰在末字节、stall 时数据稳定、输出期间 in_ready=0 | `payload byte0/1/2 last`、`output stable while stalled`、`in_ready low during output`、`max-length payload order`（16 字节含载荷内 0xA5） |
| CP5 | CRC 错误：整包丢弃、pkt_err 单周期、err_count+1、无输出、ready 保持 | `pkt_err pulse on CRC mismatch`、`err_count increments on CRC mismatch`、`no output on CRC mismatch`、`pkt_err is one cycle` |
| CP6 | 长度超限（17）与零长度：长度字节处立即丢弃、drop_count+1、无脉冲无输出、后续字节按猎同步处理 | `drop_count increments on oversize length`、`no output from oversize frame`、`drop_count increments on zero length` |
| CP7 | 长度字节值等于同步字时仍按长度消费 | `sync-valued length byte consumed as length` |
| CP8 | 边界长度 1 与 16 均正常；背靠背包 | `single payload byte is last`、`pkt_ok for max-length packet`、`back-to-back first/second packet` |
| CP9 | 计数器只计各自事件、好包不改计数 | `oversize does not count as CRC error`、`counters unchanged by good packets` |

变异体对应：m1 CRC 多项式错（CP3）、m2 任意字节作同步（CP2）、
m3 长度上限差一（CP6）、m4 CRC 错仍输出（CP5）、m5 err_count 不增
（CP5/CP9）、m6 输出期间 ready 高（CP4）。

未覆盖：计数器模 256 回绕（需 256 个坏包，只验了增量语义）；
in_valid 在帧内随机间隙的组合（TB 以单周期脉冲发送、字节间天然
有间隙，但未做 valid 连续背靠背满速输入）；输出端 ready 随机抖动
（只测了 stall 2 周期与逐字节接受）；X/Z 输入（规格未定义）；
综合时序/面积。
