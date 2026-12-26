# 形式化验证详细使用指南（chip-verify-assistant）

日期：2026-12-26（同日按 DeepSeek-flash 审查高 6 / 中 8 / 低 8 全吸收修订，
与本地快照实现逐项核对）。适用范围：本仓库 `src/gen/formal.py` 的形式证据面。
三阶段一句话：**F0 observe** 只记录分级分布、不改判定；**F1 evidence**
在 F0 上加反例确定性分类与修复路由；**F2 audit** 再加假设审计、
spec→断言映射表与即时断言单时钟化分布。三阶段已本地实施并验收，随本指南一并进仓库。
依据：`formal-evidence-integration-design.md`、
`formal-f0-observe-report.md`、`formal-f1-evidence-report.md`、
`formal-f2-audit-report.md`、`formal-replay-spike-report.md`。

> 一句话定位：形式验证在这里是**新增的确定性证据面，不是判定源**。
> 它不调用模型、不消耗 token（本地求解器计算），结果永不合并进
> `quality_gate_met` / `counts_as_pass`。proven 升门禁是 F3 单独决策，
> 本指南不包含 F3。

---

## 1. 它证明什么、不证明什么

- `proven_unbounded` 证明的是「**RTL 在声明假设下满足生成的 SVA**」，
  不是「RTL 满足 spec」。SVA 对 spec 的完备性靠 spec→断言映射表
  （§8）和独立评审，形式工具不背书。
- 仿真 TB 通过只说明样本未失败；形式证明在给定假设下覆盖全部状态。
  两者证据等级不同，互补不替代：形式面不解决规格理解、TB 生成、
  gold expectation 错误、接口误解。
- 五条不变式（任何用法不得突破）：
  1. 判定权不变：formal 只进证据包与独立字段，不合并进 pass。
  2. 证明对象说清：proven ≠ spec 被覆盖。
  3. 分级不合并：六级结果永不压成单个 pass/fail；
     `bounded_pass` 不是证明，`inconclusive` 不是失败，
     `unsupported` 不是通过，禁止静默丢弃不支持构造。
  4. 假设是作弊面：assume 写太强能让任何断言「证明通过」，
     假设清单、来源、cover 可达全部进证据包（§7）。
  5. 反例先回放后路由：counterexample 必须经仿真回放同名断言
     复现才算数；不复现记 `replay_mismatch`、只计量不路由。

## 2. 工具链安装（钉版）

开源主线：**SymbiYosys (sby) + Yosys + SMT 求解器 (bitwuzla) +
abc pdr**，经 OSS CAD Suite 一次装齐。不要用 apt 旧包拼
（新版 sby 配旧 Yosys 会直接报错）。

- 钉版：OSS CAD Suite **2026-12-24** 版
  （Yosys 0.72+113 / sby 0.72 / bitwuzla 0.9.1），
  tarball sha256
  `e03ee55dc14c2a23e9b7d215fbf03199ae9698ed29b80eef66c91125a3f38ad5`。
- 本机安装位置：tarball 解包到 `~/workspace/tools/` 后得到
  `~/workspace/tools/oss-cad-suite/oss-cad-suite/bin`
  （注意是**双层** `oss-cad-suite/oss-cad-suite`；bin 下有
  `sby`、`yosys`、`bitwuzla` 等）。`FORMAL_BIN_DIR` 必须指向这个
  双层路径，少一层（`~/workspace/tools/oss-cad-suite/bin`）找不到工具。
- 发现顺序（`formal.py` 内置）：
  1. 环境变量 `FORMAL_BIN_DIR`（指向含 sby/yosys 的 bin 目录）；
  2. `~/workspace/tools/oss-cad-suite/oss-cad-suite/bin`；
  3. `PATH`。
- 环境变量：
  - `FORMAL_BIN_DIR`：自定义套件 bin 目录（现场部署时用）。
  - `FORMAL_SUITE_SHA256`：套件 sha256，写入每条 formal 记录；
    跨版本结果不直接比较（CI yosys 版本差的教训）。
  - `VERILATOR_BIN`：反例回放用的 Verilator（默认找 PATH；
    本机钉版 Verilator 5.020 在 `~/workspace/tools/eda/`，
    使用前 `source ~/workspace/tools/eda/env.sh`）。
