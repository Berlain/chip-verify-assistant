# 开源仿真原型（opensim）

这是一条**单独范围**的原型线，用来在本机 Verilator 上跑通四条工作流：自动写 testbench、跑回归、自动修 bug、从波形里摘文本。它**不是**：

- 线 A 的离线公司部署或 4.2 验收
- C2 的真实 VCS / Verdi 日志校准
- 研发网上 VCS / Verdi 的替代品
- 官方 OpenTitan I2C UVM / dvsim 能在 Icarus / Verilator 上跑的证明（那套环境这里跑不起来，也不作为本原型的验收标准）
- 在线 A 和线 C 打通之前，对公司侧自动写 TB / 回归 / 修 bug / 波形工作流立项的理由

DUT 是仓库里的合成小模块 `sim/rtl/i2c_lite_target.sv`（I2C-like 目标机，可被 Verilator 编译），不是 OpenTitan I2C，也不是公司 RTL。不要上传或编造公司 RTL。原始波形（VCD / FST / FSDB / VPD / WLF 等）不得进入验证记忆或模型；失败时只入库从波形抽出的短文本窗口。

默认打包预算仍是 32K / 20K。opensim 不会写入 `data/memory/verif_memory.jsonl`；失败日志如需入库，请用夹具文件，例如 `data/memory/samples/opensim_fixture_memory.jsonl`。

离线验收的本地模型现为 `qwen4-35b-A3B`，本机不运行它。闭环仍可以用云端 DashScope 上的 `qwen3.8-27b`（可用 `DASHSCOPE_MODEL` 覆盖）作为**历史**小模型替身，本机 Verilator 作为调试器的替身。这是已冻结的云端替身：默认模型 id 仍是当时实际调用的 `qwen3.8-27b`，不是新的离线目标。这些结果只作历史对照，不得结转为本地 `qwen4-35b-A3B` 的验收或 RTL 评测通过。RTL 评测要在新的本地模型上重跑。这**不是**离线本地 Qwen 验收，也**不是**与 VCS/Verdi 兼容的证明。只有进程环境里已经有 `DASHSCOPE_API_KEY` 时才会真正调云端；默认模型名见 `opensim.cli env`。测试和 `--no-llm` 走确定性路径，不依赖该 API。不要把密钥写进文件、文档、日志或对话。

## 安装

本机（Debian 13 / trixie）已用 apt 安装，未装 Icarus 或 GTKWave（VCD 由 Python 抽文本，不需要 GUI）：

```bash
sudo apt-get update
sudo apt-get install -y --no-install-recommends verilator build-essential
verilator --version    # Verilator 5.032 2025-01-01 rev (Debian 5.032-1+b2)
g++ --version          # g++ (Debian 14.2.0-19) 14.2.0
make --version         # GNU Make 4.4.1
```

`build-essential` 提供 `g++` 和 `make`，Verilator 把仿真编译成 C++ 时需要它们。

检查环境（只会说明密钥是否已配置，不会打印密钥）：

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m opensim.cli env
# 或：make -C sim env
```

## 四条工作流

一律在仓库根目录执行。构建产物在 `sim/work/`（已 gitignore）。

### 1. 编译并跑一条测试（可出 VCD）

```bash
PYTHONPATH=src python3 -m opensim.cli run --test test_addr_ack
PYTHONPATH=src python3 -m opensim.cli run --test test_addr_ack --trace
# 或：make -C sim run TEST=test_addr_ack TRACE=1
```

会写出文本仿真日志（`sim/work/out/tb_addr_ack/sim.log`）。加 `--trace` 时同时写出 `trace.vcd`，并在失败（或你再加 `--extract-wave`）时生成 `wave_extract.txt`。不要把 `.vcd` 送进记忆。

金测试列表：`test_addr_ack`、`test_nack_unknown_addr`、`test_clock_stretch`、`test_stretch_timeout`。

### 2. 自动写 testbench

```bash
PYTHONPATH=src python3 -m opensim.cli autotb --no-llm
```

确定性路径根据 DUT 端口填充 `sim/tb/templates/tb_smoke.sv.tpl`，生成可编译的地址 ACK 冒烟 TB 并真正跑一遍。只有同时给出 `--llm` 且环境里已有 `DASHSCOPE_API_KEY` 时才会尝试调用 DashScope。不要指望它给任意 RTL 或 UVM 写完整验证环境。

模型写 TB 会走多层防护，不只改提示词：

- 提示里给出短骨架：先声明 `clk` / `rst_n` 和 DUT 端口，再 `` `include "i2c_lite_bfm.svh" ``，最后才是激励；并写明 BFM 是文本插入、依赖外围模块里已声明的信号，禁止编造端口，也不提播种钩子。
- 生成后先做确定性整理：若 include 出现在 module 外、或出现在该头文件所引用的信号声明之前，就把它移到声明之后（必要时补上这些信号的 `logic` 声明）。所需标识符从被包含的头文件推导（`Assumes:` / `Requires:` 注释，或对 `posedge` / 赋值左端的保守推断），而不是写死 `clk` 或 `i2c_lite_bfm.svh`。
- 若仍然编译失败，把带引用的编译错误和原稿送回模型，只允许再修一轮。
- 都失败才回退到模板。方法名如实记录为 `llm`、`llm-normalized`、`llm-repaired`（或 `llm-repaired-normalized`）、`llm-compile-fail-fallback-template` 等。模板回退不会被记成模型或 normalize/repair 成功。

