# 仿真运行器与注入 bug 题集

方向 A 的执行链摘要。设计依据见 [debug-loop-design.md](debug-loop-design.md)。MCP 参数与判定细节见 [mcp.md](mcp.md)。

## 仿真运行器（A1）

`sim_run`（MCP）和 `--sim-run`（CLI）只跑 `configs/regress.toml` 里注册的用例。调用方只能选 `case_id` / `test_id`。工具、top、源码、test 入口和 defines 全部来自注册表。未注册 id 直接拒绝。

每次运行把源码复制进 `data/simrun/`（不进版本管理），原树只读。超时杀进程组。日志有大小上限。工具缺失报 `tool_missing`，不改用别的工具。

判定防伪造：pass/fail 标记由 harness 注入的 wrapper 在 final 阶段带 per-run nonce 产生。源码预扫描拒绝标记串和白名单外 system task。退出码、scoreboard 文件、nonce 标记三方一致才判 pass，否则标 `error`。

testbench 约定：top 暴露 `integer simrun_checks` / `integer simrun_errors`，结束时 `$finish`。样例在 `examples/simrun/counter/`。

传 `task_id` 时先判任务级限停，再预扣单轮 sim 上限。超限或任务已停返回 `budget_exhausted`。sim 只写计数，不写轮次。

patch 栈（M5，`src/simrun/patchstack.py`）：每轮从干净基线加已接受 patch 重建。候选先校验重放，失败整轮丢弃，pass 后才入栈。

```bash
PYTHONPATH=src python3 -m ingest.cli --sim-doctor
PYTHONPATH=src python3 -m ingest.cli --sim-run --case counter --test icarus_smoke
```

`--sim-doctor` 应报告 Verilator、Icarus、cocotb 是否可用。本地改仿真相关代码前先确认三工具 available，并真跑相关用例。

opensim 原型的四条金测试已注册为 `i2c_lite` case，默认走 simrun。旧 `closed-loop` 已冻结。边界见 [opensim.md](opensim.md)。

## 注入 bug 题集（A2）

`questions/` 是自写小模块题集：`prog_counter` / `sync_fifo` / `uart`，共 18 题（L1/L2/L3 各 6）。每题对金 RTL 做单点变异。变异后 RTL 只在评测工作副本生成。

模型可见材料：规格短文、变异后 RTL 工作副本、testbench、按 `log_policy` 处理的日志。L2/L3 强制 sanitized。

`questions/manifest.toml` 与 `questions/mutations.toml` 是评测侧文件，不打包、不索引、不展示给被评测模型。

有效性门槛：金版必 pass，变异版必 fail，且两次失败签名一致。

```bash
PYTHONPATH=src python3 -m simrun.questions --validate
```

金版 smoke 已注册进 `configs/regress.toml`。加题方法见 [questions/README.md](../questions/README.md)。

云端曾用公开语料跑通过闭环评测链路。两轮都出现天花板效应，满分不能当成真实难度下的修复率。现场真实项目验证仍待做。历史 qwen3.8-27b 结果不得结转为本地 qwen4-35b-A3B 的通过。
