# 打包缺口与记忆召回（B1 / B2）

本文记录线 B 的两项质量债：让一期漏掉的 testplan / ToO / vseq 更容易进入默认 20K 检索桶（B1），以及记忆检索的简单词干和 Controller NACK 记忆项（B2）。预算规则不变：默认 32K 输入（约 20K 检索 / 6K 记忆 / 6K 说明），上限 64K，8K 输出预留。不会靠抬高默认预算来“填缺口”。每条打包结果仍带 path:start-end 引用。离线运行时模型现为 `qwen4-35b-A3B`，官方上下文 1M token；这 1M 不改变上述默认或上限。下文的前后对比数字是当时的打包测量，不是 `qwen3.8-27b` 或新模型的作答记录。

操作说明与 C1 日志导入、以及样例日志上的失败分类和同类失败召回（C2 预备，不是 C2）见 [log-ingest.md](log-ingest.md)。验收口径仍以 [offline-deploy.md](offline-deploy.md) 为准。一次 20K 包不够时，用下面的分步取证再取一包，不要抬默认预算，也不要把无关切片硬塞进首包。

## 重新导入索引（B1 切块变更后需要）

testplan 改为按 testpoint / covergroup 名称切块，markdown 不再生成“只剩标题”的父节。若本地有 OpenTitan I2C 树：

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli data/opentitan/hw/ip/i2c \
  --out data/index/i2c_chunks.jsonl
```

## 重跑一期三题打包

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "target clock stretching" --budget 32000

PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "cio_scl_i controller FSM" --budget 32000

PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "controller NACK handling" --budget 32000
```

## 分步取证（一次 20K 包不够时）

词面匹配弱的切片（查询和正文几乎没有共同词）不会、也不应该被硬塞进原查询的首个 20K 包。分步取证保持首包不变，从首包里已经带引用的材料（以及可选的记忆命中）抽出跟进查询，再按同样的每包预算打包。后一包与首包去重，并留下取证轨迹（第 1 步查询和引用，第 2 步及之后的查询和引用）。

跟进查询只使用首包证据里实际出现的词，例如交叉引用的寄存器名（`TIMEOUT_CTRL`、`CONTROLLER_HALT`）、首包标题里的新词（`TIMING0`）、以及规格正文里反复出现的短语（`stretch timeout`）。不会去改写原查询、抬检索预算，或把官方 1M 窗口填满。1M 不改变锁定的 32K 默认和 64K 上限。跟进包一次只送一个，绝不拼接。每一包、每一条仍然带 path:line（或 path:start-end）引用。

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "cio_scl_i controller FSM" --budget 32000 --stepwise

PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "controller NACK handling" --budget 32000 --stepwise
```

`--max-followups` 默认 8，表示首包之后最多再跑 8 次跟进打包。`--pack-out trail.json` 会写出完整轨迹。本地 MCP 工具 `pack_context_stepwise` 做同一件事。跟进包按步分次交给模型，不要把多个跟进包拼成一个更大的上下文窗口。下面「仍然缺失」指的是**原查询的首个 20K 包**；这些缺口改为在跟进步骤中可达，见各节末尾。

## 前后对比（默认 20K 检索桶）

对照 [acceptance-i2c.md](acceptance-i2c.md) 中的一期打包缺口。After 数字来自本次对重建索引的实际打包，预算仍为 32K / 20K / 6K / 6K。

### 任务 1：`target clock stretching`

| | Before | After |
| --- | --- | --- |
| 检索 | 19985 / 20000（未用 15），34 条，dropped 94 | 19981 / 20000（未用 19），39 条，dropped 89 |
| 构成 | spec 12 / rtl 12 / testbench 10 | spec 15 / 4366，rtl 12 / 7949，testbench 12 / 7666 |

**现已进入 20K 包（原先缺失）：**

- ToO「Target Module Stretch Timeout」`doc/theory_of_operation.md:352-355`
- ToO「Bus Timeout or Stretch Timeout」`doc/theory_of_operation.md:315-334`
- `i2c_host_stretch_timeout_vseq` 正文（`:1-84` 与 `:71-99`）
- `i2c_target_stretch_vseq` 正文
- 具名 testplan：`host_mode_clock_stretching`（`data/i2c_testplan.hjson:526-551`，对应测试 `i2c_host_stretch_timeout`），以及 `target_clock_stretch`

原先进包的是被 3500 字符硬切、标题为 `i2c_testplan (7)` 的混合切片（`:500-574`），现在是完整的具名 testpoint。

### 任务 2：`cio_scl_i controller FSM`

| | Before | After |
| --- | --- | --- |
| 检索 | 19982 / 20000（未用 18），32 条 | 20000 / 20000（未用 0），37 条 |

仍能打进顶层 `rtl/i2c.sv`、`i2c_controller_fsm`（含拉伸检测 `:128-208`）、ToO「FSM control of SCL and SDA」、`dv/tb/tb.sv` 与 `i2c_bind.sv`。

**仍然缺失（不是假装已修好）：**

- `i2c_host_stretch_timeout` vseq 正文：本查询词是 `cio_scl_i` / `controller` / `FSM`，该 sequence 主要写 stretch timeout，词面匹配弱。它已能进入任务 1 的包。若要在本查询下也进 20K，需要查询带上 stretch timeout，或给检索桶更大预算，或单独指定 chunk。
- Programmer's Guide「Timing Parameter Tuning Algorithm」：查询不含 timing，仍排不进 20K。
- `TIMEOUT_CTRL` 寄存器字段块仍未作为独立块进本包（中断章节里对 `TIMEOUT_CTRL.VAL` 的交叉引用还在）。

这些条目现在通过分步取证进入**后一包**，而不是被塞进本查询的首个 20K 包。首包中断章节已经写出 `TIMEOUT_CTRL` 和 “stretch timeout”，并且打包了 `TIMING0` 寄存器块；跟进查询据此检索 `i2c_host_stretch_timeout_vseq` 正文、Programmer's Guide「Timing Parameter Tuning Algorithm」，以及 `doc/registers.md` 上独立的 `TIMEOUT_CTRL` 字段块。

### 任务 3：`controller NACK handling`

| | Before | After |
| --- | --- | --- |
| 检索 | 19959 / 20000（未用 41），32 条 | 19960 / 20000（未用 40），33 条 |

**现已进入 20K 包（原先缺失或切错）：**

- 具名 testplan `host_mode_halt_on_nak`（`data/i2c_testplan.hjson:612-651`，测试 `i2c_host_may_nack`）。原先进包的是目标仲裁丢失切片 `i2c_testplan (13)` `:866-925`，不是 Host halt-on-NACK。
- 不再打包 Programmer's Guide「Controller Module Operations」的纯标题行（`doc/programmers_guide.md:115-115`）。

ToO「Controller NACK Handling」`:88-110`、`i2c_host_may_nack_vseq`、`HOST_NACK_HANDLER_TIMEOUT` CSR 仍在包内。

**仍然缺失（首包）：** Programmer's Guide 的「Writing n bytes」/「Reading n bytes」操作步骤（`:116-127`、`:129-145`）。这两节写的是 `CONTROLLER_HALT` / `CONTROLLER_EVENTS` 处理，正文几乎不出现 NACK，因此在本查询下仍让位于 NACK 专节。不要靠改写原查询、抬预算或硬塞进首包来补。

这两节现在通过分步取证进入**后一包**：首包 ToO「Controller NACK Handling」等处已经多次出现 `controller_halt` / `INTR_STATE.CONTROLLER_HALT`，跟进查询据此取到 `doc/programmers_guide.md:116-127` 与 `:129-145`。

## 记忆词干与 NACK 结论（B2）

记忆检索（以及打包记忆桶，因其走同一套 `MemoryStore.search`）会对词做简单词干和下划线拆分，因此 `stretch` / `stretching` 可以互相命中。

写入第 3 题的 **Controller NACK 结论**（只依据 `doc/theory_of_operation.md:88-110`，不是实验室确认结果，也不是 stretch-timeout 样例日志）。请写到单独的 fixture 文件，不要覆盖 `data/memory/verif_memory.jsonl`，除非你有意追加这一条：

```bash
cd /path/to/verif-assistant
MEM=data/memory/samples/nack_fixture_memory.jsonl
rm -f "$MEM"
PYTHONPATH=src python3 -m ingest.cli --memory-seed-nack --memory "$MEM"

PYTHONPATH=src python3 -m ingest.cli --memory-search \
  --query "controller NACK handling" --k 8 --memory "$MEM"

PYTHONPATH=src python3 -m ingest.cli --pack data/index/i2c_chunks.jsonl \
  --query "controller NACK handling" --budget 32000 \
  --memory "$MEM"
```

打包记忆桶中应出现 `Controller halt-on-NACK and software recovery (doc/theory_of_operation.md:88-110)`。`--memory-seed-samples` 也会带上这一条。不要把 stretch-timeout 样例日志当成 Controller NACK 失败单。

## 测试

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m unittest tests.test_pack_gaps tests.test_stem_and_nack tests.test_stepwise_pack tests.test_log_ingest -v
```