`tests/fixtures/opensim/autotb_live_*.sv` 保存了此前因 include 顺序而编译失败的实跑回复，单测要求整理后能编译并通过冒烟。

### 3. 回归

```bash
PYTHONPATH=src python3 -m opensim.cli regress
PYTHONPATH=src python3 -m opensim.cli regress --ingest-fails \
  --memory data/memory/samples/opensim_fixture_memory.jsonl
```

跑上面四条金测试，打印通过 / 失败摘要，并为每条测试保留文本日志。`--ingest-fails` 只把失败日志写入指定的夹具记忆（带路径和行号引用），拒绝默认 `verif_memory.jsonl`。

### 4. 自动修 bug（播种缺陷上的失败→通过）

```bash
PYTHONPATH=src python3 -m opensim.cli autofix --repair scripted
```

在 **DUT 的副本** 上把 `SEED_BUG_INVERT_ADDR` 置 1（目标机会对自己的地址回 NACK），跑 `test_addr_ack` 应失败，收集日志和可选的波形文本，再由脚本把该参数改回 0，重跑应通过。`--repair llm` 在密钥不可用或模型输出无法安全应用时，同样回退到这条脚本修补。

这只证明「已知播种缺陷上的失败→修补→通过」闭环，**不声称**能自动调试任意 RTL。

### 波形工作流

```bash
PYTHONPATH=src python3 -m opensim.cli run --test test_addr_ack --dut path/to/seeded_dut.sv --trace
PYTHONPATH=src python3 -m opensim.cli wave-extract \
  --vcd sim/work/out/tb_addr_ack/trace.vcd \
  --out sim/work/out/tb_addr_ack/wave_extract.txt
PYTHONPATH=src python3 -m opensim.cli ingest-wave-text \
  --from-file sim/work/out/tb_addr_ack/wave_extract.txt \
  --memory data/memory/samples/opensim_fixture_memory.jsonl
```

对 `.vcd` / `.fst` / `.fsdb` 等原始波形调用 `ingest-wave-text` 或原有的 `memory_ingest_log` / `memory_write` 会被拒绝。只有摘出来的文本可以入库。


## 配合小模型的闭环（云端替身）

一条命令把四条工作流串起来，失败时把带引用的文本日志、波形**文本**摘录和 DUT 切片打进现有的 32K / 20K 包，再请模型给出最小补丁（只打在工作副本上），然后重跑：

```bash
PYTHONPATH=src python3 -m opensim.cli closed-loop
PYTHONPATH=src python3 -m opensim.cli closed-loop --no-llm
PYTHONPATH=src python3 -m opensim.cli closed-loop --no-llm --fallback-scripted
# 或：make -C sim closed-loop
```

默认：若环境里已有 `DASHSCOPE_API_KEY` 就调用云端（模型默认仍是历史替身 `qwen3.8-27b`，兼容模式端点与 `src/opensim/llm.py` 中一致；这不是离线目标 `qwen4-35b-A3B`）；否则走模板 / 不请求补丁。`--no-llm` 强制不调用 API。闭环会在工作副本里把地址比较写成 `!=` 以制造失败（仓库里的金 DUT 不动）。打包提示里**不会**告诉模型存在播种钩子，只给带 `path:line` 的上下文。原始 VCD 不会进入包或模型。已冻结的这次云端替身结果不得结转。

产物写到 `notes/opensim-loop/`（可用 `--artifacts` 改）：提示词、模型回复、编译/仿真日志、打包文本、`summary.json`。写入前会去掉密钥。若模型输出无法应用，会记成 `unusable` 或 `error`，并如实报告 fail-then-pass 或 fail-then-still-fail。只有显式加上 `--fallback-scripted` 时才会做脚本修补，且不会把这次修补说成模型成功。

补丁解析会尽量从杂乱的模型输出里抽出一段可用的唯一 SEARCH/REPLACE 或 unified diff，只打在工作副本上。可接受的格式包括：unified diff（可用 diff 代码围栏）、任意合理数量短横线的 `--- SEARCH` / `--- REPLACE`、`BEGIN PATCH` / `END PATCH`、围栏化的 search / replace 块（大小写、额外语言标签、邻近别名），以及夹在散文或多余围栏里的补丁。对不上、会删掉 `module i2c_lite_target`、或目标不在工作副本里的补丁会如实拒绝。先前被拒的实跑回复保存在 `tests/fixtures/opensim/patch_live_*.txt`。

