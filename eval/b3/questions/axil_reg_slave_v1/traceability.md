# 追踪矩阵：axil_reg_slave_v1 规格语义项 ↔ 金 TB 检查点

检查点名即金 TB 中 `$display` 的标签（带场景前缀，如
`write reg0 simultaneous bvalid asserted`），可直接 grep。
金 TB 以 AXI4-Lite master 任务扮演对端：AW/W 三种到达顺序、
响应反压延迟、有界等待（坏从机报 FAIL 不挂死）。
金 TB checks=273 errors=0，6/6 变异体被杀，见 `../selfcheck.md`。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| AX1 | reset：异步，ready/valid 全低、resp/rdata 为 0、寄存器清零 | `readys/valids low during reset`、`resp and rdata zero during reset`、`reg0 zero after reset` |
| AX2 | 复位释放后三路 ready 高 | `readys high after reset release` |
| AX3 | AW/W 同周期、AW 先、W 先三种顺序均完成 | `write reg0 simultaneous/aw and w accepted`、`write reg1 aw first …`、`write reg2 w first …` 及各自读回 |
| AX4 | 四寄存器独立读写（0x00/04/08/0C） | `read reg0/reg1/reg2/reg3 rdata value` |
| AX5 | bvalid 在第二通道接受后下一周期、bresp=OKAY | 每写场景 `bvalid asserted`、`bresp value`（任务在接受后有界等待并核对） |
| AX6 | rvalid 在 AR 接受后下一周期、rdata/rresp 同周期有效 | 每读场景 `rvalid cycle after ar`、`rdata/rresp value` |
| AX7 | ready 语义：通道等待对方时对应 ready 低、另一路高；bvalid/rvalid 期间 ready 低；响应完成后 ready 恢复 | `awready drops while aw pending`、`wready high while aw pending`、`wready drops while w pending`、`awready high while w pending`、每场景 `write readys low while bvalid`、`arready low while rvalid`、`write readys/arready back after response` |
| AX8 | WSTRB 字节使能（0101/1010 两组互补、0000 不改但 OKAY） | `wstrb 0101/1010 lanes`、`wstrb zero no change` |
| AX9 | bvalid/bresp 在 bready 反压下保持、握手后下一周期落 | `write bready delayed bvalid held under backpressure`、`bvalid drops after bready` |
| AX10 | rvalid/rdata/rresp 在 rready 反压下保持、握手后落 | `read rready delayed rvalid held under backpressure`、`rvalid drops after rready` |
| AX11 | 未映射地址 SLVERR、写不别名、读回 0 | `unmapped write slverr`、`unmapped write no alias`、`unmapped read slverr zero`、`far unmapped read slverr`（0xFC） |
| AX12 | 非对齐地址 SLVERR、写不改寄存器、读回 0 | `unaligned write slverr`、`unaligned write no change`、`unaligned read slverr zero` |
| AX13 | 背靠背连续写/读 | `back to back write/read 0..3 …` |
| AX14 | 同边沿同寄存器读+写：读回旧值、之后读回新值 | `read and write complete same cycle`、`same edge read returns old value`、`read sees written value after` |
| AX15 | 异步复位清通道状态与寄存器、之后可用 | `async reset drops readys/valids`、`reg0/reg2 cleared by async reset`、`usable after async reset` |

未覆盖（规格已声明未定义或不适用）：X/Z 输入；master 违反
valid 保持/payload 稳定假设的行为；bresp/rresp/rdata 在 valid
落下后的值（规格只定义 valid 期间）；多笔未完成读/写排队
（规格 ready 语义只允许一笔在途，未测 master 强行连发）；
AW/W 与 AR 三通道同边沿到不同寄存器（只测了同寄存器）；
综合时序/面积。