- 状态语义（status × reason 对照表，全文 §6.1/§12 以此为准；
  与实现核对：`run_formal` 与 `gen_gate` 两入口）：

  | status | 触发 | 逐条 grade |
  |---|---|---|
  | `completed` | 正常跑完（含假设审计拒绝：sby 不运行、可运行断言记 vacuous，status 仍 completed） | 六级分级 |
  | `skipped` | SVA/RTL 文件缺失、整题翻译失败（FormalError）、sby 工具缺失 | 文件缺失/翻译失败时 assertions 为空；工具缺失时可运行断言记 `inconclusive` + reason `tool_missing` |
  | `not_run` | 仅 gen_gate 入口：RTL/SVA 产物缺失或 scan 不干净（`_formal_eligible`），或 gate 链在 whitelist 停下 | 无 formal 块细节，只有 status+reason |

  即：`skipped` = run_formal 层没跑成（看 reason 区分补文件/修翻译/装工具）；
  `not_run` = gen_gate 层没让 formal 见产物。两者都**永不记 fail**，
  不进判定。逐条构造不支持不属此表，记 `unsupported`（§4）。
- CI 不装 OSS CAD Suite：CI 只跑翻译器/分级/路由的离线单元测试；
  真跑 sby 是本地集成验证。CI 绿不证明 formal 跑过。本地跑测试时
  未设 `FORMAL_BIN_DIR` 且钉版路径无套件，sby 门控项 skip 不 fail。
- EBMC 不在接入路径（spike 定性其异步复位/初始状态语义与回放
  不对齐，7 条独有反例回放 0/7 复现）；soundness 锚是仿真回放闭环。

安装自检（本地）：

```bash
export FORMAL_BIN_DIR=~/workspace/tools/oss-cad-suite/oss-cad-suite/bin
ls $FORMAL_BIN_DIR/sby $FORMAL_BIN_DIR/yosys   # 断言存在，缺失先查双层路径
export FORMAL_SUITE_SHA256=e03ee55dc14c2a23e9b7d215fbf03199ae9698ed29b80eef66c91125a3f38ad5
$FORMAL_BIN_DIR/sby --version
$FORMAL_BIN_DIR/yosys -V
source ~/workspace/tools/eda/env.sh && verilator --version
```

## 3. 输入产物形态

formal 只依赖 **RTL + SVA checker**，不依赖 TB：

- RTL：`gen/<spec>/rtl/*.sv`（单模块可解析端口表）。
- SVA：`gen/<spec>/assert/*.sv`，并发断言带标签：
  `a_name: assert property (@(posedge clk) disable iff (...) 前件 |-> 后件);`
  也支持 `property ... endproperty` 引用形态。
- spec（可选）：用于 spec→断言映射表（§8）与 artifact hash。
- 前提：RTL+SVA 存在且各自 scan 干净（`_formal_eligible`）；
  危险构造在 RTL/SVA 时 formal `not_run` 并声明原因——
  工具永不见未扫描产物。两层「不支持」划分：scan 层危险构造
  （DPI、bind、include 逃逸、waiver 等安全面构造）→ 整题 `not_run`；
  翻译层子集外构造（§4 列表，如 `##` 延迟链）→ 逐条 `unsupported`，
  其余断言照常跑。两者可同题并存的前提是 scan 先过：scan 不干净时
  整题不跑，翻译层结果不存在。TB scan 失败不挡 formal
  （packet/crc 两题 TB 编译失败、RTL 从未被判定验证，
  43 条断言全 proven，正是 formal 的价值所在）。

## 4. 翻译子集（并发 SVA → 即时断言）

开源 sby 路径只吃即时断言，翻译器把并发 SVA 子集确定性翻译，
逐条记账（ledger），翻译不了的报 `unsupported` + 构造名 + 源行，
绝不静默跳过。

**支持集**：

- 单时钟 `@(posedge clk)`（clk 名可配，默认 `clk`）；
- 可选 `disable iff (...)`；
- 蕴含 `|->`（同拍）、`|=>`（下一拍）、无蕴含 plain 后件；
- `$past / $rose / $fell / $stable` 直通；
- `===`/`!==` 改写为 `==`/`!=`（2-state 语义，翻译层决定）。
  注意回放同为 2-state（Verilator），X 语义差异不在回放检出范围；
  靠 R4（§10）禁 `$isunknown` 从源头规避 X 检查写法。

