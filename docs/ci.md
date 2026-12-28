# CI 与本地验证

## CI

工作流：`.github/workflows/ci.yml`。push 到 `main` 和 pull request 时运行。

环境：

- Ubuntu latest，Python 3.12
- pip：`beautifulsoup4`、`cocotb`
- apt：`verilator`、`iverilog`、`yosys`、`build-essential`

步骤：

1. 跑 `tests/` 下全部单元测试模块（含 opensim、simrun、方向 B 的 `test_gen_*`）。
2. 跑 `python -m verif_mcp.smoke`。

当前测试模块：

- 打包与记忆：`test_acceptance_pack_dir`、`test_accounting`、`test_budget_config`、`test_budget_tiers`、`test_html_ingest`、`test_log_bucket`、`test_log_ingest`、`test_mcp_budget_tiers`、`test_pack_export`、`test_pack_gaps`、`test_stem_and_nack`、`test_stepwise_pack`、`test_task_state`
- 接线：`test_dsh_ndjson_bridge`、`test_failure_class`、`test_opencode_acp_adapter`
- 仿真与题集：`test_opensim`、`test_opensim_autotb_general`、`test_opensim_guards`、`test_opensim_loop`、`test_simrun`、`test_patchstack`、`test_question_set`
- 设计生成：`test_gen_pipeline`、`test_gen_loop`、`test_gen_strategy`、`test_gen_stepbudget`、`test_gen_evalset`、`test_gen_envelope`、`test_gen_case_ledger`、`test_gen_review`、`test_gen_debug_agent`、`test_gen_concurrency`、`test_gen_persistent_a0`、`test_gen_persistent_a1`、`test_gen_persistent_a2`、`test_gen_persistent_b`、`test_gen_persistent_c1`、`test_gen_persistent_c2`

当前共 39 个测试模块。

`tests.test_gen_pipeline` 的门禁用例在缺少 Yosys / Verilator / Icarus 时会 skip。CI 安装这些工具，避免把门禁链 skip 掉。MCP smoke 里的 `gen_gate` 在工具齐全时应得到 `static_pass`；工具缺失时 smoke 仍接受 `error`，所以本地缺 Yosys 时 smoke 可能仍显示通过，门禁链其实没跑。

OpenTitan 树不在仓库里。`test_pack_gaps` 里依赖该树的用例会 skip。

## 本地验证

提交前先在本机真跑相关测试。涉及仿真或生成门禁的改动，先确认工具可用，再真跑相关用例。

```bash
python3 -m pip install beautifulsoup4 cocotb
# Debian/Ubuntu:
# sudo apt-get install -y verilator iverilog yosys build-essential

PYTHONPATH=src python3 -m ingest.cli --sim-doctor
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m verif_mcp.smoke
```

`--sim-doctor` 应显示 verilator / icarus / cocotb 均为 available。生成门禁还需要 `yosys` 在 PATH 上。

完整模块列表与 CI 相同，也可按改动只跑相关模块，例如：

```bash
PYTHONPATH=src python3 -m unittest \
  tests.test_gen_pipeline tests.test_gen_loop \
  tests.test_gen_strategy tests.test_gen_stepbudget \
  tests.test_gen_evalset tests.test_gen_envelope \
  tests.test_gen_case_ledger tests.test_gen_review \
  tests.test_gen_debug_agent tests.test_gen_concurrency \
  tests.test_gen_persistent_a0 tests.test_gen_persistent_a1 \
  tests.test_gen_persistent_a2 tests.test_gen_persistent_b \
  tests.test_gen_persistent_c1 tests.test_gen_persistent_c2 -v
```

未在本地跑通的改动不要提交。CI 通过不能代替研发网上的离线验收。
