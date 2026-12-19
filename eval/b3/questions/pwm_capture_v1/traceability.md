# 追踪矩阵：pwm_capture_v1 规格语义项 ↔ 金 TB 检查点

金 TB 检查数 104，errors=0；变异体 6/6 被杀，见 `../selfcheck.md`。
检查点名即金 TB 中 `chk` 的标签，可直接 grep。寄存器访问占一个
时钟周期且期间 pwm 保持电平，TB 波形记账包含这些周期。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| PW1 | reset：异步，ready/irq 拉低，CTRL/STATUS/PERIOD/HIGH 清零、LIMIT=0xFFFF | `reg_ready low in reset`、`CTRL/STATUS/PERIOD/HIGH/LIMIT reset value`、`async reset drops irq immediately`、`* default after async reset` |
| PW2 | 配置寄存器读写：LIMIT/CTRL 写后回读；只读寄存器写忽略；未映射地址读 0 写忽略；ready 恒高 | `LIMIT write readback`、`CTRL enable readback`、`PERIOD is read-only`、`STATUS is read-only`、`unmapped address reads zero`、`reg_ready high for write/read` |
| PW3 | 周期/高宽测量：高 4 低 6 → PERIOD 10 HIGH 4；背靠背连续测量更新 | `capturing before completion`、`period measured 10`、`high width measured 4`、`second period measured 10`、`second high width measured 6` |
| PW4 | done 粘性、capturing 状态位 | `done and capturing set`、`done retained, capturing cleared on disable` |
| PW5 | 禁用：不启动/不完成、结果与标志保留、capturing 清除；禁用期间波形无效 | `period/high retained while disabled`、`no capture while disabled`、`period unchanged while disabled` |
| PW6 | 高电平期间使能不误启动，须先低后高 | `no false start enabling while high`、`period 5 after enable-while-high` |
| PW7 | 溢出：达 LIMIT 无上升沿 → overflow 粘性、capturing 清除、结果保留；恰在 LIMIT 上升沿正常完成 PERIOD=LIMIT | `capturing before limit reached`、`overflow set at limit, capturing cleared`、`period/high retained after overflow`、`period equals LIMIT completes normally` |
| PW8 | 清标志：写 CTRL bit2 清 done/overflow、该位读 0；与完成同周期 clear 胜 | `clear-flags clears done`、`clear bit reads as zero`、`clear wins over same-edge completion`、`done/overflow cleared, capturing continues` |
| PW9 | irq：irq-enable 且 (done 或 overflow) 时高；关 irq-enable 时低 | `no irq while irq-enable off`、`irq asserted with irq-enable and done`、`irq asserted on overflow` |

变异体对应：m1 周期差一（PW3）、m2 高宽差一（PW3）、
m3 溢出永不置位（PW7）、m4 清标志忽略（PW8）、
m5 enable 忽略（PW5/PW6）、m6 irq-enable 忽略（PW9）。

未覆盖：LIMIT 写 0/1 按 2 处理的等效语义（规格已声明，TB 未测）；
LIMIT=0xFFFF 自然溢出的完整长周期（以 LIMIT=8 的等价路径代替）；
pwm 恒高/恒低长时（由溢出路径间接覆盖）；测量中途改 LIMIT
（规格未定义）；X/Z 输入；综合时序/面积。