**不支持（报 unsupported，生成时避开）**：
`##` 延迟链、`[*]`/`[=]`/`[->]` 重复、sequence 组合算子
（`until`/`throughout`/`within`/`intersect`/`first_match`）、
`accept_on`/`reject_on`、`implies`、`strong()`/`weak()`、
`nexttime`/`eventually`/`s_eventually`、多时钟、
`cover property`/`assume property`/`restrict property`。

**空转处理**：`$isunknown` 在 2-state 下恒假，改写为 `1'b0`
并 flag；后件因此恒真、或前件因此恒假的断言都记 `vacuous`
（reason 区分后件恒真/前件恒假），不冒充 proven。
checker 生成规则 R4（§10）直接禁用 `$isunknown`（X 检查改写为
复位后确定值断言）。

**即时断言**：跟踪模型内的即时断言在并发 checker 中剥离并计数
声明；F2 起逐条单时钟化抽取单独跑、独立分布（§9），
不与并发分布合并。

子集扩张须先过存档回放量测，不凭工具宣传。

## 5. 运行方式

### 5.1 经 gen_gate（推荐，判定链内）

```python
from pathlib import Path
from src.gen.pipeline import gen_gate

record = gen_gate(
    Path("."), "spi_master_v1",
    formal="observe",          # "off"（默认）| "observe" | "evidence"
    formal_per_assertion_timeout_s=180.0,   # 逐条超时，默认 180
    formal_budget_s=600.0,                  # 整题预算，默认 600
    # formal_gold_rtl_path=Path(...),       # eval-only，见 §6.3
)
formal = record["formal"]
print(formal["distribution"] if formal else "formal off")
```

- `off`（默认）：记录多 `formal: null`，其余 B0 形状不变。
- `observe`（F0）：formal stage 插 synth 后、tb_compile 前，
  stage status=`observe`，声明 non-blocking：不短路判定链、
  不进 status/counts_as_pass/signature/classification。
  早期 gate 失败点（scan/interface/lint/synth）也会跑，
  前提 RTL+SVA scan 干净。
- `evidence`（F1）：分布不变，额外对回放复现的 counterexample
  做确定性分类并附有界 trace 摘要，classification 新增 formal
  诊断与路由；gate status/counts_as_pass/signature 仍不变，
  既有类 primary 不变（scan fail + formal 诊断时 primary 仍 scan）。
- MCP 面：`gen_gate` 工具透传 `formal` 参数
  （enum `off|observe|evidence`），工具面仍 18 个；
  独立 `gen_formal` 工具未做。

字段层级（`record["formal"]` 即 §6.1 的 formal 块，`off` 时为 None；
审计字段都在块内、非顶层）：

```
record["formal"]                     # off 时 None，先判空
├─ status / reason                   # completed|skipped|not_run（§2 对照表）
├─ distribution                      # 仅并发断言六级计数
├─ assertions[i].grade / .reason     # 逐条；counterexample 带
│                                    #   trace_ref / replay / classification
├─ assumption_audit                  # F2：ok / violations / satisfiability
├─ spec_mapping.coverage             # F2：条款标注覆盖率（§8）
├─ env_properties                    # F2：移出 DUT 分布的环境属性
└─ immediate_assertions              # F2：即时断言独立分布（§9）
```

最小读取示例：

```python
formal = record["formal"]
if formal and formal["status"] == "completed":
    for a in formal["assertions"]:
        if a["grade"] == "counterexample":
            print(a["id"], a["replay"], a.get("classification"))
    print("coverage", formal["spec_mapping"]["coverage"])
```

### 5.2 直接调用 run_formal（单题取证）

```python
from pathlib import Path
from src.gen.formal import run_formal

block = run_formal(
    spec_id="spi_master_v1",
    rtl_path=Path("gen/spi_master_v1/rtl/spi_master.sv"),
    sva_path=Path("gen/spi_master_v1/assert/spi_sva.sv"),
    spec_path=Path("specs/spi_master_v1.yaml"),   # 可 None
    work_dir=Path("data/gen/formal/spi_master_v1"),
    mode="evidence",          # "observe" | "evidence"
    clk="clk", reset="rst_n",
    per_assertion_timeout_s=180.0, budget_s=600.0,
    workers=4, replay=True,
    # gold_rtl_path=...,              # eval-only
    # declared_assumptions=[...],     # §7，Python API，不进 MCP
)
```

