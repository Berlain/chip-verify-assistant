# 追踪矩阵：spi_master_v1 规格语义项 ↔ 金 TB 检查点

检查点名即金 TB 中 `$display` 的标签（带场景前缀，如
`div0 busy after accept`），可直接 grep。金 TB 以 mode-0 slave
模型扮演对端：CS 下降沿送 MISO bit7、SCK 下降沿推进、上升沿
捕获 MOSI，并记录 SCK 边沿时刻。金 TB checks=155 errors=0，
6/6 变异体被杀，见 `../selfcheck.md`。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| SP1 | reset：异步低有效，busy/done/sck/mosi/rx 清零、cs 高 | `not busy/done low/cs high/sck low/mosi low/rx zero after reset`、`idle after reset release` |
| SP2 | 接受边沿：busy 升、cs 降、sck 低、mosi=tx bit7 | `<场景> busy/cs low/sck low/mosi msb after accept` |
| SP3 | 分频：首个 SCK 上升沿在接受后 div+1 周期，每相位 div+1 周期（div=0/1/2/15） | `<场景> sck phase spacing`（边沿时刻逐个核对）、`<场景> transfer duration cycles`（=17*(div+1)） |
| SP4 | 每传输恰 8 个 SCK 上升沿 + 8 个下降沿 | `<场景> eight sck rising/falling edges` |
| SP5 | MOSI MSB 先行、下降沿换位 | `<场景> mosi byte msb first`（slave 上升沿捕获，非回文图样 A6/59/96/81/C9） |
| SP6 | MISO 在 SCK 上升沿采样、MSB 先行拼字节 | `<场景> rx byte`（3C/C3/5A/FF/00/7E/36） |
| SP7 | busy 全程保持；done 恰一周期脉冲、宽度一周期、只脉冲一次 | `<场景> busy held during transfer`、`done is one cycle pulse`、`exactly one done pulse`、`done pulse width` |
| SP8 | 完成时 busy 低、cs 高、sck 低、rx 有效且保持、mosi 保持末位 | `<场景> busy low/cs high/sck low at done`、`rx holds after done`、`mosi holds last bit` |
| SP9 | busy 期间 start 忽略不排队；tx/div 中途改变无影响 | `start while busy ignored …` 全套检查（中途扰动 tx 取反、div=7 并脉冲 start，时长/数据/边沿数不变） |
| SP10 | 背靠背传输（done 后下一周期接受） | `back to back zeros/ones …` 全套检查 |
| SP11 | 异步复位中途中止：立即回空闲、无 done、之后可用 | `mid transfer before async reset`、`async reset clears busy/raises cs/clears sck/clears done/clears mosi/clears rx`（negedge 断言、边沿前检查）、`aborted transfer gives no done`、`transfer after async reset …` |

未覆盖（规格已声明未定义或不适用）：X/Z 输入；start 在 done
周期内保持高、于 busy 变低后首边沿再触发（只测了 done 后显式
新 start）；div 全部 16 个取值（测了 0/1/2/3/15）；mode 1/2/3
（规格只定义 mode 0）；多 slave/CS 仲裁；综合时序/面积。
