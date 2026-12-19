# 追踪矩阵：i2c_target_v1 规格语义项 ↔ 金 TB 检查点

检查点名即金 TB 中 `$display` 的标签，可直接 grep。金 TB 以
开漏总线模型扮演 I2C master（master_oe 拉低、否则上拉），
逐字节核对 ACK/NACK 与读回数据。金 TB checks=56 errors=0，
6/6 变异体被杀，见 `../selfcheck.md`。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| I21 | reset：异步，sda_oe 释放、总线空闲高、寄存器清零、指针 0 | `sda released during reset`、`bus idle high during reset`、`registers cleared by reset` |
| I22 | 地址 0x42 写/读匹配 ACK；数据字节逐个 ACK | `address write ack`、`pointer byte ack`、`write reg0/reg1 ack`、`address read ack` |
| I23 | 写：首字节指针、后续字节入寄存器、指针自增 | `read reg0 data`（A6）、`read reg1 data after ack`（59，自动增至 reg1） |
| I24 | repeated START 写指针后读 | `read setup address/pointer ack` + `address read ack` + 读回数据 |
| I25 | 指针跨 STOP 保持；只写指针不改寄存器 | `pointer only write ack`、`pointer persisted across stop` |
| I26 | 指针模 4 回绕（写 reg3→reg0、读 ACK 跨界） | `wrap write reg3/reg0 ack`、`read reg3 data`、`read wraps to reg0` |
| I27 | 指针高位忽略（0xFE→reg2） | `upper bits pointer/write ack`、`pointer upper bits ignored` |
| I28 | 地址不匹配 NACK、后续字节忽略、寄存器与指针不变 | `wrong address write nack`、`byte/second byte after wrong address ignored`、`wrong address read nack`、`wrong address changed nothing` |
| I29 | 读 MSB 先行；master ACK 后指针自增读下一寄存器 | `read reg0/reg1 data`、`read reg3 data`→`read wraps to reg0`（非回文图样） |
| I210 | master NACK 后指针不变、释放 SDA、忽略后续 SCL | `read before nack release`、`sda released after nack`（9 个额外 SCL 周期逐个查 oe/总线） |
| I211 | 异步复位中途中止：立即释放 SDA、之后可用 | `async reset releases sda`、`read after reset ack`、`usable after async reset` |
| I212 | sda_o 恒 0（只拉低或释放，永不驱动高） | `sda_o always zero`（全程监视）、`sda released at end` |

未覆盖（规格已声明未定义或子集边界外）：时钟拉伸、general
call、10 位地址、多 master 仲裁、高速模式；X/Z 输入；SCL
速率边界（TB 用 clk 10ns / SCL 半周期 150ns 的单一速率，未测
同步裕量极限）；ACK 周期中途 repeated START/STOP；综合时序。
