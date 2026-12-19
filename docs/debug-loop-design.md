# 芯片调试闭环设计稿（方向 A）

状态：设计稿，已吸收审查意见并确认决策。A1 仿真运行器已实施（`src/simrun/` + MCP `sim_run`/`sim_doctor` + CLI，M2 路径守卫、M3 system task 白名单、M4 相对路径/句柄随 A1 落地；M6 随 A6；M5 patch 原子性与 M7 opensim 迁移已实施，见下）。注入 bug 题集已实施（`questions/` 18 题 + `simrun.questions` 有效性门槛；第 8 节切分中题集原列 A3，实际按 A2 推进，opensim 金测试已注册为 simrun i2c_lite case、regress 默认走 simrun，closed-loop 冻结并加 DeprecationWarning）。其余按第 8 节 PR 切分实施。
基线：仓库 main `634d30e`（预算分档阶段 1–6、PR #12 容错解析与
claim-check、ci.yml 15 模块门禁、使用指南已合并）。云端探索，公开语料；
公司材料不进云端。

审查来源：dsh 0.3.0-rc.2 headless + DashScope `deepseek-v4.1-flash`
（艾伦要求 DeepSeek-flash 审查）。吸收范围（艾伦 2026-12-16 批准）：
高严重度 H1–H7 与中严重度 M1、M5 逐条落实进正文契约；决策 D1–D10
按推荐确认为已确认决策；M2–M4、M6、M7 与 L1–L5 未吸收进契约，
列入第 10 节随 A1 落地/待办清单。

## 1. 目标与非目标

目标：把现有「给模型喂对材料」的助手补上执行链，形成可量化、可限停、
可回归的调试闭环：

```
失败日志/问题 → 检索打包(debug档) → 模型出最小补丁(只改工作副本)
  → 仿真运行器编译+仿真 → 结构化日志+失败签名 → task_update
  → 下一轮打包(带任务摘要) → … → 通过后回归门禁 → 归档记忆(claim-check)
```

非目标（后置，不在本设计范围）：

- 芯片设计生成（规格→RTL/TB/断言）：执行链与评测地基先行，生成正确率
  基线未测，不立项。
- 后端综合/布局布线：闭环跑稳定后再考虑（艾伦既定顺序）。
- VCS/Verdi 兼容：见附录 `docs/debug-loop-design-appendix-vcs-traceweave.md`
  （企业现场 VCS+Verdi+TraceWeave 兼容评估，执行器与判定信任边界按附录
  契约修订）；UVM/dvsim 替代仍为非目标，opensim 文档已明确不是。
- 云端结果结转为现场验收：云端 qwen 与现场 vLLM qwen4-35b-A3B 不等价，
  一切云端指标标注来源。

## 2. 现状与缺口

已有（阶段 1–6 + opensim 原型线）：

- 打包：lookup/locate/debug 三档，debug 含 32K 失败日志桶，组装顺序
  系统→记忆→检索→失败日志→问题，硬顶 128K，只计账不限停。
- 任务：`data/tasks/` 状态、失败签名（tool+failure class+key error+path，
  去行号/时间戳/地址）、轮次/token 计账、参考阈值只标记、归档
  claim-check 只标记不阻断、tried/rejected 容错解析。
- MCP 14 工具（get_budget/search/pack×2/memory×5/task×5），服务不调模型。
- opensim 原型：Verilator 跑合成 `i2c_lite_target`，四条金测试、autotb、
  regress、autofix（播种缺陷）、closed-loop（云端历史替身 qwen3.8-27b，
  已冻结不得结转）、波形文本抽取、补丁只打工作副本且多格式解析。
  4 个 opensim 测试模块未进 CI（需 Verilator 安装步，workflow 手动改）。

缺口（执行链断点）：

1. opensim 与阶段 1–6 是两条线：closed-loop 自带打包与补丁流程，不走
   debug 档日志桶、不写任务状态、不计账、不归档；MCP 侧没有仿真工具，
   harness 里的模型只能给建议，不能自己跑仿真验证。
2. 运行器只覆盖 Verilator + 单个合成 DUT 的固定路径约定；无统一接口、
   无超时/隔离的通用契约，Icarus/cocotb 未接。
3. 没有可量化的闭环评测：单个播种缺陷的 fail→pass 不回答「能修几成、
   几轮、主张是否成立」。
