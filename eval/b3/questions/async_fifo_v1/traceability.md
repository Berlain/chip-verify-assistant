# 追踪矩阵：async_fifo_v1 规格语义项 ↔ 金 TB 检查点

金 TB 检查数 93，errors=0；变异体 6/6 被杀，见 `../selfcheck.md`。
检查点名即金 TB 中 `chk` 的标签，可直接 grep。双时钟异步激励
（wr 10 ns / rd 14 ns，无相位关系），只断言行为区可判定项：
顺序、数据完整、不假空、标志滞后有界；不断言标志精确周期。

## 行为区（可由仿真判定）

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| AS1 | reset：双域异步复位，full=0、empty=1、数据丢弃、释放后可用 | `not full in reset`、`empty in reset`、`async reset clears full immediately`、`async reset sets empty immediately`、`usable after async reset` |
| AS2 | 数据顺序与完整：单字节、填满排空、并发流 32 字节跨指针回绕不丢不重不乱 | `single byte read back`、`fill drain order, rejected byte absent`、`concurrent stream order and integrity`（32 次逐字节检查） |
| AS3 | 不假空：empty 低时必有数据可读；写后 empty 在 3 个 rd 边沿内解除（只查上界） | `data becomes available (not false-empty)`、`empty deassertion lag within 3 rd edges` |
| AS4 | 不假满丢数据：满后写尝试被拒且不扰动已存数据；读后 full 在 3 个 wr 边沿内解除（只查上界） | `full after 8 writes`、`still full after rejected write`、`full deassertion lag within 3 wr edges`、`tail byte after full deassert` |
| AS5 | 空读尝试被拒且不扰动后续数据；排空后 empty 置位 | `still empty after empty read attempt`、`data intact after empty read attempt`、`empty asserts after draining last byte` |
| AS6 | FWFT：empty 低时 rd_data 呈现最旧字节，接受读消费之 | 每个 `rd_cycle_chk` 在 pop 边沿前检查队头数据 |

## 约束区（不可由仿真判定，须结构/形式检查）

以下规格声明的是结构要求，功能仿真无法判定，评测时应以代码
结构检查或形式/CDC 工具核验，不得以金 TB 通过与否代替：

- 指针以格雷码形式跨域（行为上格雷码错误可被 m1 杀死，但
  「用了格雷码」本身不可由黑盒仿真证明）；
- 每方向两级同步器（同步器级数、亚稳态 MTBF 不可仿真判定；
  TB 只验证其可观测后果：标志滞后 ≤3 边沿且方向安全）；
- 除指针同步外无其他控制状态跨域、无组合逻辑跨域路径；
- 两时钟无相位/频率关系假设（TB 只用了 10/14 ns 一组配比，
  不能证明任意配比；极端配比与同频同相未覆盖）；
- DEPTH 为 2 的幂（参数约束，TB 只测 DEPTH=8）。

变异体对应（均选行为可杀者）：m1 格雷码编码错（AS2/AS3）、
m2 满比较不反转高位（AS4）、m3 空提前一格置位（AS3/AS5）、
m4 读指针双步进（AS2）、m5 写地址差一（AS2）、
m6 满时仍接受写覆盖（AS4）。m2 在并发段会因满/空互锁被
TB 有界等待截断，checks 数少于金 TB 但 errors>0。

未覆盖：单域复位（规格未定义）；复位释放与两时钟的相对时序
组合；写/读时钟极端频率比（如 10:1）与同频不同相；empty 时
rd_data 值（规格未定义）；X/Z 输入；综合时序/CDC 形式验证。