工具故障不抛异常（记 skipped/inconclusive，§2 对照表）；
只有 mode 写错抛 `FormalError`。

签名要点（与实现核对）：

| 参数 | 语义 |
|---|---|
| `mode` | 只收 `"observe"`/`"evidence"`，**没有 off**（不跑就不要调用）；与 gen_gate 的 `formal="off\|observe\|evidence"` 是同一枚举、不同参数名，gen_gate 内部把 formal 值传作 mode |
| `clk` / `reset` | 时钟/复位**信号名**。reset 决定默认假设 `initial assume(!<reset>)`（低有效、第 0 周期，§7）与回放异步复位脉冲；复位极性/同步异步不另设参数，设计若高有效须改名对齐或声明假设覆盖，不要指望参数切换 |
| `workers` | 逐条并行数，默认 4，可调（`max(1, workers)`）；调大只省墙钟不改判定，预算仍整题共享 |
| `replay` | 默认 True。`replay=False` 时 counterexample 的 `replay` 字段记 `"not_run"`（字段必填、值可为 not_run），分类按回放未复现走 `unknown` 只计量不路由——即关回放等于放弃路由，只适合量分布 |
| `per_assertion_timeout_s` / `budget_s` | 逐条/整题预算，截断语义见 §5.3 |

### 5.3 求解策略与墙钟

- **prove 优先**，逐条判定决策流（唯一路径，grade 由此定）：
  1. prove（smtbmc bitwuzla + abc pdr 双引擎；`PROVE_DEPTH=20`
     是 sby prove 模式的归纳深度参数，不是 BMC 界）成立 →
     `proven_unbounded`（再跑前件 cover，§7）；
  2. prove 找到反例 → `counterexample`；
  3. prove 超时/无结论 → 转 BMC depth 64：找到反例 →
     `counterexample`；跑完无反例 → `bounded_pass(depth=64)`；
     BMC 工具错误 → `inconclusive/tool_error`；BMC 超时 →
     `inconclusive`（reason 记状态名）。
  逐条独立判定，默认 4 并行（workers 可调）。
- 预算：逐条 180s、整题 600s（设计建议值），**整题预算是硬截断**：
  每条 job 启动前与 prove 后各查剩余预算；预算耗尽时未启动的断言
  直接记 `inconclusive` + reason `budget_exhausted`（计入
  inconclusive 分布），已判定结果保留，正在跑的单次 sby 调用
  超时上限被 `min(逐条超时, 剩余预算)` 钳制、到点被 kill 记
  inconclusive。注意单条最坏吃 prove 180s + BMC 180s = 360s，
  两条即可吃穿 600s 整题预算（§9 实测形态），分布跨题比较时
  须同时看 budget_exhausted 条数。
- 实测量级（哨兵 4 题存档，零模型成本）：并发断言整题 17–40s，
  逐条中位 6.3s / p90 9.9s；即时断言加入后 spi 431.7s、
  packet 388.6s（与并发共享 600s 预算，2 条 timeout 各吃
  prove 180s + BMC 180s）。大模块 inconclusive 率与墙钟未验证，
  不据哨兵样本承诺现场可用性；F3 前须定即时断言子预算口径。
- 增量缓存未做：每次 observe/evidence 全跑。

## 6. 结果分级与反例路由

### 6.1 六级分级（封闭枚举）

| grade | 含义 | 怎么读 |
|---|---|---|
| `proven_unbounded` | k-induction/PDR 无界证明成立 | 最高证据等级，仍受假设与 SVA 完备性约束 |
| `bounded_pass` | BMC depth=N 内无反例（N 必填，默认 64） | 只证明 N 周期，不是证明 |
| `counterexample` | 找到反例 trace（回放状态必填） | 回放复现后为强证据 |
| `inconclusive` | 超时/求解器放弃/预算耗尽/工具缺失 | 无结论，不记失败 |
| `unsupported` | 构造超出翻译子集 | 无结论，逐条报构造名；率上升是逃逸信号 |
| `vacuous` | 空转（见下 reason 分列） | 单独报不计 proven；**必须带 reason 读** |

