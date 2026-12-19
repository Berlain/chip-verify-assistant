# 追踪矩阵：arbiter_fifo_v1 规格语义项 ↔ 金 TB 检查点

金 TB 检查数 174，errors=0；变异体 6/6 被杀，见 `../selfcheck.md`。
检查点名即金 TB 中 `chk` 的标签，可直接 grep。

| # | 规格语义项 | 金 TB 检查点 |
|---|---|---|
| AF1 | reset：异步，grant=0（即使有请求）、count=0、empty=1、条目丢弃、复位后请求者 0 优先 | `grant zero in reset`、`empty in reset`、`async reset clears count immediately`、`req0 priority after async reset` |
| AF2 | 双请求轮询公平：严格交替、复位后先 0 | `dual grant 0 first after reset`、`dual grant alternates to 1/0`、`wrap fairness grant *`（指针回绕后 6 连 grant） |
| AF3 | 单请求 work-conserving、同周期 grant、可连续重复 | `only req1 granted`、`only req1 granted again`、`only req0 granted` |
| AF4 | grant 只给请求者、至多一个 | `grant only to requester`（每次 grant_cycle 附带）、`no grant without request` |
| AF5 | FIFO 顺序与源标签、FWFT 队头呈现、count/empty/full 电平 | `head is first accepted entry`、`drain A0 src0/B1 src1/...`、`count 4 after 4 grants`、`full at depth 8`、`src zero while empty` |
| AF6 | 同时 pop+grant：count 不变、新条目入队尾 | `count holds on simultaneous pop+grant`、`simultaneous entry at tail` |
| AF7 | 满时仲裁暂停：grant=0、请求不丢不重排、队头不被覆盖；pop 同周期释放空间时被保持的优先请求先 grant、count 保持 8 | `no grant while full`、`still no grant while full`、`head not overwritten while full`、`held priority request granted when pop frees space`、`count stays 8 on full pop+grant`、`held request entry at tail, not lost` |
| AF8 | 空 pop 无效且不扰动后续条目 | `no valid while empty pop`、`empty pop keeps count zero`、`entry intact after empty pop` |

变异体对应：m1 固定优先级（AF2）、m2 满时仍 grant（AF7）、
m3 读指针双步进（AF5）、m4 同时读写 count 误增（AF6/AF7）、
m5 空 pop 推进读指针（AF8）、m6 源标签反转（AF5）。

未覆盖：请求者在 grant 前撤回请求再重发（规格要求保持到 grant，
撤回行为未定义）；data 在未 grant 时变化的无关性（只由采样语义
间接约束）；满速连续双请求长流（以逐周期 grant 检查代替，
含回绕段）；X/Z 输入；综合时序/面积。