4. 限停只有标记没有执行：长程任务的停止权尚未落到确定性代码。
5. 回归只跑金测试四条，无「改动相关 testbench 集」的选择与门禁语义。

## 3. 第 1 步：仿真运行器

### 3.1 接口

新模块 `src/simrun/`（已确认决策 D1：独立于 ingest/opensim），核心契约
分两层：模型可见的请求只选注册 id，运行参数由题集/`regress.toml`
受控清单解析，模型无权自选（审查 H2）。

```python
@dataclass
class SimRequest:              # 模型/harness 可见层:只选 id
    case_id: str               # 题集或 regress.toml 注册的用例 id
    test_id: str               # 该用例注册的 test 枚举项 id
    timeout_s: float = 120     # 只能调小,上限由注册清单封顶

@dataclass
class ResolvedSimSpec:         # 确定性代码解析层,模型不可见不可改
    tool: Literal["verilator", "icarus", "cocotb"]
    top: str
    sources: list[Path]        # 工作副本内相对路径
    test: str                  # testbench 名/入口
    defines: dict[str, str]    # 注册清单白名单内,见下
    trace: bool = False
    log_policy: Literal["raw", "sanitized"]

@dataclass
class SimResult:
    status: Literal["pass", "fail", "compile_error", "timeout", "tool_missing", "error"]
    exit_code: int | None
    duration_s: float
    log_path: Path             # 完整文本日志(工作目录内)
    parsed: ParsedLog          # 复用 ingest.logs 解析
    signature: str | None      # 复用 tasks.failure_signature,带归一化版本
    wave_extract_path: Path | None   # 仅文本抽取,原始波形不外传
```

- 运行参数收口（H2）：`top/test/defines` 只允许取题集或 `regress.toml`
  注册的枚举项，模型仅能选 `case_id/test_id`；未知 id、未注册组合直接
  拒绝并报错，不回退到默认 test。`defines` 走注册清单白名单，不含覆盖
  功能语义的宏（如关断言、改参数的 `-DSYNTHESIS` 类宏一律不在白名单）；
  模型传入的任何 defines/top/test 原始值一律拒绝，不做「清洗后接受」。
- 判定通道防伪造（H1）：pass/fail 标记不由 testbench 自行打印裸字符串
  （如 opensim 的 `[OPENSIM] PASS/FAIL` 可被 RTL 内 `$display` 伪造）。
  标记由 harness 注入的 wrapper 在 final 阶段产生并携带 per-run nonce
  （每次运行随机生成、模型不可见）；RTL 源码编译前扫描，禁止
  `$display/$write` 等输出构造出现标记串或 nonce 模式，命中即拒绝运行
  并标 `error`。判定三方一致才判 pass：进程退出码、scoreboard 结果
  文件、带 nonce 的 wrapper 标记；任一不一致或缺失标 `error` 并保留
  日志，不猜测、不降级为 fail/pass。
- 工具缺失：`tool_missing` 明确返回缺哪个工具与版本要求，不静默降级到
  其他工具（降级会改变语义与时序模型）。
- 版本探测：`sim_run` 前置 `doctor` 检查（verilator/iverilog/python cocotb
  版本），结果进结果对象，评测报告标注工具版本。

### 3.2 隔离与超时

- 每次运行独立工作目录 `data/simrun/<task_id>/<round>/<test>/`（不进版本
  管理），源码以复制方式进入，模型补丁只作用于副本；原树只读。
- 补丁应用原子化（审查 M5）：每轮工作副本从干净基线 + 已接受补丁序列
  （patch stack）重建，不在上一轮的脏副本上叠加。补丁应用失败（多处
  匹配、半应用、校验不过）即整轮丢弃，该轮不进 patch stack、不产生
  仿真结论，失败原因记入任务状态；已接受补丁逐个留档可重放，归因
  以「基线 + patch stack」为准。
- 超时：进程组级 kill（编译与仿真分别计时），超时标 `timeout` 并生成
  签名（tool+timeout+test），计入无进展判定。计数口径（H6）：一次
  `sim_run` 调用至多计一次 timeout——编译超时与仿真超时不叠加计数，
  「sim 连续 timeout」按连续 sim_run 调用计。
