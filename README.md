# chip-verify-assistant

[English](README.en.md)

[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向本地模型 `qwen4-35b-A3B` 的芯片验证助手。

## 概述

研发网离线。本地小模型一次塞不下全量规格、RTL、testbench 和失败日志，答案又必须能对上出处，不能编造。

本仓库用分层检索和验证记忆，把材料压进固定预算，每条都带路径和行号。方向 A 在此之上加了仿真判定、任务状态和限停。方向 B 在做规格到 RTL / TB / 断言的生成，以及生成失败后的调试闭环。

运行时只指向本地模型。索引、打包、验证记忆和 MCP 工具都在本机完成，不访问外网，不做云端 embedding。云端只用公开语料做接线和基线，结论不替代研发网离线验收。历史 `qwen3.8-27b` 结果不得结转为本地 `qwen4-35b-A3B` 的通过。

## 上手

仓库样例上的 CLI 命令见 [docs/cli-quickstart.md](docs/cli-quickstart.md)。离线部署与分层验收见 [docs/offline-deploy.md](docs/offline-deploy.md)。公司真实项目的使用说明见 [docs/usage-guide.md](docs/usage-guide.md)。

## 当前进度

调试闭环在仓库里已经收口：能按固定预算取出带出处的材料，能跑登记过的仿真，能用自写小题检查排错流程，超出限额会停下来。细节见 [docs/debug-loop-design.md](docs/debug-loop-design.md)。

设计生成这边：从规格生成 RTL、testbench 和断言的流程已经接通，生成失败后可以按规则进入修复。冻结题集上的正式评测已经跑过；2026-12-20 又在更新后的题集校验值下，把较难的两组题重跑了一遍。这些是公开语料上的评测，一次通过仍然很少，不能当成生成已经可靠，也不能当成研发网现场验收。细节见 [docs/design-gen-design.md](docs/design-gen-design.md)、[docs/design-gen-b3-design.md](docs/design-gen-b3-design.md)、[docs/test-sets-and-methods.md](docs/test-sets-and-methods.md)。

生成流程里还接上了多步协作：派单和收单、失败记录、审查意见、调试协助，以及按上下文占用排队。目前只在仓库里用预先写好的用例做过检查，没有调用模型，也没有接到真实的子任务派发和现场工具。这不能当成已经测过的能力。

持久会话这边：仓库里已经加上生成任务用的确定性约束，以及一份本地 Claude Code 运行环境。约束默认关闭，或者只记录、不拦截。仓库检查只用预先写好的用例，没有调用模型。消融和形态对照的正式跑还没开始。真实的 harness、MCP 和 GPU 派单接线还没验证。这不能当成已经测过的能力，也不能当成研发网现场验收。细节见 [docs/persistent-session-formal-run-test-plan.md](docs/persistent-session-formal-run-test-plan.md)、[docs/persistent-session-a0-ablation-preregistration.md](docs/persistent-session-a0-ablation-preregistration.md)、[docs/persistent-session-c2-form-compare-preregistration.md](docs/persistent-session-c2-form-compare-preregistration.md)、[tools/claude-code-persistent/README.md](tools/claude-code-persistent/README.md)。

OpenCode ACP 这边：另有一份 stdio JSON-RPC 适配器，用来开命名持久会话、记回合和 token/cache 计量，并可选挂上 `verif-assistant` MCP（stdio 或本机 HTTP 包装）。仓库检查只用 mock ACP 服务，没有启动真实 OpenCode，也没有做现场 MCP/GPU 接线。细节见 [tools/opencode-acp-persistent/README.md](tools/opencode-acp-persistent/README.md)。

研发网现场还没做完：离线部署，以及公司模块上的正式 4.2；真实 VCS/Verdi 文本日志上的 C2 校准；OpenTitan I2C 三题（4.1）在本地 `qwen4-35b-A3B` 上重跑。部署与验收口径见 [docs/offline-deploy.md](docs/offline-deploy.md)。

## 文档

### 上手与部署

- [docs/cli-quickstart.md](docs/cli-quickstart.md)：仓库样例上的 CLI 命令
- [docs/usage-guide.md](docs/usage-guide.md)：公司真实项目的使用说明
- [docs/offline-deploy.md](docs/offline-deploy.md)：离线部署与分层验收
- [docs/dsh-deploy.md](docs/dsh-deploy.md)：DeepSeek Harness 安装与 MCP 接线
- [docs/mcp.md](docs/mcp.md)：MCP 服务、工具列表和注意事项
- [tools/claude-code-persistent/README.md](tools/claude-code-persistent/README.md)：本地 Claude Code 持久会话运行说明
- [tools/opencode-acp-persistent/README.md](tools/opencode-acp-persistent/README.md)：OpenCode ACP 持久会话适配器说明
- [docs/ci.md](docs/ci.md)：CI 依赖、测试列表和本地验证
- [.agents/skills/verif-assistant/SKILL.md](.agents/skills/verif-assistant/SKILL.md)：给模型的打包与作答纪律

### 架构与设计稿

- [docs/budget-tiers-design.md](docs/budget-tiers-design.md)：预算分档
- [docs/debug-loop-design.md](docs/debug-loop-design.md)：方向 A 调试闭环
- [docs/debug-loop-design-appendix-vcs-traceweave.md](docs/debug-loop-design-appendix-vcs-traceweave.md)：VCS / Verdi / TraceWeave 接缝（尚未实现）
- [docs/design-gen-design.md](docs/design-gen-design.md)：方向 B 设计生成
- [docs/design-gen-b3-design.md](docs/design-gen-b3-design.md)：B3 生成加调试闭环
- [docs/eval-pyramid-implementation.md](docs/eval-pyramid-implementation.md)：分级评测怎么落地

### 模块专题

- [docs/html-ingest.md](docs/html-ingest.md)：HTML 规格导入
- [docs/log-ingest.md](docs/log-ingest.md)：文本日志写入验证记忆
- [docs/pack-recall.md](docs/pack-recall.md)：打包缺口与分步取证
- [docs/simrun.md](docs/simrun.md)：仿真运行器与注入 bug 题集摘要
- [questions/README.md](questions/README.md)：调试闭环注入 bug 题集
- [eval/b3/README.md](eval/b3/README.md)：B3 冻结评测题集
- [docs/opensim.md](docs/opensim.md)：开源仿真原型（不替代线 A / C2 / VCS）

### 验收与计划

- [docs/acceptance-i2c.md](docs/acceptance-i2c.md)：OpenTitan I2C 三题的历史打包记录
- [docs/test-sets-and-methods.md](docs/test-sets-and-methods.md)：测试集、跑法和已有结果
- [docs/persistent-session-formal-run-test-plan.md](docs/persistent-session-formal-run-test-plan.md)：持久会话正式跑计划（尚未开跑）
- [docs/persistent-session-a0-ablation-preregistration.md](docs/persistent-session-a0-ablation-preregistration.md)：持久会话消融预注册
- [docs/persistent-session-c2-form-compare-preregistration.md](docs/persistent-session-c2-form-compare-preregistration.md)：持久会话形态对照预注册
- [docs/dev-plan.md](docs/dev-plan.md)：后续计划与现场待办

## License

MIT License，全文见 [LICENSE](LICENSE)。第三方内容归属见 [NOTICE](NOTICE)。