单独的 `autotb --llm` / `autofix --repair llm` 仍然可用，但真正的打包闭环请走 `closed-loop`。

## 测试

```bash
PYTHONPATH=src python3 -m unittest tests.test_opensim tests.test_opensim_loop tests.test_opensim_guards tests.test_opensim_autotb_general tests.test_log_ingest tests.test_pack_gaps tests.test_stem_and_nack tests.test_html_ingest -v
```

`tests.test_opensim`、`tests.test_opensim_loop`、`tests.test_opensim_guards` 与 `tests.test_opensim_autotb_general` 不要求 DashScope。它们覆盖打包引用、补丁只打在工作副本、`--no-llm` 闭环的如实报告、用实跑夹具验证 auto-TB 整理/修复和补丁解析，以及第二颗非 I2C 教学 DUT（`byte_reg`，时钟/复位名为 `clk_i` / `rst_ni`）上的骨架机制。C1/B1/B2/B3 的既有单测应继续通过。


## 哪些是通用机制，哪些是 DUT 专用

这套 auto-TB **机制**（短骨架 → 按头文件整理 include 顺序 → 编译失败时把带引用的错误送回模型再修一轮 → 最后才回退模板，且不把模板说成模型成功）可以用于不止 `i2c_lite_target` 这一颗教学 DUT。可复用的规则是：

- 先声明时钟、复位和 DUT 端口（端口从 DUT 声明解析，含位宽），再写任何会引用这些名字的 `` `include ``；不要编造端口。
- 被包含头文件需要的标识符从该头文件得出，而不是写死 `clk` / `rst_n` / `i2c_lite_bfm.svh`。
- 没有 `include` 的纯模块 TB，只要本身合法，就按原稿编译，不会被改写成 I2C 模板。
- 模板只做最后兜底，方法名必须带 `fallback-template`。

协议相关的部分仍是 DUT 专用的，放在 profile 里：I2C 的 START/地址/ACK 激励和 `i2c_lite_bfm.svh`，以及 `byte_reg` 的写 8'hA5 / 回读和 `byte_reg_bfm.svh`。默认闭环和金测试仍然只覆盖 I2C 那一套。

这**仍然不是**通用 UVM 生成器，也不是官方 OpenTitan I2C UVM，也不是 VCS/Verdi。换一套完全不同的总线、带参数化接口、多时钟域、或没有文本 include 的 package BFM，现有 profile 不会自动变出正确激励；需要为那个 DUT 补协议层。可以诚实地说：比「只为 I2C 教学 DUT 特写」更通用，但还是原型。

## 能力边界

| 能做 | 不能做 |
| --- | --- |
| 用 Verilator 编译并跑这个小 DUT 的几条 SV 测试 | 跑 OpenTitan I2C UVM / dvsim，或作为 VCS 回归的替代 |
| 用模板（或可选联网模型）生成针对该 DUT 的冒烟 TB 并跑通 | 为任意公司 RTL 自动写出完整 UVM testbench |
| 跑四条测试的回归，失败日志写入夹具记忆 | 代替 C2 去解析真实 VCS/Verdi 日志 |
| 在工作副本上的比较错误上，用打包引用请模型补丁并重跑（或 `--no-llm` / 脚本回退） | 通用自动调试，或当作离线本地 Qwen / VCS 验收 |
| 从 VCD 抽出带时间、信号、值的短文本并入库 | 把原始波形送进模型或验证记忆 |
| `closed-loop` 把四条工作流串成一次云端替身调用（默认仍是历史 `qwen3.8-27b`，不得结转为 `qwen4-35b-A3B`） | 替代线 A 离线验收，或证明与 VCS/Verdi 兼容 |

Icarus Verilog 和 GTKWave 没有安装；若只想人工看波，可以自行加装 GTKWave，不是本原型的依赖。


## M7 迁移（simrun）

四条金测试已注册为 `configs/regress.toml` 的 `i2c_lite` case（test_id 与原测试名一致），TB 暴露 `simrun_checks`/`simrun_errors` 计数器，判定走 simrun nonce 三方一致；`regress` 默认经 simrun 执行（DUT override / trace 仍走旧直连路径）。`closed-loop` 为冻结历史原型（D3），import 时发 `DeprecationWarning`，新闭环走 harness + MCP `sim_run`。patch 原子性（M5）由 `src/simrun/patchstack.py` 提供：干净基线 + 已接受 patch stack 重建，候选失败整轮丢弃，pass 后入栈留档。
