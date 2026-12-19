# 追踪矩阵：packet_fifo_v1 规格语义项 ↔ 金 TB 检查点

检查点名即金 TB 中 `$display` 的标签，可直接 grep。金 TB 带
队列模型，每周期核对 count/m_valid/s_ready/队首 data/last
（`model cycle` 失败行），定向阶段另有命名检查点，随机阶段
以随机 valid/ready 反压跑 300 周期对同一模型。
金 TB checks=443 errors=0，6/6 变异体被杀，见 `../selfcheck.md`。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| PF1 | reset：异步，count/m_valid/s_ready/m_data/m_last 清零 | `count zero/m_valid low/s_ready low/output zero during reset` |
| PF2 | 空时 s_ready 高、m_valid 低、输出为 0 | `s_ready high when empty`、`m_valid low when empty`、`output zero when empty` |
| PF3 | 接受后下一周期队首可见（空 FIFO 写入延迟） | `single beat visible after accept`、`count one after single push`、`empty after single pop` |
| PF4 | 顺序与包边界：last 只在包尾 beat、逐 beat 保持 | `packet head first beat`、`packet third beat no last`、`packet last beat flagged`、`empty after packet drain` + 模型每周期队首核对 |
| PF5 | 反压下队首 data/last 稳定、写入不扰动队首 | `head stable under backpressure`、`head and count held under backpressure`、`drained after backpressure` |
| PF6 | 满（count=8）且无 pop 时 s_ready 低、不接受、不丢不覆盖 | `count eight when full`、`s_ready low when full no pop`、`full push attempt not accepted`（连试 2 周期） |
| PF7 | 被拒 beat 不入队（撤 valid 后排空不见 EE） | `full drain order preserved rejected beat absent` + 模型队列核对 |
| PF8 | 满时同周期 pop 接受新 beat、count 保持 8、队首推进 | `s_ready high at full with pop`、`count stays eight on full simultaneous`、`head advances on full simultaneous` |
| PF9 | count 增/减/保持（单推、单弹、同周期双传、空转） | 模型每周期 count 核对 + `count four after packet push` 等命名点 |
| PF10 | 指针回绕多轮填/排顺序不乱 | `wraparound round full/drained`（3 轮整深度）+ 模型核对 |
| PF11 | 随机 valid/ready 反压下不丢、不重、不断包边界 | 随机 300 周期模型核对（失败行 `model cycle`/`count after edge`）、`empty after random stream` |
| PF12 | 异步复位丢弃存量、立即回空、之后可用 | `three beats before async reset`、`async reset clears count/m_valid/s_ready/output`、`usable after async reset`、`empty at end` |

未覆盖（规格已声明未定义或不适用）：X/Z 输入；源端违反
valid 保持假设（valid 未接受先撤只测了满时被拒 beat 一例，
规格只定义“仅接受周期入队”）；包级原子性（规格明确无此
语义，未测整包到达前读出的时序细节，随机阶段实际覆盖了
边写边读）；DEPTH/DATA_WIDTH 非默认参数；综合时序/面积。