- 资源上限：日志文件大小上限（超限截断并标记）、并发运行数上限
  （已确认决策 D2：默认串行，配置可开并行；开并行前必须先有第 5 节
  的原子扣账与单一写者加锁，防并行双花额度）、禁止网络（运行器不
  联网，testbench 不应联网；云端以工作目录隔离为主，现场按研发网规则）。
- 路径安全：sources/test 必须解析在工作副本根内，拒绝 `..` 与绝对路径
  逃逸；补丁目标同理（复用 opensim 已有守卫思路并推广）。

### 3.3 日志结构化与签名

- 编译日志与仿真日志分开保存、分别解析；failure class 沿用现有分类。
- 签名生成复用 `signature_from_parsed_log`，保证与阶段 6 任务状态同口径；
  同一失败跨轮签名稳定是限停与无进展判定的前提。签名稳定性是运行属性
  不是单测属性（审查 H6）：签名算法带归一化版本号（签名串含版本前缀，
  算法变更升版本、旧签名不与新签名混比）；归一化须覆盖 timeout 时长、
  `$random` 种子、线程调度噪声、工具版本串等抖动源。评测阶段每题
  同一失败重复运行 2 次强制比对签名，不一致即判该题签名不稳定、
  停用无进展判定并在报告标注，不拿抖动签名做限停依据。
- 日志净化（审查 H7）：完整日志只存工作目录；进入 debug 档日志桶的
  是按题集 manifest `log_policy: raw|sanitized` 处理后的版本（见
  4.2）。净化去行号、去源路径、去断言原文，保留 failure class 与
  信号级摘要；净化在打包前由确定性代码执行，模型拿不到未净化原文。
- 波形：默认不产出；`trace=True` 时只允许文本抽取进日志桶/记忆，
  原始 VCD/FST/FSDB 永不进模型与记忆（既有纪律不变）。

### 3.4 MCP 与 CLI

- MCP 新工具 `sim_run`（参数同 SimRequest：只选 `case_id/test_id`，
  返回 SimResult 摘要+日志引用，不回传完整日志正文，避免工具结果截断；
  日志经 debug 档日志桶按 `log_policy` 净化后进入下一轮打包）与
  `sim_doctor`。
- CLI：`--sim-run --case <case_id> --test <test_id>`，与 MCP 同实现；
  CLI 同样不接受原始 top/defines（人工调试需改注册清单，不开后门）。
- 与任务联动与单一写者（审查 M1）：轮次唯一写者是 harness 循环——
  只有 harness 在轮次边界写轮次计数与 tried/rejected 等任务字段。
  `sim_run` 传 `task_id` 时只写 sim 计数（次数、时长、最近签名），
  不写轮次、不自动 `task_update` 结果字段，杜绝与 harness 显式 update
  重复计轮。sim 次数/时长单列，不混 token 账。
- 单轮上限同步拒绝（审查 H5）：`sim_run` 执行前先查第 5 节 limits 的
  单轮维度（`sim_runs_per_round`、`sim_seconds_total`、
  `tool_calls_per_round`），超限同步拒绝并返回 `budget_exhausted`
  （含已用量与上限），不先跑后判。判定与扣账同一写者加锁原子完成
  （预扣→运行→结算），并行（D2）时不双花。
- opensim 迁移：opensim 的 run/regress 改为调用运行器，保留其 DUT
  profile 与金测试；closed-loop 冻结为历史原型，不再扩展，新闭环走
  harness + MCP（已确认决策 D3）。

### 3.5 opensim 进 CI

- ci.yml 增加 Verilator 安装步（apt，版本以 runner 可用为准并在日志打印）
  与 4 个 opensim 模块；workflow 文件 Muse 无权限改，备好整份文件由
  艾伦手动粘贴（既有流程）。
- CI 时长预算：已确认决策 D4——先同 job，CI 时长超 5 分钟再拆独立
  job 并行。

验收：三工具各一条自写小模块冒烟（pass/fail/compile_error/timeout/
tool_missing 五种状态全覆盖单测）；判定防伪造单测（RTL 打印标记串被
拒、三方不一致标 error、未注册 case/test/defines 被拒）；签名稳定性
单测 + 同一失败重复运行签名比对；补丁原子化单测（应用失败整轮丢弃、
patch stack 可重放）；MCP smoke 扩展；opensim 4 模块进 CI 且绿；
原 15 模块不回归。