`vacuous` 的 reason 分列（修复路径相反，不可混读）：断言自身空转类
（后件恒真/前件恒假改写、`antecedent_unreachable` 前件 cover 不可达）
→ 改断言；整题假设类（`assumption_audit_rejected` 审计拒绝、
`contradictory_assumptions` 矛盾假设）→ 改假设。分布计数仍合并在
`vacuous` 一格，逐条 reason 字段区分，§12 排查先看 reason。
`unknown_*`（如假设可满足性 cover 超时）不是新 grade，是
`inconclusive`/审计字段的 reason 子类，六级枚举封闭不变。

聚合只报分布计数，**禁止派生 `formal_pass: bool`**（直到 F3 决策）。
`distribution` **仅并发断言**；即时断言在 `immediate_assertions`
独立分布（§9），其 counterexample 记 `replay="not_run"`、
无 classification，不与并发字段混。
formal 块字段：`schema_version=1`、`mode`、`status`、`engine`
（sby/yosys/solver 版本 + suite_sha256）、`artifact_hashes`、
`assumptions`、`translation` 账目、逐条 `assertions`
（id/source/grade/cover/wall_s，counterexample 带
trace_ref/replay/classification）、`distribution`、`wall_s`，
及 F2 的 `assumption_audit`、`spec_mapping`、`env_properties`、
`immediate_assertions`。

验收基准（哨兵 4 题存档，**仅并发断言 57 条**，即时断言 32 条
另见 §9，两组不合并）：proven 52 / counterexample 3 /
vacuous 2，inconclusive 0，unsupported 0；翻译 57/57；
cover 前件可达 45/45；反例回放 3/3；off/observe/evidence
判定逐字一致 4/4。

### 6.2 反例回放

counterexample trace 经 Verilator `--assert` 以原并发 SVA 回放：
checker 只留目标断言、剥离其余 assert 与即时断言（防无关 $stop
掩盖）；wrapper 侧声明假设（`declared_assumptions` 生成的 assume）
**保留**，仅移除默认复位假设 `initial assume(!rst_n)`——回放由
trace 输入序列本身驱动复位脉冲，与证明语义对齐。目标断言的
`$past` 历史来自 trace 输入重放，不依赖被剥离断言（断言之间无
状态共享；checker 内部跟踪信号若被目标断言引用则随 checker
源码保留）。同名断言触发才记 `reproduced`；否则
`replay_mismatch`，只计量不路由。trace 落 `data/gen/formal/<spec>/traces/`，
`trace_ref` 相对 root。双引擎竞速时取最完整 trace
（按值变化行数选、路径定序 tie-break），防截断 trace
把真反例降级。

### 6.3 确定性分类与路由（evidence 模式）

分类由编排层确定性规则给出，**不是模型自述**
（让模型分类等于给它把 RTL bug 说成 checker bug 的逃逸通道）。
判据顺序经存档样本校准：

1. 回放未复现 → `unknown`（只计量，`formal:unknown`，
   retry_or_stop，无写 glob）；
2. R1 形态（寄存输出边沿 `$rose/$fell` + 后件同拍组合输入）
   → `checker_suspect`；
3. 与已 proven 断言逻辑矛盾 → `checker_suspect`；
4. 后件只约束 DUT 输入信号 → `env_assumption_missing`
   （环境性质写成了 DUT 义务；须先于 gold 判，
   i2c 样本 gold 同触发但定性是环境性质）。
   此判据针对**未标** `env_property` 的断言；已标者已在 §7
   移出 DUT 分布，不产生 counterexample、不进本路由；
5. gold RTL 上同样触发 → `checker_suspect`
   （eval-only，`formal_gold_rtl_path`/`gold_rtl_path`，
   不进 MCP 工具面；现场无 gold）；
6. R2 形态（hold 模型无完成拍豁免）→ `checker_suspect`；
7. 其余 → `rtl_suspect`（默认宁多修一轮，不放行真 bug）。

路由（FAILURE_CLASSES 新增 formal 四类）：

