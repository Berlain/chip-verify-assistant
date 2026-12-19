# down_counter_v1 追踪矩阵：规格语义项 ↔ 金 TB 检查点

检查点名即金 TB 中 `$display` 标签，可直接 grep。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| DC1 | reset：异步低有效，count=0、zero_o=1、zero_flag/borrow 清零、相位重启 | `count/zero level/zero flag/borrow after reset`、`async reset clears count/zero level/zero flag/borrow`（negedge 断言、边沿前检查）、`decrement resumes after reset release` |
| DC2 | prescale=0 每使能周期 −1；en 低保持 | `count after 4 enabled cycles`、`count holds while disabled` |
| DC3 | prescale=p 时每 p+1 个使能周期递减一次，首个事件需完整间隔 | `zero held before prescaled event`、`prescaled borrow wrap`、`second prescaled decrement`（p=2） |
| DC4 | en 低期间相位保留，恢复后接续 | `phase held while disabled` + `prescaled borrow wrap`（禁用 3 拍后 1 拍即事件） |
| DC5 | load 同周期胜过 en；load 在 en 低时可用；load 后相位重启 | `load while disabled`、`load priority over enable`、`decrement resumes after load`、`no early decrement after reload`、`decrement after full interval post reload` |
| DC6 | zero_o 为 count==0 的电平，与 en/prescale 无关 | `zero level after reset`、`zero level low at nonzero count`、`zero level at zero`、`zero level drops after wrap`、`zero level after load zero` |
| DC7 | 递减落 0 置粘性 zero_flag；禁用/后续递减/borrow 期间保持；zero_clear 清除 | `zero flag before landing on zero`、`zero flag set on landing`、`zero flag sticky while disabled`、`zero flag sticky across borrow`、`zero flag after clear`、`zero flag set again` |
| DC8 | load 0 不置 zero_flag、不脉冲 borrow；load+clear 同周期清 flag | `load zero does not set zero flag`、`load zero does not pulse borrow`、`zero flag cleared by load plus clear` |
| DC9 | clear 同周期胜过落 0 置位 | `landing on zero under clear`、`clear wins over zero set` |
| DC10 | 0 处带 prescale 不提前回绕/borrow；事件时回绕 0→255 且 borrow 恰一拍脉冲 | `no borrow on landing on zero`、`borrow wrap to all ones`、`borrow pulses on wrap`、`borrow pulse lasts one cycle`、`no early borrow with prescale`、`borrow on prescaled event`、`borrow low after prescaled pulse`、`borrow pulse count`（全程恰 2 次） |
| DC11 | 回绕后继续递减（模 256） | `counting continues after wrap` |

未覆盖（规格已声明未定义或不适用）：X/Z 输入；prescale 中途
改变；prescale 取最大值 15 的完整间隔（只测了 0/2）；
load_data 在 load 低时的无关性（未显式检查）；
zero_clear 与 borrow 同周期（规格未声明其对 borrow 的影响，
borrow 为脉冲不受 clear 影响未显式检查）；综合时序/面积。
