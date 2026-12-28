# chip-verify-assistant

[中文](README.md)

[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A chip verification assistant for the local model `qwen4-35b-A3B`.

## Overview

The R&D network is offline. A local small model cannot take in the full specs, RTL, testbench, and failure logs at once, and answers must match a source and must not be fabricated.

This repository uses layered retrieval and verification memory to pack materials into a fixed budget, each item with a path and line number. Direction A adds simulation verdicts, task state, and stop limits on top of that. Direction B is working on generation from specs to RTL / TB / assertions, and on the debug loop after a generation failure.

The runtime points only at the local model. Indexing, packing, verification memory, and MCP tools all run on the local machine, with no internet access and no cloud embeddings. The cloud is used only for wiring and baselines on public corpora; those conclusions do not replace offline acceptance on the R&D network. Historical `qwen3.8-27b` results must not be carried over as a pass for local `qwen4-35b-A3B`.

## Getting started

CLI commands on the repository samples: [docs/cli-quickstart.md](docs/cli-quickstart.md). Offline deploy and layered acceptance: [docs/offline-deploy.md](docs/offline-deploy.md). Usage on a real company project: [docs/usage-guide.md](docs/usage-guide.md).

## Current progress

The debug loop is closed in the repository: it can retrieve cited materials under a fixed budget, run registered simulations, check the debug flow with self-written small questions, and stop when limits are exceeded. Details: [docs/debug-loop-design.md](docs/debug-loop-design.md).

On design generation: the flow from specs to RTL, testbench, and assertions is connected, and a generation failure can enter repair by rule. Formal evaluation on the frozen question set has been run; on 2026-12-20 the two harder groups were rerun under the updated question-set checksum. These are evaluations on public corpora. First-pass success is still rare. They do not mean generation is reliable, and they are not on-site acceptance on the R&D network. Details: [docs/design-gen-design.md](docs/design-gen-design.md), [docs/design-gen-b3-design.md](docs/design-gen-b3-design.md), [docs/test-sets-and-methods.md](docs/test-sets-and-methods.md).

The generation flow also has multi-step collaboration: dispatch and receipt, failure records, review comments, debug assistance, and queueing by context usage. So far this has only been checked in the repository with prewritten cases. No model was called, and it is not connected to real subtask dispatch or on-site tools. This cannot be treated as a tested capability.

On persistent sessions: the repository now has deterministic constraints for generation tasks, and a local Claude Code runtime. Constraints default to off, or to recording without blocking. Repository checks use only prewritten cases and do not call a model. The formal ablation and form-comparison runs have not started. Real harness, MCP, and GPU dispatch wiring has not been verified. This cannot be treated as a tested capability, and it is not on-site acceptance on the R&D network. Details: [docs/persistent-session-formal-run-test-plan.md](docs/persistent-session-formal-run-test-plan.md), [docs/persistent-session-a0-ablation-preregistration.md](docs/persistent-session-a0-ablation-preregistration.md), [docs/persistent-session-c2-form-compare-preregistration.md](docs/persistent-session-c2-form-compare-preregistration.md), [tools/claude-code-persistent/README.md](tools/claude-code-persistent/README.md).

On OpenCode ACP: a separate stdio JSON-RPC adapter opens named persistent sessions, logs turns plus token/cache metrics, and can attach the `verif-assistant` MCP over stdio or a loopback HTTP wrapper. Repository checks use only a mock ACP server. They do not start real OpenCode, and they are not on-site MCP/GPU wiring. Details: [tools/opencode-acp-persistent/README.md](tools/opencode-acp-persistent/README.md).

On-site work on the R&D network is not finished: offline deploy, and official 4.2 on a company module; C2 calibration on real VCS/Verdi text logs; and a rerun of the three OpenTitan I2C questions (4.1) on local `qwen4-35b-A3B`. Deploy and acceptance criteria: [docs/offline-deploy.md](docs/offline-deploy.md).

## Documentation

### Getting started and deploy

- [docs/cli-quickstart.md](docs/cli-quickstart.md): CLI commands on the repository samples
- [docs/usage-guide.md](docs/usage-guide.md): usage on a real company project
- [docs/offline-deploy.md](docs/offline-deploy.md): offline deploy and layered acceptance
- [docs/dsh-deploy.md](docs/dsh-deploy.md): DeepSeek Harness install and MCP wiring
- [docs/mcp.md](docs/mcp.md): MCP service, tool list, and notes
- [tools/claude-code-persistent/README.md](tools/claude-code-persistent/README.md): local Claude Code persistent-session runtime notes
- [tools/opencode-acp-persistent/README.md](tools/opencode-acp-persistent/README.md): OpenCode ACP persistent-session adapter notes
- [docs/ci.md](docs/ci.md): CI dependencies, test list, and local verification
- [.agents/skills/verif-assistant/SKILL.md](.agents/skills/verif-assistant/SKILL.md): packing and answering rules for the model

### Architecture and design drafts

- [docs/budget-tiers-design.md](docs/budget-tiers-design.md): budget tiers
- [docs/debug-loop-design.md](docs/debug-loop-design.md): Direction A debug loop
- [docs/debug-loop-design-appendix-vcs-traceweave.md](docs/debug-loop-design-appendix-vcs-traceweave.md): VCS / Verdi / TraceWeave seam (not implemented yet)
- [docs/design-gen-design.md](docs/design-gen-design.md): Direction B design generation
- [docs/design-gen-b3-design.md](docs/design-gen-b3-design.md): B3 generation plus debug loop
- [docs/eval-pyramid-implementation.md](docs/eval-pyramid-implementation.md): how layered evaluation is implemented

### Module topics

- [docs/html-ingest.md](docs/html-ingest.md): HTML spec ingest
- [docs/log-ingest.md](docs/log-ingest.md): writing text logs into verification memory
- [docs/pack-recall.md](docs/pack-recall.md): packing gaps and stepwise evidence gathering
- [docs/simrun.md](docs/simrun.md): simulation runner and injected-bug question-set summary
- [questions/README.md](questions/README.md): debug-loop injected-bug question set
- [eval/b3/README.md](eval/b3/README.md): B3 frozen evaluation question set
- [docs/opensim.md](docs/opensim.md): open-source simulation prototype (does not replace line A / C2 / VCS)

### Acceptance and plans

- [docs/acceptance-i2c.md](docs/acceptance-i2c.md): historical packing records for the three OpenTitan I2C questions
- [docs/test-sets-and-methods.md](docs/test-sets-and-methods.md): test sets, run methods, and existing results
- [docs/persistent-session-formal-run-test-plan.md](docs/persistent-session-formal-run-test-plan.md): persistent-session formal-run plan (not started)
- [docs/persistent-session-a0-ablation-preregistration.md](docs/persistent-session-a0-ablation-preregistration.md): persistent-session ablation preregistration
- [docs/persistent-session-c2-form-compare-preregistration.md](docs/persistent-session-c2-form-compare-preregistration.md): persistent-session form-comparison preregistration
- [docs/dev-plan.md](docs/dev-plan.md): later plan and on-site remaining work

## License

MIT License. Full text: [LICENSE](LICENSE). Third-party attribution: [NOTICE](NOTICE).