| class | route | allowed globs |
|---|---|---|
| `formal:rtl_suspect` | inner | 只开 `gen/*/rtl/*.sv` |
| `formal:checker_suspect` | tb_repair | 只开 `gen/*/assert/*.sv`（不开 tb/rtl） |
| `formal:env_assumption` | tb_repair | 只开 assert glob；合法修复是标 `// env_property` 或补经审计的声明假设，不是删断言 |
| `formal:unknown` | retry_or_stop | 无，只计量 |

signature `sigv1:gen:formal:<class>:formal:<assertion_id>`，
`<class>` 取路由表 class 去掉 `formal:` 前缀后的值
（`rtl_suspect`/`checker_suspect`/`env_assumption`/`unknown`），
例：`sigv1:gen:formal:rtl_suspect:formal:a_accept_requires_start`。
同签名停止规则自动适用，防同一反例无限修。
`inconclusive`/`unsupported`/`vacuous` 只进分布与计量，
不开 case、不路由——它们是覆盖缺口信号，不是修复任务。

证据包摘要（`summarize_counterexample`，≤1800 字符进
evidence_package 2000 上限）：断言原文逐字、违反拍
（= sby failed_step−1，存档实证差一拍）、关键信号 ±2 拍取值、
输入变化点、回放结果、分类与依据。repair 不需要读 VCD
就能定位；全量 trace 走 trace_ref 定点取。

存档 3 反例定性（模板样本）：spi `a_accept_requires_start`
checker（R1 差一拍，与已 proven 的 `a_accept_liveness` 矛盾）、
spi `a_rx_hold` checker（R2 hold 模型完成拍滞后）、
i2c `a_open_drain_bus_low` env（开漏总线未建模）。
gold RTL 上 3/3 同样失败，无真 RTL bug。

### 6.4 断言弱化审计（防作弊）

**现状：仅人工自查，自动拒绝未接线。** 审计函数与跨轮护栏已实现
并有单元测试，但真实 repair 轮次里由谁调用、拒绝候选，harness
派单接线未做（§13）；不要以为自动拦截已生效，修 checker 时须
人工跑（§11 步骤 4）。

开 assert 写权限必须配审计，否则最省事的「修复」是把断言改弱。
`audit_assertion_weakening(before_src, after_src, failure_class=...)`
确定性检出五类并拒绝该轮修复：

- 删断言（`assertion_deleted`；env 路由下标 `env_property` 除外）；
- 后件改恒真（`consequent_tautology`）；
- 前件加合取项收窄触发（`antecedent_narrowed`；
  完成拍豁免形态除外）；
- 新增 assume（`new_assume`）；
- 逃逸 unsupported（`unsupported_escape`：把断言改成
  翻译不了的构造让 counterexample 消失）。

允许变更：`$past` 时序对齐、完成拍豁免、`env_property` 标注。
跨轮护栏 `compare_formal_distributions(before, after)`：
proven 下降、counterexample 靠 unsupported 消失、
unsupported 上升，记护栏事件入分母。
checker 源码里未声明 assume 由 scan 层硬拦截
（`formal:assume_not_declared`，scan fail）；
R1–R5 其余检出只产证据不改判定。

边界：弱化审计是确定性函数 + prompt 声明；自动调用接线未做，
当前只有人工自查这一道。

## 7. 假设审计与 cover（F2）

唯一默认假设：第 0 周期复位（`initial assume(!rst_n)`，
与仿真回放的异步复位脉冲对齐）。其余假设必须声明，
经 `declared_assumptions`（Python API，不进 MCP）传入：

```python
declared_assumptions=[
    {"id": "asm_req_protocol", "source": "spec",
     "spec_ref": "semantics.req_hold",
     "expr": "!req_i || $stable(data_i)"},
    {"id": "asm_env_idle", "source": "human",
     "approver": "<waiver 批准人>", "expr": "..."},
]
```

审计规则（`audit_assumptions`）：

- 来源只认 `harness` / `spec` / `human`；spec 派生须带
  `spec_ref` 指回条款，human 须带 waiver approver；
- 假设约束 DUT 输出或 checker 内部信号（等于假设结论）拒绝；
- 假设表达式与某条断言后件同形拒绝；
- checker 源码未声明 assume 拒绝；
- 审计不过 → sby 不在被拒假设下运行，可运行断言记
  `vacuous` + `assumption_audit_rejected`，proven 不成立。
