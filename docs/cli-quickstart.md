# CLI 快速命令

仓库样例上的常用命令。公司真实项目的建索引、打包、记忆和任务流程见 [usage-guide.md](usage-guide.md)。MCP 工具说明见 [mcp.md](mcp.md)。

所有命令在仓库根目录执行，并带 `PYTHONPATH=src`。

## 依赖

- Python 3.12（CI 口径）。其余代码以标准库为主。
- HTML / HTM 规格导入需要 `beautifulsoup4`。
- 仿真与生成门禁需要 Verilator、Icarus Verilog、Yosys；cocotb 用例还需要本机 Python 能 `import cocotb`。
- 工具是否可用：`PYTHONPATH=src python3 -m ingest.cli --sim-doctor`。

离线环境提前把 wheel 和 apt 包装进内网，不要现场联网安装。

## 导入索引

验收语料用 [OpenTitan](https://github.com/lowRISC/opentitan) 的 I2C IP。自行克隆到 `data/opentitan/`，该目录不进本仓库。

```bash
PYTHONPATH=src python3 -m ingest.cli data/opentitan/hw/ip/i2c \
  --out data/index/i2c_chunks.jsonl \
  --query "target clock stretching" --k 8
```

HTML 样例写到单独索引，不要覆盖 `data/index/i2c_chunks.jsonl`。编码和目录页规则见 [html-ingest.md](html-ingest.md)。

```bash
PYTHONPATH=src python3 -m ingest.cli data/samples/html \
  --out data/index/html_sample_chunks.jsonl \
  --query "A target pauses a transaction by holding SCL low." --k 8
```

## 按预算打包

默认 `lookup` 32K。`locate` 64K。`debug` 128K，须显式 `--tier debug`。分档、日志桶、计账和任务状态见 [usage-guide.md](usage-guide.md) 与 [budget-tiers-design.md](budget-tiers-design.md)。

```bash
PYTHONPATH=src python3 -m ingest.cli \
  --pack data/index/i2c_chunks.jsonl \
  --query "target clock stretching" \
  --budget 32000
```

`data/memory/verif_memory.jsonl` 存在时，打包会自动填记忆桶。`--memory PATH` 指定文件，`--no-memory` 跳过。`--pack-out packed.json` 写出带全文的结果。首包漏切片时加 `--stepwise`，说明见 [pack-recall.md](pack-recall.md)。

## 验证记忆

只保存带引用的文本：`conclusion`、`failing_case`、`tool_result`。原始波形（FSDB / VPD / VCD 等）拒绝写入。

```bash
PYTHONPATH=src python3 -m ingest.cli --memory-write \
  --memory-type conclusion \
  --title "Target stretches SCL in three documented cases" \
  --text "A target pauses a transaction by holding SCL low. ..." \
  --path doc/theory_of_operation.md \
  --start-line 185 --end-line 191 \
  --tags "target,clock-stretching" \
  --symbols "SCL,acq_stretch"

PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file data/memory/samples/sim/i2c_target_stretch_timeout.log \
  --memory data/memory/samples/c1_fixture_memory.jsonl

PYTHONPATH=src python3 -m ingest.cli --memory-search --query "target clock stretching" --k 8
PYTHONPATH=src python3 -m ingest.cli --memory-list
PYTHONPATH=src python3 -m ingest.cli --memory-seed-samples
```

日志解析、打包召回和格式假设见 [log-ingest.md](log-ingest.md)。`--memory-seed-samples` 写入的是 OpenTitan 样例条目，真实项目不要跑。

## MCP 与冒烟

```bash
./scripts/verif-mcp
# 或：PYTHONPATH=src python3 -m verif_mcp

PYTHONPATH=src python3 -m verif_mcp.smoke
```

Claude Code 用仓库根目录 `.mcp.json`。DeepSeek Harness 走 NDJSON 桥，见 [dsh-deploy.md](dsh-deploy.md)。Harness 侧模型指向本地 Qwen：

```bash
export QWEN_BASE_URL=http://127.0.0.1:8000/v1
export QWEN_MODEL=qwen4-35b-A3B
```

冒烟不启动 harness，也不调用模型。

## 仿真与题集

```bash
PYTHONPATH=src python3 -m ingest.cli --sim-doctor
PYTHONPATH=src python3 -m ingest.cli --sim-run --case counter --test icarus_smoke
PYTHONPATH=src python3 -m simrun.questions --validate
```

细则见 [simrun.md](simrun.md)、[questions/README.md](../questions/README.md)。

## 设计生成（B1）

```bash
PYTHONPATH=src python3 -m ingest.cli --gen-spec-check --spec-id counter_v1
PYTHONPATH=src python3 -m ingest.cli --gen-gate --spec-id counter_v1
PYTHONPATH=src python3 -m ingest.cli --gen-gate --spec-id counter_v1 \
  --verdict-source gold_tb --verdict-tb-id counter_gold_tb
```

无判定来源时，门禁结果最多是 `static_pass`，不算通过。生成 TB 不能注册为判定。契约见 [design-gen-design.md](design-gen-design.md)。