## 4. 第 2 步：注入 bug 题集与闭环评测

### 4.1 自写小模块（起步）

艾伦已定：先自写小模块跑通链路，再上 OpenTitan。已确认决策 D9：
counter/FIFO/UART 先行跑通链路，后补 SPI 与已有 i2c_lite。模块清单
（每个含规格短文、RTL、testbench、金测试集、manifest 注册
case/test/defines 白名单与 `log_policy`）：

| 模块 | 覆盖点 | 规模 |
|---|---|---|
| counter（可编程分频/溢出中断） | 时序、溢出边界 | ~80 行 |
| sync FIFO | 满/空指针、同时读写 | ~120 行 |
| UART TX/RX 简化版 | 状态机、波特率计数、帧错误 | ~200 行 |
| SPI slave 简化版 | 移位、片选边沿、模式 | ~150 行 |
| i2c_lite_target（已有） | 地址 ACK、clock stretch | 已有 |

规格短文进索引语料，闭环打包能检索到；testbench 判定确定性
（自检+标记输出），不靠模型自评。

### 4.2 bug 注入

- 注入方式：对金 RTL 做单点变异（mutant），每题一个变异，变异清单
  版本化存仓库（题集定义进仓库，变异后 RTL 只在工作副本生成）。
- 变异类型：比较符翻转（==/!=、</<=）、状态机跳转错位、漏清中断/
  漏置标志、位宽截断、复位极性/漏复位、计数差一（off-by-one）、
  握手信号漏拉/多拉、FIFO 满空条件差一。
- 有效性门槛：变异必须被金测试集抓到（至少一条 fail）且金 RTL 全 pass，
  否则该题作废——抓不到的变异测的是 testbench 不是模型。
- 难度分层：L1 单点显式（日志直接指到信号）、L2 需读规格推理、
  L3 症状与根因跨模块/跨周期。每层题数起步各 4–6 题。
- 防泄漏（含日志通道，审查 H7）：打包材料不含变异清单与金 RTL diff；
  规格短文不写变异点；评测脚本与题集定义分离，模型侧不可见答案。
  日志本身是泄题通道——编译/仿真日志常带源文件行号、信号名、断言
  原文，可直接指到变异行——故每题 manifest 必须声明
  `log_policy: raw|sanitized`：L1 可 raw；L2/L3 强制 `sanitized`
  （去行号、去源路径、去断言原文，见 3.3），manifest 未声明或
  L2/L3 声明 raw 时题集校验直接拒绝该题。评测报告按层声明所用
  log_policy，不笼统宣称「防泄漏」；`log_policy` 定稿前 A3/A4 不
  产出对外基线报告。

### 4.3 闭环评测协议

- 执行者：dsh headless + MCP（pack debug 档 + sim_run + task 工具），
  模型云端 qwen4-35b-a3b（与现场同名模型，标注云端来源；已确认决策
  D10：主基线 qwen，DeepSeek 系列只作对照组可选，不作主基线，
  结论不可迁移到现场 qwen）；每题独立任务与工作副本，轮次上限用
  第 3 步限停（评测先行时用脚本硬上限，含单轮 sim/工具调用上限）。
- 指标：
  - 修复率：上限内金测试全 pass 的题占比（分层报告，不只报总平均）；
  - 轮次分布：中位/最大轮次，及无进展停的题占比；
  - 主张核查：归档 claim-check 通过率 + 人工抽查根因主张成立率
    （引用存在≠主张成立，闭环测试已有编造先例）；
  - 两本账：pack 预算账（计账 JSONL，只作审计）与 harness 总 token 账
    分开报，sim 次数/时长单列；限停的总 token 判定读 harness 总账
    （见第 5 节，M1 写死口径），报告注明两账各自来源；
  - 补丁质量：改动行数、是否只改工作副本、是否引入回归（第 4 步门禁）。
- 重复性：每题至少跑 2 次报分布，温度固定并记录；单次结果不下结论
  （阶段 0 天花板效应的教训：题太易则指标无区分度，L2/L3 必须能拉开）。
  同一失败两次运行的签名强制比对（H6），不一致的题标注签名不稳定、
  其无进展判定数据作废，不进限停阈值校准样本。
