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

## 失败分类与同类失败召回（C2 预备，不是 C2）

摄入文本日志时，会从解析结果生成稳定的失败类别和指纹，并写在记忆条目的 `extras.failure_class` / `failure_fingerprint` 上，供后续按类别召回，而不只靠词面重叠。指纹由测试名、事件 id（如 `STRETCH_TIMEOUT`、`NACK`、`Error-[CODE]` 的 CODE）和归一化类别（如 `stretch-timeout`、`nack`、`compile-error`）组成，**不**把工具种类（VCS sim 对 Verdi 文本）当作区分条件，这样同一失败的仿真日志和 Verdi 导出可以互相召回。样例日志仍标记为 sample，不是已确认失败。

这是在仓库样例（以及一份标明 synthetic 的公开格式钩子）上做的 C2 预备，**不能代替**在研发网现场用真实公司日志做 C2 校准。真实日志正文无法从公司内网带出，不要把日志拷到外网或助手侧电脑；现场步骤见 [offline-deploy.md](offline-deploy.md) 第 4.3 节。

```bash
cd /path/to/verif-assistant
MEM=data/memory/samples/c2_prep_fixture_memory.jsonl
rm -f "$MEM"

PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file data/memory/samples/compile/vcs_compile_i2c.log --memory "$MEM"
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file data/memory/samples/sim/i2c_target_stretch_timeout.log --memory "$MEM"
PYTHONPATH=src python3 -m ingest.cli --memory-ingest-log \
  --from-file data/memory/samples/verdi/i2c_stretch_timeout.failure.txt --memory "$MEM"

# 用新日志或查询，按类别/指纹召回既往失败（每条仍带 path:line）
PYTHONPATH=src python3 -m ingest.cli --memory-similar \
  --from-file data/memory/samples/sim/i2c_target_stretch_timeout.log \
  --memory "$MEM"

PYTHONPATH=src python3 -m ingest.cli --memory-similar \
  --query "i2c_target_stretch_timeout" --memory "$MEM"
```

在现有样例上的预期：仿真日志与 Verdi 的 stretch-timeout 导出应能互相作为同类失败召回；编译样例不应成为该失败的首选同类命中。`pack_context` / 分步打包的记忆桶会并入达到阈值的同类命中，默认 20K 检索 / 32K 输入 / 64K 上限预算不变，也不会把无关的编译条目硬塞进去。

MCP 工具 `memory_search_similar` 做同一件事（参数 `query`、`from_file`、`log_kind`、`k`）。

另有一份标明 synthetic 的公开格式钩子 `data/memory/samples/compile/vcs_compile_error_code.synthetic.log`，用于练习真实 VCS 常见的 `Error-[CODE]` 和 `"file.sv", line N` 解析钩子。它同样不是 C2，也不能当作真实公司日志。

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m unittest tests.test_log_ingest tests.test_failure_class -v
```

## C2 需要再校准的格式假设

当前解析器按这三份 **样例** 文本编写。C2 须在研发网对着真实日志校准（日志正文不离开内网），在不改写入路径的前提下扩展 `src/ingest/logs.py` 中的格式类：

- **VCS compile**：识别 `Chronologic VCS compiler`、`Compiling module NAME (path)`、`Compile successful. N errors, M warning(s)`。样例没有 `file:line`，因此引用指向日志文件自身的行号范围。真实 VCS 常见的 `Error-[CODE]`、`"file.sv", line N` 已留有钩子，并用一份标明 synthetic 的公开格式样例练过，但仍未用真实日志验证，不能算 C2 完成。
- **VCS sim**：识别 `Chronologic VCS simulator`、`+UVM_TESTNAME=`、`UVM_ERROR` / `UVM_FATAL`、`Test NAME FAILED`。样例错误行没有源文件行号，因此引用指向日志中的错误行范围。真实 UVM 可能带 `file.sv(123)`，解析器会在出现时收成 source citation，同样未经真实日志验证。
- **Verdi 文本**：识别 `Failure:`、`Time:`、`Related signals:`、`Message:`、`Source window: path ... lines A-B`。样例会额外写入一条指向 `rtl/i2c_controller_fsm.sv:160-181` 的 `tool_result`。公司环境里的 Verdi 导出模板可能不同，C2 再补。
- 无法识别的格式会报错并要求 `--log-kind` 或扩展解析器，不会悄悄当成任意文本入库。

现场若钩子不匹配，只把需要改的钩子类型带回（例如 `Error-[CODE]` 未命中、Verdi 模板字段名不同），不要把日志正文、内部测试名或信号细节发到外网或开发群。
