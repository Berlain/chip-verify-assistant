# 开源仿真原型（opensim）

这是一条**单独范围**的原型线，用来在本机 Verilator 上跑通四条工作流：自动写 testbench、跑回归、自动修 bug、从波形里摘文本。它**不是**：

- 线 A 的离线公司部署或 4.2 验收
- C2 的真实 VCS / Verdi 日志校准
- 研发网上 VCS / Verdi 的替代品
- 官方 OpenTitan I2C UVM / dvsim 能在 Icarus / Verilator 上跑的证明（那套环境这里跑不起来，也不作为本原型的验收标准）
- 在线 A 和线 C 打通之前，对公司侧自动写 TB / 回归 / 修 bug / 波形工作流立项的理由

DUT 是仓库里的合成小模块 `sim/rtl/i2c_lite_target.sv`（I2C-like 目标机，可被 Verilator 编译），不是 OpenTitan I2C，也不是公司 RTL。不要上传或编造公司 RTL。原始波形（VCD / FST / FSDB / VPD / WLF 等）不得进入验证记忆或模型；失败时只入库从波形抽出的短文本窗口。

默认打包预算仍是 32K / 20K。opensim 不会写入 `data/memory/verif_memory.jsonl`；失败日志如需入库，请用夹具文件，例如 `data/memory/samples/opensim_fixture_memory.jsonl`。

本地 qwen3.8-27b 不在本机运行。闭环可以用云端 DashScope 上的 `qwen3.8-27b`（可用 `DASHSCOPE_MODEL` 覆盖）作为小模型的替身，本机 Verilator 作为调试器的替身。这**不是**离线本地 Qwen 验收，也**不是**与 VCS/Verdi 兼容的证明。只有进程环境里已经有 `DASHSCOPE_API_KEY` 时才会真正调云端；默认模型名见 `opensim.cli env`。测试和 `--no-llm` 走确定性路径，不依赖该 API。不要把密钥写进文件、文档、日志或对话。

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

确定性路径根据 DUT 端口填充 `sim/tb/templates/tb_smoke.sv.tpl`，生成可编译的地址 ACK 冒烟 TB 并真正跑一遍。只有同时给出 `--llm` 且环境里已有 `DASHSCOPE_API_KEY` 时才会尝试调用 DashScope；失败则回退到模板。不要指望它给任意 RTL 或 UVM 写完整验证环境。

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

默认：若环境里已有 `DASHSCOPE_API_KEY` 就调用云端（模型默认 `qwen3.8-27b`，兼容模式端点与 `src/opensim/llm.py` 中一致）；否则走模板 / 不请求补丁。`--no-llm` 强制不调用 API。闭环会在工作副本里把地址比较写成 `!=` 以制造失败（仓库里的金 DUT 不动）。打包提示里**不会**告诉模型存在播种钩子，只给带 `path:line` 的上下文。原始 VCD 不会进入包或模型。

产物写到 `notes/opensim-loop/`（可用 `--artifacts` 改）：提示词、模型回复、编译/仿真日志、打包文本、`summary.json`。写入前会去掉密钥。若模型输出无法应用，会记成 `unusable` 或 `error`，并如实报告 fail-then-pass 或 fail-then-still-fail。只有显式加上 `--fallback-scripted` 时才会做脚本修补，且不会把这次修补说成模型成功。

单独的 `autotb --llm` / `autofix --repair llm` 仍然可用，但真正的打包闭环请走 `closed-loop`。

## 测试

```bash
PYTHONPATH=src python3 -m unittest tests.test_opensim tests.test_opensim_loop tests.test_log_ingest tests.test_pack_gaps tests.test_stem_and_nack tests.test_html_ingest -v
```

`tests.test_opensim` 与 `tests.test_opensim_loop` 不要求 DashScope。后者覆盖打包引用、补丁只打在工作副本、以及 `--no-llm` 闭环的如实报告。C1/B1/B2/B3 的既有单测应继续通过。

## 能力边界

| 能做 | 不能做 |
| --- | --- |
| 用 Verilator 编译并跑这个小 DUT 的几条 SV 测试 | 跑 OpenTitan I2C UVM / dvsim，或作为 VCS 回归的替代 |
| 用模板（或可选联网模型）生成针对该 DUT 的冒烟 TB 并跑通 | 为任意公司 RTL 自动写出完整 UVM testbench |
| 跑四条测试的回归，失败日志写入夹具记忆 | 代替 C2 去解析真实 VCS/Verdi 日志 |
| 在工作副本上的比较错误上，用打包引用请模型补丁并重跑（或 `--no-llm` / 脚本回退） | 通用自动调试，或当作离线本地 Qwen / VCS 验收 |
| 从 VCD 抽出带时间、信号、值的短文本并入库 | 把原始波形送进模型或验证记忆 |
| `closed-loop` 把四条工作流串成一次云端替身调用（默认 `qwen3.8-27b`） | 替代线 A 离线验收，或证明与 VCS/Verdi 兼容 |

Icarus Verilog 和 GTKWave 没有安装；若只想人工看波，可以自行加装 GTKWave，不是本原型的依赖。