- 报告：题集版本、模型与工具版本、每层 `log_policy`、每题轨迹摘要
  （签名演进、tried/rejected）、失败题归因分类（检索没给材料/主张
  编造/补丁不应用/仿真判定问题/真修不好）。

### 4.4 上 OpenTitan 的条件

满足全部才上：自写题集 L1 修复率稳定、L2 有区分度；限停与回归门禁
已落地；评测脚本一键复跑。OpenTitan 阶段只用其 DV 能在开源工具跑的
子集或自写 testbench 驱动子模块，不声称 UVM/dvsim 可跑；语料与变异
仍限公开代码。

验收：题集 ≥12 题且有效性门槛全过（manifest 含 log_policy 且 L2/L3
为 sanitized）；评测一键跑完出报告；指标分层可比；失败归因齐全。
修复率本身不设及格线——已确认决策 D5：先测基线不定目标，基线后
按层定。

## 5. 第 3 步：限停执行

> 落地状态（A5）：本节契约已实现——`evaluate_stop(state, limits)`
> 纯函数判定（`src/ingest/tasks.py`）、MCP `task_check_stop` + CLI
> `--task-check-stop`（exit 0 continue / 3 stop）同实现、pack/sim_run
> 对已停任务同步拒绝并回 `budget_exhausted` + 停止摘要、续跑仅人工
> CLI `--task-resume`（不注册 MCP、不进 SKILL 工具清单，单测断言）、
> 阈值进 `configs/budget.toml` `[stop]` 段（改阈值不改代码，
> `VERIF_STOP_ENABLED=off` 回到只计账供校准期）。单轮参考值定为
> `sim_runs_per_round=8`、`sim_seconds_total=1800`、
> `tool_calls_per_round=64`（任务级 pack/sim_run 调用计数；注册表
> `[limits]` 设值时优先）。合并顺序仍按第 8 节：A5 在 A4 基线之后
> 合并，基线轮次分布回来后校准阈值、校准前不收紧。dsh 闭环实测
> 三种停各一次仍待现场/评测 harness 接入后补（见验收行）。

- 判定函数 `evaluate_stop(state, limits) -> StopDecision` 纯函数读任务
  状态，limits 覆盖全部维度（审查 H5：只管轮次/token 管不住单轮内
  反复 sim 的时间与费用）：
  - 任务级：轮次（debug 20/locate 10 参考值）、同签名连续 3 轮、
    总 token 2M、sim 连续 timeout 3 次（按 sim_run 调用计，见 3.2）；
  - 单轮级：`sim_runs_per_round`、`sim_seconds_total`（任务累计 sim
    墙钟）、`tool_calls_per_round`，参考值 A5 落地时定并写进配置，
    超限由 sim_run/工具层同步拒绝（见 3.4），不靠轮次边界事后判。
  返回 continue/stop+原因（注明触发维度与已用量）。
- 两本账口径写死（审查 M1）：总 token 判定读 **harness 总账**——
  harness 循环作为轮次与总量的唯一写者，每轮边界把累计 token 写入
  任务状态；pack 计账 JSONL 只作审计与校准样本，不作 stop 判定源。
  harness 未写累计值时 `task_check_stop` 明确报错，不拿 pack 账冒充。
  轮次同样只有 harness 写（见 3.4），sim_run 只写 sim 计数。
- 原子扣账（H5）：判定与扣账同一写者加锁完成（任务状态文件锁或
  等价机制，预扣→运行→结算）；D2 并行开启的前提即此锁落地，
  无锁时配置拒绝开启并行。
- 执行点：harness 循环每轮开始前调用（MCP 工具 `task_check_stop` +
  CLI 同实现）；MCP 服务本身不控制循环，只给判定——与既有分工一致。
  sim_run/pack 在判定 stop 后拒绝新轮次并返回 `budget_exhausted`
  （含原因与状态摘要），除非任务被人工显式续跑。
- 优雅停：停在轮次边界；产出状态摘要（目标、已试/否决、当前签名、
  续跑记录、下一步建议）进任务状态，可归档为未完成结论（标注未解决，
  不冒充 conclusion 成功）。
