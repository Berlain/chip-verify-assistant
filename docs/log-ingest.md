# 日志导入（C1）

用已导出的 **文本** 日志写入验证记忆，并在下一次 `pack_context` 中按路径和行号引用召回。不在助手侧安装或调用 VCS / Verdi，也不接收原始波形（FSDB / VPD / VCD 等）。

C1 的验收口径：用仓库里的样例日志写入记忆后，针对该失败再打包，必须能召回带路径和行号引用的日志条目，不能只做到解析入库。

## 摄入一条日志

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log   --from-file path/to/compile_or_sim.log   --memory data/memory/samples/c1_fixture_memory.jsonl
```

`--log-kind` 可取 `auto`（默认）、`vcs_compile`、`vcs_sim`、`verdi_text`。文件头含 `SAMPLE FIXTURE` 的样例会自动标成 sample，也可用 `--sample` 显式标记；这类条目不是已确认失败。默认存储 `data/memory/verif_memory.jsonl` 不会被本说明里的命令改写：请用 `--memory` 指向单独的 fixture 文件。

MCP 工具 `memory_ingest_log` 做同一件事（参数 `from_file`、`log_kind`、`sample`）。原有的 `memory_write` 行为不变。

## 摄入三份仓库样例并验证打包召回

下面命令写入 `data/memory/samples/c1_fixture_memory.jsonl`（已列入 .gitignore），不修改 `data/memory/verif_memory.jsonl`。

```bash
cd /path/to/verif-assistant
MEM=data/memory/samples/c1_fixture_memory.jsonl
rm -f "$MEM"

PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log   --from-file data/memory/samples/compile/vcs_compile_i2c.log   --memory "$MEM"

PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log   --from-file data/memory/samples/sim/i2c_target_stretch_timeout.log   --memory "$MEM"

PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log   --from-file data/memory/samples/verdi/i2c_stretch_timeout.failure.txt   --memory "$MEM"

PYTHONPATH=src python3 -m ingest.cli --memory-search   --query "i2c_target_stretch_timeout" --k 8   --memory "$MEM"

PYTHONPATH=src python3 -m ingest.cli   --pack data/index/i2c_chunks.jsonl   --query "i2c_target_stretch_timeout"   --memory "$MEM"   --pack-out notes/acceptance-packs/c1-pack-recall.json
```

打包输出里的 `packed memory items` 必须包含仿真日志和 Verdi 文本（或从 Verdi 抽出的 `rtl/i2c_controller_fsm.sv:160-181`），且每条都带 `path:start-end` 引用。编译样例没有失败测试名，可用查询 `i2c_controller_fsm compile` 做检索确认。

自动化测试（同样覆盖打包召回和 `.fsdb` 拒绝）：

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m unittest tests.test_log_ingest -v
```

## C2 需要再校准的格式假设

当前解析器按这三份 **样例** 文本编写，真实脱敏日志到达后应在不改写入路径的前提下扩展 `src/ingest/logs.py` 中的格式类：

- **VCS compile**：识别 `Chronologic VCS compiler`、`Compiling module NAME (path)`、`Compile successful. N errors, M warning(s)`。样例没有 `file:line`，因此引用指向日志文件自身的行号范围。真实 VCS 常见的 `Error-[CODE]`、`"file.sv", line N` 已留有钩子，但未用真实日志验证。
- **VCS sim**：识别 `Chronologic VCS simulator`、`+UVM_TESTNAME=`、`UVM_ERROR` / `UVM_FATAL`、`Test NAME FAILED`。样例错误行没有源文件行号，因此引用指向日志中的错误行范围。真实 UVM 可能带 `file.sv(123)`，解析器会在出现时收成 source citation，同样未经真实日志验证。
- **Verdi 文本**：识别 `Failure:`、`Time:`、`Related signals:`、`Message:`、`Source window: path ... lines A-B`。样例会额外写入一条指向 `rtl/i2c_controller_fsm.sv:160-181` 的 `tool_result`。公司环境里的 Verdi 导出模板可能不同，C2 再补。
- 无法识别的格式会报错并要求 `--log-kind` 或扩展解析器，不会悄悄当成任意文本入库。
