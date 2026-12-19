# MCP server: Claude Code and DeepSeek Harness

The verification assistant is a **local, air-gapped stdio MCP server**. It wraps the existing ingest index, budget packer, and verification memory. It never calls Claude, DeepSeek, or any cloud model, and it makes no outbound API or embedding requests.

The host (Claude Code or DeepSeek Harness) is only a UI/tool runner. After `pack_context` returns, the harness must send the packed retrieved text, packed memory text, and its own instructions (kept within the reserved 6K instruction bucket at 32K input) to a **locally deployed qwen4-35b-A3B** (MoE; the name indicates about 3B active parameters). This repository does not invoke that model in phase 1. Earlier qwen3.8-27b results, including the frozen DSH cloud stand-in, are historical comparison only and must not be carried over.

## Start the server (stdio)

From the repo root:

```bash
cd /path/to/verif-assistant
./scripts/verif-mcp
```

Or:

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m verif_mcp
```

The process speaks MCP over stdin/stdout (Content-Length framed JSON-RPC). Logs go to stderr only. Environment (all optional):

| Variable | Default |
| --- | --- |
| `VERIF_ROOT` | repository root (resolved from the package or the wrapper script) |
| `VERIF_INDEX` | `data/index/i2c_chunks.jsonl` under `VERIF_ROOT` |
| `VERIF_MEMORY` | `data/memory/verif_memory.jsonl` under `VERIF_ROOT` |
| `VERIF_TASKS_DIR` | `data/tasks` under `VERIF_ROOT` (stage 6 task state, not version-controlled) |
| `VERIF_SIMRUN_REGISTRY` | `configs/regress.toml` under `VERIF_ROOT` (A1 registered sim cases) |
| `VERIF_SIMRUN_DIR` | `data/simrun` under `VERIF_ROOT` (A1 isolated sim work dirs, not version-controlled) |

No Python MCP SDK is required (stdlib only). There is nothing to `pip install` for the server itself.

## Tools

- `search_chunks` — lexical search over the cited chunk index
- `pack_context` — retrieve + pack to a budget tier (`tier`: `lookup`/`locate`/`debug`, optional); attaches memory when the store file exists
- `pack_context_stepwise` — first pack as above, then follow-up packs derived from cited first-pack evidence (same per-pack budgets; does not raise defaults or stuff the first pack)
- `memory_search` / `memory_write` / `memory_list` — verification memory (waveforms such as FSDB/VPD/VCD are rejected)
- `memory_ingest_log` — parse a VCS compile/sim log or Verdi-exported failure text into cited `tool_result` items
- `task_create` / `task_get` / `task_list` / `task_check_stop` — stage 6 task-level state plus A5 stop enforcement (below); `task_update` / `task_archive` / `task_resume` are deliberately not MCP tools (B3a H9: harness/CLI only)
- `memory_search_similar` — recall similar past failures by class/fingerprint (C2 preparation on sample logs; real-log C2 is an on-site calibration in the research network, see [offline-deploy.md](offline-deploy.md) section 4.3, and log bodies must not leave the intranet)
- `sim_doctor` — report Verilator/Icarus/cocotb availability and versions plus the registry path; missing tools are explicit
- `sim_run` — run one registered sim case/test from `configs/regress.toml` (debug-loop A1, below)
- `gen_spec_check` / `gen_gate` / `gen_register` — direction B B1 design-generation pipeline (below)
- `get_budget` — show the three-tier table, the effective default tier / `max_tier` ceiling, the bucket split for the requested tier, and the output reserve

Locked budget: default `lookup` 32K input (~20K retrieved, 6K memory, 6K instructions), bare `input_budget` cap 64K, output reserve not consumed by packing, citations on every packed item. The official 1M context of qwen4-35b-A3B does not change those budgets. Do not fill the 1M window. Stepwise follow-up packs are sent one at a time and are never concatenated.

Budget tiers (stage 3 MCP exposure): `pack_context`, `pack_context_stepwise`, and `get_budget` accept an optional `tier` parameter (`lookup` 32K default, `locate` 64K, `debug` 128K). `debug` is the only tier above the bare-budget 64K cap and must be requested explicitly; 128K is a hard top no configuration can raise. Configuration priority is code defaults < `configs/budget.toml` (`default_tier` / `max_tier` only, bucket ratios are not exposed) < `VERIF_BUDGET_TIER` / `VERIF_BUDGET_MAX_TIER` environment variables < the MCP `tier` parameter (or CLI `--tier`). Requests above `max_tier` downgrade and are marked `tier_capped` in the result instead of failing; invalid tier names or config fields are errors naming the field. `get_budget` with no arguments returns the tier table plus the effective default/`max_tier`; with `tier` it returns that tier's bucket split. With no configuration and no `tier`, behaviour is unchanged. The debug log bucket (32K, stage 4) is filled by `pack_context` / `pack_context_stepwise` log inputs: `log_file` (or `log_files`), `log_text`, or `log_item_ids` (existing verification-memory items), with `log_kind` `auto`/`vcs_compile`/`vcs_sim`/`verdi_text`. Logs go through the same parser/classification as `memory_ingest_log`; the structured header and fatal/error/warning evidence windows pack first, remaining lines after, every segment cited `path:start-end`. Results report `reserved_log_tokens`, `packed_log_tokens`, `unused_log_tokens`, `packed_log_items`, `log_citations`, and — when the bucket overflows — `log_truncated: true` with `dropped_log_items` (nothing is dropped silently). Raw waveforms (FSDB/VPD/VCD/…) are rejected before opening, as in memory writes. Log inputs require `tier=debug` (lookup/locate keep logs in verification memory via `memory_ingest_log`); if a site `max_tier` downgrades a debug request, the pack still succeeds with `tier_capped: true` and the log segments are reported dropped. `debug` with no log input leaves the bucket empty and reports it honestly. CLI equivalent: `--pack --tier debug --log-file <path>` (repeatable; `--log-item-id` for memory items). Logs may contain intranet paths — they must not leave the research network.

Usage accounting (stage 5, observe-only): every pack (CLI, MCP, stepwise) appends one JSONL record to `data/accounting/pack_usage.jsonl` under the repo root — timestamp, entrypoint (`cli`/`cli-stepwise`/`mcp`/`mcp-stepwise`/`library`), requested/effective tier, `tier_capped`/`budget_clamped`, input budget, per-bucket budget vs used tokens, and the log-truncation flag. Records contain counts and flags only, never question/log/memory text. Accounting is on by default; `VERIF_ACCOUNTING=off` (or CLI `--no-accounting`) disables it, `VERIF_ACCOUNTING_PATH` moves the file, and an invalid `VERIF_ACCOUNTING` value is an error naming the variable. A write failure never fails the pack: results carry `accounting_recorded` and `accounting_warning` instead. `get_budget` reports the accounting state under `accounting`. After roughly two weeks of observation, `python -m ingest.cli --accounting-report [PATH]` prints the tier mix, token totals/mean/peak, capped/clamped counts, log truncation rate, and per-day totals; align that window with vLLM running/waiting requests, KV-cache use, TTFT percentiles, and prefix-cache hit rate before deciding on any debug concurrency cap (design 5.4). This repo implements no rate limiter; peak-time control stays `VERIF_BUDGET_MAX_TIER` downgrade.

Task-level state, accounting and stop enforcement (stage 6 + debug-loop A5): long-running tasks keep one JSON state file per task in `data/tasks/<task_id>.json` (not version-controlled; `VERIF_TASKS_DIR` overrides) with goal, tier, tried/rejected approaches and reasons, current failure signature, next step, per-round usage, and verification-memory references. `pack_context` / `pack_context_stepwise` accept an optional `task_id`: the bounded task summary (at most 1/3 of the instruction bucket, all rejection reasons kept) returns as `task_summary_text` for the harness instruction bucket, and the pack is recorded as one task round (stepwise counts the first pack only). Round counts, total tokens, consecutive identical failure signatures and consecutive sim timeouts are compared with the reference values (debug 20 rounds, locate 10, same signature 3 rounds in a row, 2M harness total tokens, 3 sim timeouts) and reported as `over_round_budget` / `over_token_budget` / `no_progress` markers in `task_usage`. **Stop enforcement is on by default**: the deterministic `evaluate_stop` judge is exposed as `task_check_stop` for the harness loop controller to call at each round boundary (the server only judges; the harness executes the graceful stop), a stopped decision returns the triggered dimensions with usage vs effective limits plus a `stop_summary` (goal, tried/rejected, current signature, resume records, next step; `unresolved`, never a success conclusion), and `pack_context`/`sim_run` refuse new work for a stopped task with `budget_exhausted`. Thresholds are configurable in `configs/budget.toml` `[stop]` (0 disables one dimension); `[stop] enabled = false` or `VERIF_STOP_ENABLED=off` restores stage-6 observe-only accounting for the site calibration period. The total-token dimension reads the harness ledger in task state (M1), never the pack accounting JSONL; if rounds exist but the harness never wrote its cumulative total (`--task-harness-total`, CLI only), `task_check_stop` errors explicitly instead of substituting the pack ledger. Resume is not a model tool (H4): no MCP resume tool exists and the SKILL tool list omits it; only the human CLI `--task-resume --resume-by <who> --resume-reason <why> --grant-rounds/--grant-tokens/--grant-no-progress-rounds/--grant-sim-timeouts N` grants extra quota, recording initiator/count/reason, and it never resets the same-signature count (D6). Failure signatures are deterministic (tool + failure class + key error/assertion + path, line numbers/timestamps stripped) and reuse the existing failure classification. Round outcomes are written back by the harness as structured deltas (CLI `--task-update`, result plus signature fields); the model never edits the state file directly and has no update/archive/resume tool (H9). A `done` task archives via CLI `--task-archive` into verification memory as a cited `conclusion`; the state file stays and can be cleaned up. `tried`/`rejected` deltas accept an object, an array of objects/text, plain text, or a JSON-encoded string of those (models sometimes JSON-encode the delta; the server parses it, and malformed JSON errors naming the field instead of being stored as text; legacy text-form rows in existing state files are converted on read). Archiving runs a deterministic claim spot check against the chunk index (citation path and line range present in the index, claim-identifier overlap with the cited lines, absence claims contradicted by the cited lines) and records it as `claim_check` on the archived item and the task state; warnings only mark the conclusion `claim_unverified` and never block archiving, and without an index the check is `unchecked` with the reason stated. The check cannot prove a claim true: citation existence does not equal claim truth, so spot-check the claim against the source before archiving. Memory is three layers (design 10.4): the harness owns the generic layer (session, project conventions, preferences), self-built verification memory owns the domain layer (cited conclusions/failures/tool results, MCP is its only entry — never take domain material from harness auto-memory), and task state owns the single-task layer; layers do not copy each other, and raw waveforms / full log bodies live in none of them. CLI equivalents: `--task-create --task-goal ...`, `--task-get/--task-list/--task-update/--task-archive`, and `--pack --task-id <id>` (or `--task-state data/tasks/<id>.json`). Unknown/invalid task ids and corrupt state files are explicit errors, never silently overwritten; state writes are atomic (temp file + rename).

Simulation runner (debug-loop A1, design section 3): `sim_run` takes only `case_id`/`test_id` (plus optional `timeout_s`, which may only shrink the registered cap, and `task_id`). Tool (Verilator/Icarus/cocotb-on-Icarus), top, sources, test entry and defines come from `configs/regress.toml` only; unknown ids and raw top/test/defines fields are rejected, with no default-test fallback. Defines must be in the case `allowed_defines` whitelist, and macros that change functional semantics are rejected even if listed. Sources are copied into an isolated work directory under `data/simrun/` (symlink/hard-link/`..` escapes rejected; the original tree is read-only), compile and sim phases time out separately with a process-group kill, and logs are size-capped with truncation marked. A missing tool returns `tool_missing` naming the requirement; the runner never downgrades to another tool. The verdict marker is produced by a harness-injected wrapper in its `final` block with a per-run nonce; sources are pre-scanned and any marker string, DPI-C import or non-whitelisted system task rejects the run. Pass requires three-way agreement (exit code, `scoreboard.json`, nonce marker); disagreement is `status=error`, never a guessed pass. Testbench contract: the registered top exposes `integer simrun_checks` / `integer simrun_errors` and `$finish`es (see `examples/simrun/counter/`); cocotb tests are ordinary cocotb modules and the scoreboard derives from results.xml. Results carry relative log paths, a capped log excerpt (nonce redacted; sanitized when the registered `log_policy` is `sanitized`), the parsed failure class and a versioned failure signature (`sigv1:...`, jitter-normalized). With `task_id`, the task-level stop is judged first and the single-round caps are pre-charged under lock (registry `[limits]` values win; unset ones fall back to the `[stop]` defaults `sim_runs_per_round=8`, `sim_seconds_total=1800`, `tool_calls_per_round=64` for task-scoped pack/sim calls) and excess or a stopped task returns `budget_exhausted` with reason and stop summary before running; only sim counters are written to task state, never rounds (the harness loop owns rounds and records the outcome out of band). CLI equivalents: `--sim-doctor`, `--sim-run --case <case_id> --test <test_id> [--sim-timeout S] [--task-id ID]` (exit 0 pass, 1 non-pass outcome, 2 usage/registry error). The scan/whitelist is defence in depth, not a sandbox. The injected-bug question set (A2, `questions/`, 18 questions over prog_counter/sync_fifo/uart) is evaluator-side: its manifest/mutations are never packed or exposed as MCP tools, golden smoke cases are registered above, and validity is checked with `python3 -m simrun.questions --validate`. Stop enforcement (A5) is implemented as described above; the evaluation harness (A4) and the regression gate (A6) are not implemented yet.


Design generation (direction B B1, docs/design-gen-design.md section 3): specs are Markdown + machine head in `specs/<spec_id>.md` (interface table is the only interface truth; H7 semantic checklist required). Generated artifacts live only under `gen/<spec_id>/{rtl,tb,assert}/` (positive whitelist, line limits RTL 400/TB 600/assert 200). `gen_gate` runs whitelist -> dangerous-construct scan (before any tool sees untrusted artifacts; RTL/TB denylists incl. `$finish/$fatal`, force/bind/defparam, hierarchical assignment, marker strings, include escape) -> interface alignment (Yosys elaboration port JSON vs spec table) -> Verilator lint -> Yosys synth (no-latch when constrained), each tool isolated with timeout and capped output; tool failure is `error`, design failure is `fail`, with a `sigv1:gen_gate:...` signature. Without a verdict source the result is `static_pass`, never a pass. The sim verdict requires `verdict_source` (gold_tb/human_tb/degraded) plus a `verdict_tb_id` registered in `configs/verdict_tbs.toml`; a generated TB is hard-refused as verdict (H1), and `degraded` never counts as pass. `gen_register` re-runs the gate, refuses unless it passes, and writes the deterministic simrun registry plus audit record under `data/gen/` (not version-controlled). CLI equivalents: `--gen-spec-check/--gen-gate/--gen-register --spec-id ID [--verdict-source S --verdict-tb-id T]` (exit 0 pass/static_pass, 1 gate fail, 2 usage/spec error). Example: `specs/counter_v1.md` + `gen/counter_v1/` + `counter_gold_tb`. B2 generation evaluation is not implemented yet.

Assemble model messages stable-prefix first so vLLM prefix caching can reuse the prefix: system prompt, then verification memory (`memory_text`), then retrieved context (`retrieved_text`), then the debug failure log (`log_text`, the most volatile content), with the user question last. Pack results carry this as `assembly_order`; when packs are exported to files, `pack_files` is listed in the same order. Pack contents and citations are unchanged, only the concatenation order is prescribed.

## Claude Code

A project-scoped `.mcp.json` already lives at the repo root. If you start Claude Code in this directory, it should offer a `verif-assistant` stdio server that runs `./scripts/verif-mcp`.

To add it yourself:

```bash
claude mcp add --transport stdio --scope project verif-assistant -- ./scripts/verif-mcp
```

If the harness working directory is not the repo, use an absolute path to the wrapper (see `configs/mcp/claude_desktop_config.snippet.json`). Claude Desktop uses the same `mcpServers` object in `claude_desktop_config.json` (for example `~/.config/Claude/claude_desktop_config.json` on Linux).

This server does not need an Anthropic API key. Configure Claude Code / the company harness so the *model* it chats with is local qwen4-35b-A3B, not a cloud Claude endpoint.

## DeepSeek Harness

DeepSeek Harness 0.2.2-rc.5 bundles `@modelcontextprotocol/client` 2.2.0, which writes newline-delimited JSON on stdio. `scripts/verif-mcp` still speaks Content-Length framing, so pointing DSH at that script directly makes `initialize` time out. Register `scripts/dsh-mcp-ndjson-bridge.py` instead. The bridge translates the two framings and does not change the server. Claude Code and the repo-root `.mcp.json` keep calling `scripts/verif-mcp` directly.

Full install, registration, and the live `pack_context` call are in [dsh-deploy.md](dsh-deploy.md). How to call `pack_context` and assemble the model messages is in [.agents/skills/verif-assistant/SKILL.md](../.agents/skills/verif-assistant/SKILL.md) (Claude Code reads it through `.claude/skills`). Example configs, with `/ABSOLUTE/PATH/TO/verif-assistant` placeholders only:

- `configs/mcp/deepseek-harness.mcp.json`
- `configs/mcp/deepseek-harness.cordis.patch.yml` (pin `@deepseek-ai/dsh-mcp-client` to `dsh --version`)

If a later DSH client speaks Content-Length, point those examples back at `scripts/verif-mcp` and skip the bridge. Tool names typically look like `mcp__verif-assistant__pack_context`.

The DeepSeek *model* must also be replaced, in the company offline environment, with local qwen4-35b-A3B. Do not let the harness call `api.deepseek.com`. A short install reminder is in [offline-deploy.md](offline-deploy.md) section 3.3; a networked wiring test does not replace that offline smoke. See below.

## Local Qwen endpoint (harness-side)

Set these on the harness, not as required env for this MCP server:

```bash
export QWEN_BASE_URL=http://127.0.0.1:8000/v1
export QWEN_MODEL=qwen4-35b-A3B
```

A copy lives in `configs/mcp/qwen.env.example`. The exact DSH / Claude Code field names for a custom OpenAI-compatible backend vary by version; use whatever “base URL + model name” setting your harness documents, pointed at the local server.

`src/verif_mcp/qwen_client.py` is an optional, off-by-default helper that would POST to `QWEN_BASE_URL`. The MCP server and the default smoke test never import or call it.

## Smoke test (no Claude Code or DeepSeek required)

```bash
cd /path/to/verif-assistant
PYTHONPATH=src python3 -m verif_mcp.smoke
```

This spawns the stdio server and calls `initialize`, `tools/list`, `search_chunks`, `pack_context` (`target clock stretching`), `memory_write` (a tiny conclusion), a rejected `.fsdb` `memory_write`, a rejected `.fsdb` `memory_ingest_log`, one sample-log `memory_ingest_log`, and a second `pack_context` (`i2c_target_stretch_timeout`) that must recall that log. `tools/list` must include `pack_context_stepwise`, `memory_ingest_log`, and the `tier` parameter on `pack_context` / `pack_context_stepwise` / `get_budget`; the smoke test also calls `get_budget`, packs once at `tier=debug` with the sample sim log in the log bucket (citations checked), checks a waveform `log_file` is rejected, checks an invalid tier is rejected, verifies stage 5 accounting records land in a temp file with `entrypoint=mcp`, and exercises the stage 6/A5 task tools (create, pack with `task_id` counting one round, update with a failure signature, `task_check_stop` continue decision, list, unknown-task rejection, archive into the temp memory store, and an assertion that no resume tool is exposed; task state also lands in the temp dir, never the repo `data/`), and the A1 sim tools (`sim_doctor`, unregistered-case and raw-top rejection, and the registered counter/icarus_smoke case, which passes when Icarus is present and reports `tool_missing` otherwise; sim work dirs also land in the temp dir). It does not call `pack_context_stepwise` or `memory_search_similar`. It uses a temporary copy of the memory store and does not call a model.