- 续跑权收口（审查 H4 + 已确认决策 D6，同一道闸的两面）：
  `task_resume` **不进模型工具面**——不注册为 MCP 工具、不出现在
  SKILL 工具清单，仅 CLI 或带外人工确认可调用，模型无自我续命通道。
  续跑显式加额度（轮次/token 增量），状态记录发起者、次数、原因并
  进 stop 状态摘要；人工续跑不重置失败签名计数（防绕过无进展判定），
  只加额度。
- 默认开关：限停默认开启但阈值取参考值；可配置关闭（回到只计账），
  配置进 `configs/budget.toml` 新段或环境变量，非法值明确报错。
  现场两周计账数据回来后校准阈值，校准前不收紧。
- 硬杀仅用于失控进程（sim 超时、工具挂死），不用于任务级停止。

验收：判定函数单测全分支（含单轮三维度）✓（`tests/test_task_state.py`
StopEnforcementTest，CI 门禁内）；dsh 闭环实测触发无进展停、轮次停、
单轮 sim 上限拒绝各一次——待 A4 harness 接入后补，云端已以
pack/sim 拒绝单测覆盖同路径；模型工具清单无 `task_resume` 的断言
单测 ✓（MCP 工具表 + SKILL 文本，`tests/test_mcp_budget_tiers.py`）；
人工 CLI 续跑后可继续且签名计数不重置 ✓；并行扣账无双花单测 ✓
（reserve_round/reserve_sim 多线程）；关闭限停时行为与阶段 6 一致 ✓。

## 6. 第 4 步：回归门禁

- 相关集选择：改动文件 → 模块 → testbench 映射表（题集/项目自带清单
  `regress.toml` 或等价），无映射时跑全量金测试并标注。选择逻辑确定性，
  不由模型决定跑哪些；映射表、题集 manifest、构建文件对模型只读
  （补丁正向白名单覆盖，见第 7 节 H3），模型改映射表缩小相关集的
  路径在补丁层即被拒绝。
- 门禁语义：目标测试 pass 且相关集无新增 fail 才算修复；新增 fail 记
  回归签名进任务状态，下一轮打包带回归日志（debug 日志桶）。
- 结果入账：回归清单、每条 pass/fail、时长进任务状态与归档结论；
  claim-check 覆盖「已修复且无回归」主张（引用回归日志行）。
- 成本控制：相关集规模上限与并行度可配置；超时单条标记不拖垮整集。

验收：注入「修好目标、弄坏邻居」的案例被门禁抓到；归档结论含回归
证据引用；评测报告新增回归率指标。

## 7. 安全与边界

- 模型改 RTL 范围（审查 H3：正向白名单，不用文件级黑名单）：只改
  工作副本，且补丁目标仅允许题集 manifest 声明的 RTL 目录下
  `.v/.sv` 文件；其余一律拒绝——包括 testbench、规格、`regress.toml`、
  题集 manifest、Makefile/编译脚本、`$readmemh` 数据文件、`include`
  文件（只读）。补丁格式 SEARCH/REPLACE 或 unified diff，应用前校验
  白名单、改动文件数与行数上限（已确认决策 D7：≤3 文件、≤200 行，
  超限拒绝并要求拆小）；应用原子化（M5，见 3.2）；diff 全文留档供
  人工审查，合并回原树永远人工执行。
- 执行安全：运行器不执行模型给的任意 shell 命令，只跑白名单工具与
  固定参数构造；运行参数只取注册枚举（H2）；判定标记防伪造（H1）；
  testbench/RTL 中的 `$system` 等危险构造在编译前扫描并拒绝
  （已确认决策 D8 方向：由黑名单升级为 system task 白名单，细则随
  A1 按审查 M3 落地，见第 10 节；落地前黑名单扫描只是纵深防御，
  不作安全边界宣称）；工作目录隔离、超时杀进程组、日志大小上限。
- 权限面收口汇总：模型可调工具 = pack/sim_run（只选 id）/task 读写
  （不含 resume）；续跑、注册清单修改、合并回原树均为人工带外动作。
- 数据边界：云端只喂公开/自写语料；公司规格、RTL、真实日志不进
  DashScope 与云端 dsh；现场闭环在研发网内，模型为本地 qwen。
- 停止权：确定性代码判定，模型自报轮次/用量不作数（既有原则）。
- 诚实报告：模板/脚本回退不记模型成功；claim-check 警告不阻断但
  必须显式呈现；评测失败题不删、不挑。