- 假设可满足性 cover：全部假设下跑 `cover(1'b1)`（depth 64）；
  不可达 = 矛盾假设，proven 全降 vacuous
  （`contradictory_assumptions`）；超时记 `unknown_*` 如实声明、
  proven 保留但审计不完整。depth 64 内不可达才判矛盾，
  深层矛盾可能记 unknown。
- cover 必备降级：proven 蕴含断言前件 cover 不可达 →
  降级 `vacuous`（`antecedent_unreachable`）；
  cover 缺失（预算/超时）记 `cover_missing` 标记不降级。
- 内部信号集为 checker 声明信号的正则提取，漏检形态
  （如多维数组声明）未穷举。

环境属性：后件约束 DUT 输入的断言标 `// env_property`
（紧邻断言的注释行或断言行内），移出 DUT 分布单列
`env_properties`，不生成 DUT checker、不计分。不删、不假设掉。

## 8. spec→断言映射表（F2）

- 条款清单确定性提取：`semantics.<key>` / `constraint.<n>` /
  `behavior.p<n>`。
- 映射只认 checker 注释 `// spec_ref: <clause>`
  （紧邻注释行或断言行内），不猜；未知 ref 记 violation，
  未映射条款与未标注断言逐条列出。
  `coverage = 已被 spec_ref 标注的条款数 / 条款总数`，
  **与 proven 无关**（标注了但断言未 proven 也计入分子；
  proven 且已标注的条款数不另列，读分布时两数分开看），
  不进任何 pass 判定。
- 映射表只验标注覆盖，不验标注真实性（断言是否真覆盖所标
  条款是独立评审）。
- 存档事实：哨兵 4 题映射覆盖 **0.0**（存档 checker 无标注）——
  proven 分布好看但 spec 覆盖无证据。F3 前必须靠生成规则
  补标注后重测，不能把 0 覆盖读成已覆盖。

checker 标注示例：

```systemverilog
// spec_ref: semantics.reset
a_reset_clears_count: assert property (@(posedge clk) ...);

// env_property
a_open_drain_bus_low: assert property (@(posedge clk) ...);
```

## 9. 即时断言单时钟化（F2，证据-only）

跟踪模型即时断言逐条抽取：async 敏感表改写 `@(posedge clk)`
（复位分支变同步，语义 delta 在块内声明）、
assert-else-$error 的 else 子句剥离；组合/非时钟块内断言记
`unsupported` + 原因，不静默丢。独立 `immediate_assertions`
分布，不与并发分布合并、不路由、反例不回放——单时钟化语义下
的 proven 证据等级低于并发 proven。

存档分布：spi 19 条 proven 13 / bounded 6；packet 4 条
proven 2 / inconclusive 2（队列顺序状态求解难）；
i2c 2 条、crc 7 条 unsupported（非时钟/组合块，原因具名）。

生成规则 R5 从源头避免：跟踪模型即时断言写单时钟
`always @(posedge clk)` 块，不得写进 async always_ff
（$check 触发宽度 >1，async2sync 拒绝）。

## 10. checker 生成确定性约束 R1–R5

已进 CODING_RULES + scan 检出（R1–R4 证据、未声明 assume 硬拦截）：

- **R1 寄存输出边沿对齐**：`$rose/$fell` 作用于寄存输出时边沿
  在事件后一拍；后件引用同拍组合输入必须 `$past` 对齐或改
  `|=>`。（样本 spi `a_accept_requires_start`。）
- **R2 hold 完成拍**：hold 跟踪模型同拍更新，或断言豁免完成拍。
  （样本 spi `a_rx_hold`。）
- **R3 环境属性标注**：后件约束 DUT 输入标 `// env_property`
  移入环境模型。（样本 i2c `a_open_drain_bus_low`。）
- **R4 禁 `$isunknown`**：2-state 下恒假空转；X 检查改写为
  复位后确定值断言。（样本 i2c 2 条整条空转。）
- **R5 即时断言单时钟化**：见 §9。

## 11. 本地运行步骤（从零到读结果）

1. 装钉版套件并设环境变量（§2），`source` EDA env 备 Verilator。
2. 确认产物就位：RTL + SVA 在 `gen/<spec>/rtl|assert/`，
   且各自 scan 干净（否则 formal `not_run` 并声明原因）。
