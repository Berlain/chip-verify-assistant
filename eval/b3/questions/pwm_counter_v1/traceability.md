# pwm_counter_v1 追踪矩阵：规格语义项 ↔ 金 TB 检查点

检查点名即金 TB 中 `$display` 标签，可直接 grep。每检查点
同时核 pwm_o 与 period_done_o。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| PW1 | reset：异步，pwm/done 立即为 0、周期作废；释放后 enable 高才起周期 | `outputs after reset`、`async reset forces outputs low`（negedge 断言、边沿前检查）、`period starts after reset release`、`post reset duty second/third cycle`、`post reset duty elapsed` |
| PW2 | 基本波形：周期恰 period_i 拍，前 duty_i 拍高、其余低，重复 | `period start high`、`duty second cycle high`、`duty elapsed low`、`period last cycle low`（4/2） |
| PW3 | period_done 在完成边沿恰一拍脉冲，该边沿同时是下一周期首拍 | `done pulse starts next period`、`done pulse lasts one cycle`、`new period length six done` |
| PW4 | period/duty 在周期起始锁存；周期中改配置不影响当前周期、下一周期生效 | `config change not live low`、`old period completes on old length`、`new config latched at period start`、`new duty one cycle only`、`new period last cycle`（4/2→6/1）、`period one duty zero latched` |
| PW5 | enable 低：pwm 低、无周期；周期中禁用作废且无 done；再使能从头开始（不续跑） | `idle while disabled`、`disable forces pwm low no done`、`stays idle while disabled`、`fresh start after re-enable`、`fresh duty second cycle`、`disable at phase one`、`re-enable restarts not resumes`、`restarted duty second cycle/elapsed`、`final disable idle` |
| PW6 | enable 在完成边沿为低：抑制 done 脉冲 | `disable on completing edge no done`、`fresh start after suppressed done` |
| PW7 | duty=0：pwm 全低，done 仍每周期脉冲 | `duty zero start/mid/last low`、`duty zero done pulses`、`duty zero done one cycle` |
| PW8 | duty≥period：pwm 持续高（含跨周期边界），done 仍脉冲 | `over duty start/mid/last high`（3/5）、`over duty done high across boundary`、`over duty stays high`、`full duty start/last high`（2/2）、`full duty done pulses` |
| PW9 | period=1：每拍完成、done 每拍脉冲，pwm 随 duty 是否为 0 | `period one start`、`period one done every cycle`、`period one done again`、`period one duty zero latched`、`period one duty zero done again` |
| PW10 | period=0 不起周期、无 done；enable 高时 period 变非零即在该边沿起周期 | `period zero idle`、`period zero no done`、`nonzero period starts while enabled`、`started period second cycle`、`started period done` |
| PW11 | 完成时下一配置 period=0：done 仍脉冲，随后空闲至非零 | `old period finishes despite zero config`、`done pulses then period zero idle`、`idle after period zero`、`restart from period zero idle`、`restarted duty elapsed` |

未覆盖（规格已声明未定义或不适用）：X/Z 输入；
period/duty 取最大值 255 的完整周期（只测了 0/1/2/3/4/6 与
duty 0/1/2/3/5）；enable 在周期起始边沿同拍改配置的组合
（由 PW4/PW10 的锁存语义间接约束）；综合时序/面积。