## 8. PR 切分与顺序

| PR | 内容 | 依赖 |
|---|---|---|
| A1 | simrun 运行器 + MCP sim_run/sim_doctor + CLI + 单测 | 无 |
| A2 | opensim 迁移到运行器 + ci.yml 备文件（手动粘贴） | A1 |
| A3 | 自写模块题集（5 模块+变异清单+有效性校验） | A1 |
| A4 | 闭环评测脚本 + 首轮基线报告（云端） | A1+A3 |
| A5 | 限停判定+执行+续跑 | 阶段 6（已有） |
| A6 | 回归门禁 | A1+A3 |

每 PR 批量 3 次授权、CI 门禁、合并等艾伦批准。A5 可与 A3/A4 并行
准备但合并顺序在 A4 基线之后（基线需无限制轮次分布才知阈值是否合理，
评测脚本硬上限除外）。H1–H5 契约在 A1/A5 实现中直接落地，不另设
补丁 PR；A3/A4 在 H7 `log_policy` 定稿（本稿已定）前不产出对外
基线报告。

## 9. 已确认决策（D1–D10，艾伦 2026-12-16 按推荐确认）

- D1 模块命名与位置：`src/simrun/` 独立于 ingest/opensim。
- D2 sim 并发：默认串行，配置可开并行（现场并发压力在模型侧，sim
  串行不放大 KV 压力）；开并行以原子扣账/单一写者加锁落地为前提
  （H5，见 3.2/第 5 节）。
- D3 opensim closed-loop 去留：冻结为历史原型，新闭环走 harness+MCP，
  文档标注。
- D4 CI 拆 job：先同 job，时长超 5 分钟再拆。
- D5 修复率目标：先测基线不定目标，基线后按层定。
- D6 续跑重置签名计数：不重置，只加额度；与 H4 续跑权收口（不进
  模型工具面）是同一道闸的两面。
- D7 补丁上限：≤3 文件/≤200 行，超限拒绝并要求拆小。
- D8 `$system` 扫描：方向由黑名单升级为 system task 白名单（审查
  M3 取代原黑名单推荐）；白名单细则随 A1 落地（第 10 节），落地前
  编译前拒绝含 `$system/$fopen` 写路径的源码（testbench 白名单例外
  需显式配置），且不把黑名单扫描宣称为安全边界。
- D9 题集模块清单：counter/FIFO/UART/SPI + 已有 i2c_lite，先 3 个
  （counter/FIFO/UART）跑通再补。
- D10 评测模型：云端 qwen4-35b-a3b 与现场同名作主基线，DeepSeek
  系列只作对照组可选，不作主基线（结论不可迁移到现场 qwen）。

## 10. 未吸收清单（随 A1 落地/待办，不在本稿契约内）

以下审查意见未吸收进正文契约，实现时按此清单落地，落地后回写本稿：

随 A1 落地（中严重度）：

- M2 路径守卫防符号链接/硬链接：拒绝 symlink/硬链接、`O_NOFOLLOW`、
  canonical realpath 前缀比较，补丁目标复用同一函数。
- M3 system task 白名单（D8 升级细则）：白名单 system task + 禁
  DPI-C + include 限副本内 + 进程沙箱（rlimit/降权/无网），明示
  扫描只是纵深防御。
- M4 SimResult 结构：加 `tool_version`，路径改相对路径 + 句柄 id，
  不回传宿主绝对路径。
- M6 回归门禁基线：基线快照版本化、flaky 隔离；target set 由题集
  manifest 给出且模型不可见；明确 timeout/tool_missing 计 fail
  还是 skip。
- M7 opensim 衔接：closed-loop 加 import 警告并隔离测试；ci.yml
  变更作为 A2 合并阻塞项，防新代码在旧门禁下变绿。

待办（低严重度，不阻塞 A1）：

- L1 归档「未完成结论」承载类型：加 `unresolved` 字段或类型。
- L2 题数口径：写明临时题数与补齐计划（验收 ≥12 题 vs D9 先
  3 模块、L1–L3 各 4–6 题的排期）。
- L3 `data/simrun/` GC：按 task 保留最近 N 轮、归档压缩。
- L4 评测成本上限：单题成本上限与整体预算熔断。
- L5 `trace=True` 抽取字段白名单并按层配置。