3. 先跑 observe 看分布（不改判定）：
   `gen_gate(root, spec_id, formal="observe")`，先判
   `record["formal"]` 非 None 且 status=completed（§5.1 字段树），
   再读 `distribution` 与逐条 `assertions[i].grade`。
4. 有 counterexample 时切 evidence 看分类与路由：
   `formal="evidence"`，读 `assertions[i].classification` 诊断
   与 trace 摘要；按路由修对应面（rtl / assert），修 checker 时
   **人工**跑 `audit_assertion_weakening` 自查（自动拒绝未接线，
   §6.4）、跨轮跑 `compare_formal_distributions`。
5. 读审计面（都在 `record["formal"]` 内）：`assumption_audit`
   是否 ok、`spec_mapping.coverage` 与未映射条款清单、
   `env_properties`、`immediate_assertions` 独立分布。
   coverage 低时 proven 再多也不构成 spec 证据。
6. 本地验证测试：`python3 -m unittest tests.test_gen_formal`
   （47 测试，sby 门控项在套件在场时真跑、缺套件时 skip 不 fail）；
   gen 全模块 discover 339 测试。提交前本地 pass 纪律不变；
   ci.yml 含 `test_gen_formal` 需手动粘贴 workflow。

## 12. 常见问题定位

| 现象 | 先查 |
|---|---|
| `status="skipped"` | 看 reason 三分（§2 对照表）：`sby not found`→装工具/查 `FORMAL_BIN_DIR` 双层路径；`missing ... artifact`→补 RTL/SVA 文件；`translation failed`→整题翻译错误看 reason 原文 |
| `status="not_run"` | gen_gate 层：RTL/SVA scan 不干净或产物缺失，reason 具名；工具不见未扫描产物 |
| 全 `vacuous` | 先看逐条 reason 分列（§6.1）：`assumption_audit_rejected`/`contradictory_assumptions`→改假设；后件恒真/前件不可达→改断言 |
| `counterexample` 但分类 `unknown` | 回放不复现（`replay_mismatch`）：先查 trace 完整性与回放语义，不路由 |
| `inconclusive` 多 | 逐条/整题预算、队列类状态爆炸；如实报分布，不调大预算掩盖 |
| `unsupported` 上升 | 构造超出子集（§4）；跨轮上升是逃逸信号，先查弱化审计 |
| proven 多但 coverage 0 | spec_ref 未标注（§8）；proven 只证明满足 SVA |
| 墙钟突然数百秒 | 看逐条 wall_s：单条接近 180s 且 grade=inconclusive 属逐条预算耗尽；整题接近 600s 且多条 `budget_exhausted` 属共享预算硬截断（§5.3），即时断言与并发共享同一预算是常见来源 |

## 13. 边界与未做（不宣称）

- F3 gate（proven 作门禁）未做，单独决策；formal 不进
  `quality_gate_met`，分数独立列不与正式分数合并。
- 独立 MCP `gen_formal`、A2a 摘要 formal 分布投影、
  case ledger evidence_refs 自动接线、增量缓存、
  sim_doctor formal 检查：未做。
- 弱化审计在真实 repair 派单中的自动调用接线未做（当前人工自查）；
  checker_suspect 形态判据覆盖不了所有 checker bug，
  误路由率未量（存档 3 样本 + gold 复核），
  默认 rtl_suspect + 同签名停止兜底。
- 规模外推未验证：哨兵小模块分布不承诺大模块/深流水的
  inconclusive 率与墙钟；企业现场 VCS+Verdi+TraceWeave
  之外加 sby 的集成形态未定。sby 全本地、无数据边界问题，
  是选开源主线的实际理由之一（闭源形式工具如 Xcelsa-Verif
  需先问清部署与数据边界，且其 OpenTitan 数字只有厂商自报）。
- 翻译语义漂移（`===`→`==`、X 语义、异步复位电平建模）
  靠回放闭环兜底；翻译规则变更须重跑存档回放对照。
- F0–F2 尚未开 PR 合并进 main；合并顺序与正式跑冻结基线
  的关系由艾伦定（formal 默认 off 也非惰性：CODING_RULES
  R1–R5、scan 硬拦截与死检出修复、MCP 工具描述都会改变
  被测系统，冻结文本须钉基线并声明 delta）。
