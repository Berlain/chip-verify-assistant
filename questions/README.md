# 注入 bug 题集（调试闭环 A2）

自写小模块题集，用于量化调试闭环（设计依据
`docs/debug-loop-design.md` 第 4 节）。先跑通链路，再上 OpenTitan
（条件见设计稿 4.4）。

## 结构与可见性边界

| 路径 | 谁可见 | 内容 |
|---|---|---|
| `questions/<module>/spec.md` | 模型 | 规格短文，进索引语料 |
| `questions/<module>/rtl/*.sv` | 模型（工作副本） | 金 RTL；评测时变异后复制进工作副本 |
| `questions/<module>/tb/*.sv` | 模型（只读） | 自检 testbench，判定确定性 |
| `questions/manifest.toml` | **仅评测侧** | 模块/题目注册：等级、`log_policy`、补丁白名单目录 |
| `questions/mutations.toml` | **仅评测侧** | 单点变异清单（find/replace） |

`manifest.toml` 与 `mutations.toml` 绝不打包进模型上下文、绝不进
索引语料、绝不展示给被评测模型。变异后 RTL 只在评测工作副本
生成，不提交进仓库。规格与 testbench 不得出现变异相关措辞，
加载器会拒绝泄漏词与变异 id。

## 当前题集（v1）

3 模块 × 6 题 = 18 题，L1/L2/L3 各 6 题：

- `prog_counter`：可编程分频/装载/溢出中断（~40 行 RTL）
- `sync_fifo`：深度 8 同步 FIFO，满/空/同时读写（~55 行）
- `uart`：8N1 收发，`CLKS_PER_BIT=8`（~140 行）

变异类型覆盖：差一、漏清标志、优先级、漏门控、漏复位、位宽
截断、握手、指针回绕、位序、状态输出、漏检查、提前 done。
难度分层：L1 单点显式（日志可 raw）；L2 需读规格推理、L3 症状
与根因跨周期（日志强制 `sanitized`：去行号/源路径/断言原文，
防日志通道泄题，审查 H7）。

## 有效性门槛

每题必须同时满足，否则作废（测的是 testbench 不是模型）：

1. 金 RTL 跑 testbench 全 pass；
2. 变异 RTL 跑 testbench fail；
3. 变异失败重复运行 2 次，失败签名一致（审查 H6）。

一键校验（需要 Icarus 或 Verilator 在 PATH）：

```bash
PYTHONPATH=src python3 -m simrun.questions --validate
PYTHONPATH=src python3 -m simrun.questions --validate --tool verilator
PYTHONPATH=src python3 -m simrun.questions   # 只做静态检查
```

工作副本与仿真目录落在 `data/questions-validate/`（不进版本
管理）。金版用例同时注册在 `configs/regress.toml`
（`prog_counter` / `sync_fifo` / `uart` 的 icarus/verilator
smoke），可经 MCP `sim_run` / CLI `--sim-run` 直接跑。

## 如何加题

1. 新模块：写 `spec.md`（只写行为契约，不写变异点）、金 RTL、
   自检 testbench（暴露 `integer simrun_checks` /
   `simrun_errors`，结束 `$finish`，带 watchdog；不得打印判定
   标记串）。在 `manifest.toml` 加 `[[modules]]`，`patch_dir`
   必须是 RTL 所在目录（补丁正向白名单，审查 H3）。
2. 新变异：在 `mutations.toml` 加一条单点 find/replace，
   `find` 必须在金 RTL 中恰好出现一次，`kind` 写变异类别。
3. 新题目：在 `manifest.toml` 加 `[[questions]]`，定等级与
   `log_policy`（L2/L3 必须 `sanitized`，加载器强制）。
4. 跑 `--validate` 全过再提交；新题的金版 smoke 如需进
   `sim_run`，另在 `configs/regress.toml` 注册。

评测协议（修复率/轮次/主张核查/两本账）是下一步 A4，本题集只
提供题目与有效性门槛，不产出基线结论。
