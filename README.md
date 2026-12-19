# chip-verify-assistant

面向本地模型 `qwen4-35b-A3B` 的芯片验证助手。

规格书、RTL、testbench 和失败日志通常比一次上下文窗口长。本仓库用分层检索和验证记忆，把材料压进固定预算，并给每条材料带上路径和行号。方向 A 在此之上加了仿真判定、任务状态和限停。方向 B 在做规格到 RTL / TB / 断言的生成，以及生成失败后的调试闭环。

运行时只指向本地模型。索引、打包、验证记忆和 MCP 工具都在本机完成，不访问外网，不做云端 embedding。云端只用公开语料做接线和基线，结论不替代研发网离线验收。历史 `qwen3.8-27b` 结果不得结转为本地 `qwen4-35b-A3B` 的通过。

## 当前进度

方向 A（调试闭环）的仓库内工作已收口：预算分档、仿真运行器、注入 bug 题集、限停、patch 栈。设计见 [docs/debug-loop-design.md](docs/debug-loop-design.md)。

方向 B（设计生成）已完成 B1 管线骨架，以及 B3a 接线与分类、B3b 策略与外层、B3c 步级预算与心跳。B3d 评测题集与预注册已冻结在 `eval/b3/`。正式评测 B3e 尚未运行，须另行批准。设计见 [docs/design-gen-design.md](docs/design-gen-design.md)、[docs/design-gen-b3-design.md](docs/design-gen-b3-design.md)。B2 公开语料评测只说明当时门禁和题面的情况，不能当成生成已经可靠。

一期现场仍待完成：研发网本地 `qwen4-35b-A3B` 上的线 A 4.2，以及 C2 真实日志校准。OpenTitan I2C 三题（4.1）也须在该模型上重跑。部署与验收口径见 [docs/offline-deploy.md](docs/offline-deploy.md)。

## 文档

### 上手与部署

- [docs/cli-quickstart.md](docs/cli-quickstart.md)：仓库样例上的 CLI 命令
- [docs/usage-guide.md](docs/usage-guide.md)：公司真实项目的使用说明
- [docs/offline-deploy.md](docs/offline-deploy.md)：离线部署与分层验收
- [docs/dsh-deploy.md](docs/dsh-deploy.md)：DeepSeek Harness 安装与 MCP 接线
- [docs/mcp.md](docs/mcp.md)：MCP 服务、工具列表和注意事项
- [docs/ci.md](docs/ci.md)：CI 依赖、测试列表和本地验证
- [.agents/skills/verif-assistant/SKILL.md](.agents/skills/verif-assistant/SKILL.md)：给模型的打包与作答纪律

### 架构与设计稿

- [docs/budget-tiers-design.md](docs/budget-tiers-design.md)：预算分档
- [docs/debug-loop-design.md](docs/debug-loop-design.md)：方向 A 调试闭环
- [docs/debug-loop-design-appendix-vcs-traceweave.md](docs/debug-loop-design-appendix-vcs-traceweave.md)：VCS / Verdi / TraceWeave 接缝（尚未实现）
- [docs/design-gen-design.md](docs/design-gen-design.md)：方向 B 设计生成
- [docs/design-gen-b3-design.md](docs/design-gen-b3-design.md)：B3 生成加调试闭环

### 模块专题

- [docs/html-ingest.md](docs/html-ingest.md)：HTML 规格导入
- [docs/log-ingest.md](docs/log-ingest.md)：文本日志写入验证记忆
- [docs/pack-recall.md](docs/pack-recall.md)：打包缺口与分步取证
- [docs/simrun.md](docs/simrun.md)：仿真运行器与注入 bug 题集摘要
- [questions/README.md](questions/README.md)：调试闭环注入 bug 题集
- [eval/b3/README.md](eval/b3/README.md)：B3 冻结评测题集（正式评测未跑）
- [docs/opensim.md](docs/opensim.md)：开源仿真原型（不替代线 A / C2 / VCS）

### 验收与计划

- [docs/acceptance-i2c.md](docs/acceptance-i2c.md)：OpenTitan I2C 三题的历史打包记录
- [docs/dev-plan.md](docs/dev-plan.md)：后续计划与现场待办

## License

Apache License 2.0，全文见 [LICENSE](LICENSE)。第三方内容归属见 [NOTICE](NOTICE)。
