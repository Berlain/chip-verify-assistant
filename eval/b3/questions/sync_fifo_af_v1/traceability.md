# sync_fifo_af_v1 追踪矩阵：规格语义项 ↔ 金 TB 检查点

检查点名即金 TB 中 `$display` 标签，可直接 grep。阈值：
ALMOST_FULL_LEVEL=6、ALMOST_EMPTY_LEVEL=2、DEPTH=8。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| FA1 | reset：异步，count/dout/双错误 flag 清零、empty=1、almost_empty=1、almost_full=0、内容丢弃 | `count/empty/not full/almost empty/not almost full/dout/overflow/underflow after reset`、`async reset count/empty/almost empty/not almost full/dout`、`usable after async reset` |
| FA2 | almost_empty 恰在 count≤2（含空），双向跟随占用 | `almost empty after reset`、`almost empty at count 1`、`almost empty at threshold 2`、`almost empty drops above threshold`、`almost empty returns at threshold`（读回落）、`almost empty low above threshold draining`、`almost empty returns draining`、`almost empty at empty` |
| FA3 | almost_full 恰在 count≥6（含满），双向跟随占用 | `not almost full at count 3`、`almost full low below threshold`（count 5）、`almost full at threshold 6`、`almost full above threshold`、`almost full at full`、`almost full still high at 6 draining`、`almost full drops below threshold` |
| FA4 | 中间占用两 almost flag 可同时为低；almost flag 不阻塞读写 | `both almost flags low mid range`；阈值区继续 push/pop 成功（FA2/FA3 的计数与数据检查） |
| FA5 | FIFO 顺序，跨填/排轮次（指针回绕） | `first out`、`drain order A3`…`A9`、`tail data after full simultaneous`、`wrap round order`（整深度一轮）、`simultaneous second out/written data out` |
| FA6 | 占用计数与 full/empty 电平（full 恰在 DEPTH） | `count after 1 push/3 pushes`、`count at almost full threshold`、`count at full`、`full at depth`、`not full at count 7`、`empty after drain/wrap round` |
| FA7 | dout 寄存输出：接受读的边沿更新，其余保持 | `dout holds during writes`、`dout holds after empty read`、`dout holds after drain`、`empty simultaneous dout holds` |
| FA8 | 同时读写（非满/非空）：都接受、占用不变 | `simultaneous read data`、`simultaneous count holds` |
| FA9 | 满时同时读写：都接受、不 overflow、新数据入队尾 | `full simultaneous read data/count holds`、`no overflow on full simultaneous`、`still full after full simultaneous`、`tail data after full simultaneous` |
| FA10 | 空时同时读写：只接受写、读被拒并置 underflow | `empty simultaneous stores write/underflow/dout holds`、`empty simultaneous data read back` |
| FA11 | 满写（无同时读）：数据丢弃、overflow 粘性 | `overflow set on full write`、`count after overflow write`、`overflow sticky`；被丢数据 EE/EF 未出现在排空序列（FA5） |
| FA12 | 空读：underflow 置位、count/dout 不变、粘性 | `underflow set on empty read`、`count after empty read`、`underflow sticky` |
| FA13 | flag_clear 清双 flag；同周期胜过 flag 置位，操作仍按规则拒绝 | `underflow cleared`、`underflow cleared again`、`clear wins over overflow set`、`count after clear plus overflow write` |

未覆盖（规格已声明未定义或不适用）：X/Z 输入；
flag_clear 与 underflow 置位同周期（只测了 overflow 一侧，
规格为对称声明）；阈值参数取其他值（如 AF=DEPTH、AE=0）
的实例化；din 在写未接受时的无关性（FA11 以数据未入队
间接约束）；综合时序/面积。
