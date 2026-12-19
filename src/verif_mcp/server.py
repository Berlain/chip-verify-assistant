"""stdio MCP server (JSON-RPC + Content-Length). Stdlib only; no network, no models."""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any, Callable

from . import __version__

from .tools import VerifTools

PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
DEFAULT_PROTOCOL = "2024-11-05"
SERVER_NAME = "verif-assistant"

# Tool handlers are bound in serve().
ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


def _tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "name": "get_budget",
            "description": (
                "Return the budget-tier table (lookup 32K default, locate 64K, "
                "debug 128K hard top), the effective default tier and max_tier "
                "ceiling, and the bucket split for the requested tier. The "
                "output reserve is not consumed by packing. This server does "
                "not call a model."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "input_budget": {"type": "integer"},
                    "tier": {
                        "type": "string",
                        "enum": ["lookup", "locate", "debug"],
                        "description": (
                            "Budget tier: lookup 32K (default), locate 64K, "
                            "debug 128K (only tier above the bare-budget 64K "
                            "cap). Omit to use configs/budget.toml / "
                            "VERIF_BUDGET_TIER; a site max_tier ceiling "
                            "downgrades and marks tier_capped."
                        ),
                    },
                    "retrieved_budget": {"type": "integer"},
                    "memory_budget": {"type": "integer"},
                    "instruction_budget": {"type": "integer"},
                },
            },
        },
        {
            "name": "search_chunks",
            "description": (
                "Lexical search over the local cited chunk index (specs, RTL, testbench). "
                "Returns ranked hits with path+line citations. Does not pack to a budget."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "k": {"type": "integer", "default": 8, "minimum": 1},
                },
                "required": ["query"],
            },
        },
        {
            "name": "pack_context",
            "description": (
                "Retrieve and pack cited context for a query into a budget tier "
                "(lookup 32K default: ~20K retrieved, 6K memory if the store exists, "
                "6K instructions reserved for the harness; locate 64K; debug 128K). "
                "Returns packed text, citations, tier markers, and assembly_order, "
                "and token stats. With tier=debug, log_file/log_text/log_item_ids "
                "fill the 32K failure-log bucket (cited, importance-truncated, "
                "waveforms rejected). Does not call a model; the harness should send the "
                "packed context to local qwen4-35b-A3B. When VERIF_PACK_DIR is set, the "
                "pack text is written to wrapped workspace files and the tool result "
                "returns stats, complete path:start-end citations, and those paths "
                "instead of inlining retrieved_text (host tool-result limits such as "
                "DSH spill will not drop the pack middle). Pack budgets are unchanged."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "input_budget": {"type": "integer"},
                    "tier": {
                        "type": "string",
                        "enum": ["lookup", "locate", "debug"],
                        "description": (
                            "Budget tier: lookup 32K (default), locate 64K, "
                            "debug 128K (only tier above the bare-budget 64K "
                            "cap). Omit to use configs/budget.toml / "
                            "VERIF_BUDGET_TIER; a site max_tier ceiling "
                            "downgrades and marks tier_capped."
                        ),
                    },
                    "k": {"type": "integer", "default": 128, "minimum": 1},
                    "include_memory": {"type": "boolean", "default": True},
                    "retrieved_budget": {"type": "integer"},
                    "memory_budget": {"type": "integer"},
                    "instruction_budget": {"type": "integer"},
                    "include_text": {"type": "boolean", "default": True},
                    "log_file": {
                        "type": "string",
                        "description": (
                            "Failure-log text file for the debug tier log bucket "
                            "(32K, separately accounted; requires tier=debug; "
                            "raw waveforms FSDB/VPD/VCD are rejected)."
                        ),
                    },
                    "log_files": {"type": "array", "items": {"type": "string"}},
                    "log_text": {"type": "string"},
                    "log_item_ids": {"type": "array", "items": {"type": "string"}},
                    "log_kind": {
                        "type": "string",
                        "enum": ["auto", "vcs_compile", "vcs_sim", "verdi_text"],
                        "default": "auto",
                    },
                    "task_id": {"type": "string", "description": "Optional task id: records this pack as one task round and returns task_summary_text for the instruction bucket. A task at a stop limit refuses the pack with budget_exhausted (see task_check_stop)."},
                },
                "required": ["query"],
            },
        },
        {
            "name": "pack_context_stepwise",
            "description": (
                "Run pack_context for the original query under the locked per-pack "
                "budget, then derive follow-up queries from cited first-pack evidence "
                "(register cross-references, novel headings, distinctive phrases) and "
                "pack each follow-up under the same budgets. The first pack is not "
                "stuffed and defaults are not raised. Returns a trail of step queries "
                "and citations. Does not call a model."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "input_budget": {"type": "integer"},
                    "tier": {
                        "type": "string",
                        "enum": ["lookup", "locate", "debug"],
                        "description": (
                            "Budget tier: lookup 32K (default), locate 64K, "
                            "debug 128K (only tier above the bare-budget 64K "
                            "cap). Omit to use configs/budget.toml / "
                            "VERIF_BUDGET_TIER; a site max_tier ceiling "
                            "downgrades and marks tier_capped."
                        ),
                    },
                    "k": {"type": "integer", "default": 128, "minimum": 1},
                    "include_memory": {"type": "boolean", "default": True},
                    "retrieved_budget": {"type": "integer"},
                    "memory_budget": {"type": "integer"},
                    "instruction_budget": {"type": "integer"},
                    "include_text": {"type": "boolean", "default": True},
                    "log_file": {
                        "type": "string",
                        "description": (
                            "Failure-log text file for the debug tier log bucket "
                            "(32K, separately accounted; requires tier=debug; "
                            "raw waveforms FSDB/VPD/VCD are rejected)."
                        ),
                    },
                    "log_files": {"type": "array", "items": {"type": "string"}},
                    "log_text": {"type": "string"},
                    "log_item_ids": {"type": "array", "items": {"type": "string"}},
                    "log_kind": {
                        "type": "string",
                        "enum": ["auto", "vcs_compile", "vcs_sim", "verdi_text"],
                        "default": "auto",
                    },
                    "max_followups": {"type": "integer", "default": 8, "minimum": 0},
                    "task_id": {"type": "string", "description": "Optional task id: first pack counts as one task round; a stopped task refuses with budget_exhausted."},
                },
                "required": ["query"],
            },
        },
        {
            "name": "memory_search",
            "description": "Lexical search over local verification memory (conclusions, failing cases, tool results).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "k": {"type": "integer", "default": 8, "minimum": 1},
                },
                "required": ["query"],
            },
        },
        {
            "name": "memory_list",
            "description": "List verification-memory items, optionally filtered by type.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "memory_type": {
                        "type": "string",
                        "enum": ["conclusion", "failing_case", "tool_result"],
                    }
                },
            },
        },
        {
            "name": "memory_write",
            "description": (
                "Write a verification-memory item (conclusion, failing_case, or tool_result) "
                "with a required citation (path and line range, or a plain-text from_file). "
                "Raw waveforms (FSDB/VPD/VCD/etc.) are rejected and never stored."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "memory_type": {
                        "type": "string",
                        "enum": ["conclusion", "failing_case", "tool_result"],
                    },
                    "text": {"type": "string"},
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                    "title": {"type": "string"},
                    "tags": {
                        "oneOf": [
                            {"type": "string"},
                            {"type": "array", "items": {"type": "string"}},
                        ]
                    },
                    "symbols": {
                        "oneOf": [
                            {"type": "string"},
                            {"type": "array", "items": {"type": "string"}},
                        ]
                    },
                    "from_file": {"type": "string"},
                    "item_id": {"type": "string"},
                    "sample": {"type": "boolean", "default": False},
                },
                "required": ["memory_type"],
            },
        },
        {
            "name": "memory_ingest_log",
            "description": (
                "Parse a VCS compile log, VCS simulation log, or Verdi-exported "
                "text failure note and write one or more tool_result memory items "
                "with path+line citations. Raw waveforms (FSDB/VPD/VCD/etc.) are "
                "rejected. log_kind defaults to auto-detect. Sample logs are "
                "tagged so they are not treated as confirmed failures."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "from_file": {"type": "string"},
                    "log_kind": {
                        "type": "string",
                        "enum": ["auto", "vcs_compile", "vcs_sim", "verdi_text"],
                        "default": "auto",
                    },
                    "sample": {"type": "boolean", "default": False},
                },
                "required": ["from_file"],
            },
        },
        {
            "name": "memory_search_similar",
            "description": (
                "Recall similar past failures from verification memory by class/"
                "fingerprint, not only lexical overlap. Accepts a query and/or a "
                "text log path (from_file). C2 preparation on sample or public-"
                "format logs; not a substitute for calibrating on desensitized "
                "real company logs. Raw waveforms are rejected. Hits keep path:line "
                "citations."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "from_file": {"type": "string"},
                    "log_kind": {
                        "type": "string",
                        "enum": ["auto", "vcs_compile", "vcs_sim", "verdi_text"],
                        "default": "auto",
                    },
                    "k": {"type": "integer", "default": 8, "minimum": 1},
                },
            },
        },
        {
            "name": "task_create",
            "description": (
                "Create a long-running task state file (data/tasks/<task_id>.json, "
                "not version-controlled): goal, tier, tried/rejected, current "
                "failure, next step, round/token accounting. Stop enforcement "
                "is on by default (debug 20 / locate 10 rounds, same failure "
                "signature 3 rounds, 2M harness tokens, 3 consecutive sim "
                "timeouts; thresholds in configs/budget.toml [stop]): at a "
                "limit the task stops gracefully at the round boundary and "
                "pack/sim_run refuse new work. Judge with task_check_stop "
                "before each round."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string"},
                    "tier": {"type": "string", "enum": ["lookup", "locate", "debug"], "default": "lookup"},
                    "task_id": {"type": "string"},
                    "next_step": {"type": "string"},
                    "tried": {"description": "Object {approach, result}, array of them, or plain text. Send an object, not a JSON-encoded string (the server tolerates a JSON string and parses it). Example: {\"approach\": \"raise timeout\", \"result\": \"fail\"}"},
                    "rejected": {"description": "Object {approach, reason}, array of them, or plain text. Example: {\"approach\": \"disable stretch\", \"reason\": \"spec forbids\"}"},
                },
                "required": ["goal"],
            },
        },
        {
            "name": "task_get",
            "description": "Read one task state with usage summary, stop markers and resume records.",
            "inputSchema": {
                "type": "object",
                "properties": {"task_id": {"type": "string"}},
                "required": ["task_id"],
            },
        },
        {
            "name": "task_list",
            "description": "List task states, optionally filtered by status.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["active", "done", "abandoned"]}
                },
            },
        },
        {
            "name": "task_update",
            "description": (
                "Apply a structured delta to a task (the model never edits the "
                "state file directly): status, next_step, tried {approach, "
                "result}, rejected {approach, reason}, memory_refs, and/or a "
                "round outcome (result pass/fail plus "
                "tool/failure_class/key_error/path for the failure "
                "signature). Send tried/rejected as objects or arrays of "
                "objects, not JSON-encoded strings (a JSON string is "
                "tolerated and parsed; malformed JSON errors naming the "
                "field). Recording an outcome never refuses; stopping is "
                "judged at the round boundary by task_check_stop and "
                "enforced by pack/sim_run refusing new work."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "status": {"type": "string", "enum": ["active", "done", "abandoned"]},
                    "tier": {"type": "string", "enum": ["lookup", "locate", "debug"]},
                    "next_step": {"type": "string"},
                    "stop_reason": {"type": "string"},
                    "tried": {"description": "Object {approach, result}, array of objects/text, or plain text approach. Example: {\"approach\": \"raise timeout\", \"result\": \"fail\"}"},
                    "rejected": {"description": "Object {approach, reason}, array of objects/text, or plain text approach. Example: {\"approach\": \"disable stretch\", \"reason\": \"spec forbids\"}"},
                    "memory_refs": {"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]},
                    "result": {"type": "string", "enum": ["packed", "pass", "fail", "unknown"]},
                    "signature": {"type": "string"},
                    "tool": {"type": "string"},
                    "failure_class": {"oneOf": [{"type": "string"}, {"type": "object"}, {"type": "array", "items": {"type": "string"}}]},
                    "key_error": {"type": "string"},
                    "path": {"type": "string"},
                    "citation": {"type": "string"},
                    "output_tokens": {"type": "integer"},
                },
                "required": ["task_id"],
            },
        },
        {
            "name": "task_check_stop",
            "description": (
                "Deterministic stop judgement for one task (debug-loop A5): "
                "call at each round boundary before starting a new round. "
                "Returns action continue/stop with the triggered dimensions "
                "(rounds, harness total tokens, same-signature no-progress, "
                "consecutive sim timeouts), usage vs effective limits "
                "(including human resume grants), and -- when stopped -- a "
                "stop_summary (goal, tried/rejected, current signature, "
                "resume records, next step; unresolved, not a success). "
                "This tool only judges; the harness loop executes the "
                "graceful stop. pack/sim_run also refuse new work for a "
                "stopped task. There is no resume tool: resuming is a "
                "human out-of-band action, so when stopped, report the "
                "summary and wait -- do not retry around the stop."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"task_id": {"type": "string"}},
                "required": ["task_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "task_archive",
            "description": (
                "Archive a done task's summary into verification memory as a "
                "cited conclusion (path + line range required). A "
                "deterministic claim spot check runs against the chunk "
                "index (citation path/line range, claim-identifier overlap, "
                "absence claims contradicted by the cited lines) and is "
                "recorded as claim_check; warnings only mark the conclusion "
                "claim_unverified, they never block archiving. Citation "
                "existence does not prove the claim -- spot-check the claim "
                "against the source before archiving. The state file is "
                "kept and can be cleaned up."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "path": {"type": "string"},
                    "start_line": {"type": "integer"},
                    "end_line": {"type": "integer"},
                    "conclusion": {"type": "string"},
                    "title": {"type": "string"},
                },
                "required": ["task_id", "path", "start_line", "end_line"],
            },
        },
        {
            "name": "sim_doctor",
            "description": (
                "Report simulation tool availability and versions "
                "(Verilator, Icarus, cocotb) plus the sim registry path. "
                "Missing tools are reported explicitly; sim_run never "
                "silently downgrades to another tool."
            ),
            "inputSchema": {"type": "object", "properties": {},
                            "additionalProperties": False},
        },
        {
            "name": "sim_run",
            "description": (
                "Run one registered simulation case/test from "
                "configs/regress.toml in an isolated work directory "
                "(data/simrun/). Select by case_id/test_id only: tool, "
                "top, sources, test entry and defines come from the "
                "registry and cannot be supplied by the caller; "
                "unknown ids are rejected. timeout_s may only shrink "
                "the registered cap. The verdict needs three-way "
                "agreement (exit code, scoreboard file, per-run nonce "
                "marker from the harness wrapper); disagreement is "
                "status=error, never a guessed pass. Returns a summary "
                "plus relative log paths and a capped log excerpt, not "
                "the full log. With task_id, single-round sim limits "
                "are pre-charged (budget_exhausted before running) and "
                "only sim counters are written -- rounds stay with "
                "the harness loop, so still task_update the outcome."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "case_id": {"type": "string",
                                "description": "Registered case id from configs/regress.toml"},
                    "test_id": {"type": "string",
                                "description": "Registered test id within the case"},
                    "timeout_s": {"type": "number",
                                  "description": "Optional per-phase timeout; may only shrink the registered cap"},
                    "task_id": {"type": "string",
                                "description": "Optional task id for sim counters / single-round limits"},
                },
                "required": ["case_id", "test_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "gen_spec_check",
            "description": (
                "Validate a registered design-generation spec "
                "(specs/<spec_id>.md): machine head schema, interface "
                "table, clocking and the H7 semantic checklist. "
                "Deterministic; never calls a model."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"spec_id": {"type": "string"}},
                "required": ["spec_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "gen_gate",
            "description": (
                "Run the B1 gate chain on generated artifacts in "
                "gen/<spec_id>/ (whitelist, dangerous-construct scan "
                "before any tool, interface alignment, Verilator lint, "
                "Yosys synth). With verdict_source+verdict_tb_id also "
                "runs the simrun verdict; the verdict TB must be "
                "registered in configs/verdict_tbs.toml -- a generated "
                "TB can never be the verdict (H1). Without a verdict "
                "source the result is static_pass, not a pass."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "spec_id": {"type": "string"},
                    "verdict_source": {"type": "string",
                        "enum": ["gold_tb", "human_tb", "degraded"]},
                    "verdict_tb_id": {"type": "string"},
                },
                "required": ["spec_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "gen_register",
            "description": (
                "Register gate-passing generated artifacts as a simrun "
                "case with a mandatory verdict_source and registered "
                "verdict_tb_id (H1); writes an audit record under "
                "data/gen/. Degraded registrations never count as a "
                "pass. Refuses when the gate does not pass."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "spec_id": {"type": "string"},
                    "verdict_source": {"type": "string",
                        "enum": ["gold_tb", "human_tb", "degraded"]},
                    "verdict_tb_id": {"type": "string"},
                },
                "required": ["spec_id", "verdict_source", "verdict_tb_id"],
                "additionalProperties": False,
            },
        },
    ]


def _json_dumps(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def write_message(payload: dict[str, Any], out=None) -> None:
    out = out or sys.stdout.buffer
    body = _json_dumps(payload)
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    out.write(header + body)
    out.flush()


def read_message(inp=None) -> dict[str, Any] | None:
    """Read one Content-Length framed JSON-RPC message. Returns None on EOF."""
    inp = inp or sys.stdin.buffer
    headers: dict[str, str] = {}
    while True:
        line = inp.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        try:
            raw = line.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("invalid header encoding") from exc
        if ":" not in raw:
            raise ValueError(f"malformed MCP header: {raw!r}")
        key, value = raw.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    if "content-length" not in headers:
        raise ValueError("missing Content-Length header")
    length = int(headers["content-length"])
    body = inp.read(length)
    if len(body) < length:
        return None
    return json.loads(body.decode("utf-8"))


def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _no_extra_args(tool: str, args: dict[str, Any]) -> None:
    if args:
        raise ValueError(
            f"{tool}: unknown field(s) {sorted(args)}; this tool takes "
            "no arguments")
    return None


def _sim_run_args(svc: VerifTools, args: dict[str, Any]) -> dict[str, Any]:
    # H2: reject raw top/test/defines (or anything unregistered) at the
    # tool boundary; the caller only selects registered ids.
    from simrun import SimRequest

    request = SimRequest.from_mapping(args)
    return svc.sim_run(case_id=request.case_id, test_id=request.test_id,
                       timeout_s=request.timeout_s,
                       task_id=request.task_id)


def bind_tools(svc: VerifTools) -> dict[str, ToolHandler]:
    return {
        "get_budget": lambda args: svc.get_budget(
            input_budget=int(args["input_budget"]) if "input_budget" in args else None,
            tier=args.get("tier"),
            retrieved_budget=args.get("retrieved_budget"),
            memory_budget=args.get("memory_budget"),
            instruction_budget=args.get("instruction_budget"),
        ),
        "search_chunks": lambda args: svc.search_chunks(
            query=args.get("query", ""),
            k=int(args["k"]) if "k" in args else 8,
        ),
        "pack_context": lambda args: svc.pack_context(
            query=args.get("query", ""),
            input_budget=int(args["input_budget"]) if "input_budget" in args else None,
            tier=args.get("tier"),
            k=int(args["k"]) if "k" in args else 128,
            include_memory=bool(args.get("include_memory", True)),
            retrieved_budget=args.get("retrieved_budget"),
            memory_budget=args.get("memory_budget"),
            instruction_budget=args.get("instruction_budget"),
            include_text=bool(args.get("include_text", True)),
            log_file=args.get("log_file"),
            log_files=args.get("log_files"),
            log_text=args.get("log_text"),
            log_item_ids=args.get("log_item_ids"),
            log_kind=args.get("log_kind", "auto") or "auto",
            task_id=args.get("task_id"),
        ),
        "pack_context_stepwise": lambda args: svc.pack_context_stepwise(
            query=args.get("query", ""),
            input_budget=int(args["input_budget"]) if "input_budget" in args else None,
            tier=args.get("tier"),
            k=int(args["k"]) if "k" in args else 128,
            include_memory=bool(args.get("include_memory", True)),
            retrieved_budget=args.get("retrieved_budget"),
            memory_budget=args.get("memory_budget"),
            instruction_budget=args.get("instruction_budget"),
            include_text=bool(args.get("include_text", True)),
            max_followups=int(args["max_followups"]) if "max_followups" in args else 8,
            log_file=args.get("log_file"),
            log_files=args.get("log_files"),
            log_text=args.get("log_text"),
            log_item_ids=args.get("log_item_ids"),
            log_kind=args.get("log_kind", "auto") or "auto",
            task_id=args.get("task_id"),
        ),
        "memory_search": lambda args: svc.memory_search(
            query=args.get("query", ""),
            k=int(args["k"]) if "k" in args else 8,
        ),
        "memory_list": lambda args: svc.memory_list(memory_type=args.get("memory_type")),
        "memory_write": lambda args: svc.memory_write(
            memory_type=args.get("memory_type", ""),
            text=args.get("text", "") or "",
            path=args.get("path", "") or "",
            start_line=args.get("start_line"),
            end_line=args.get("end_line"),
            title=args.get("title", "") or "",
            tags=args.get("tags"),
            symbols=args.get("symbols"),
            from_file=args.get("from_file", "") or "",
            item_id=args.get("item_id", "") or "",
            sample=bool(args.get("sample", False)),
        ),
        "memory_ingest_log": lambda args: svc.memory_ingest_log(
            from_file=args.get("from_file", "") or "",
            log_kind=args.get("log_kind", "auto") or "auto",
            sample=bool(args.get("sample", False)),
        ),
        "memory_search_similar": lambda args: svc.memory_search_similar(
            query=args.get("query", "") or "",
            from_file=args.get("from_file", "") or "",
            log_kind=args.get("log_kind", "auto") or "auto",
            k=int(args["k"]) if "k" in args else 8,
        ),
        "task_create": lambda args: svc.task_create(
            goal=args.get("goal", "") or "",
            tier=args.get("tier", "lookup") or "lookup",
            task_id=args.get("task_id"),
            next_step=args.get("next_step", "") or "",
            tried=args.get("tried"),
            rejected=args.get("rejected"),
        ),
        "task_get": lambda args: svc.task_get(task_id=args.get("task_id", "") or ""),
        "task_check_stop": lambda args: svc.task_check_stop(
            task_id=args.get("task_id", "") or ""),
        "task_list": lambda args: svc.task_list(status=args.get("status")),
        "task_update": lambda args: svc.task_update(
            task_id=args.get("task_id", "") or "",
            **{k: v for k, v in args.items() if k != "task_id"},
        ),
        "sim_doctor": lambda args: _no_extra_args("sim_doctor", args)
        or svc.sim_doctor(),
        "sim_run": lambda args: _sim_run_args(svc, args),
        "gen_spec_check": lambda args: svc.gen_spec_check(
            spec_id=args.get("spec_id", "") or ""),
        "gen_gate": lambda args: svc.gen_gate(
            spec_id=args.get("spec_id", "") or "",
            verdict_source=args.get("verdict_source"),
            verdict_tb_id=args.get("verdict_tb_id")),
        "gen_register": lambda args: svc.gen_register(
            spec_id=args.get("spec_id", "") or "",
            verdict_source=args.get("verdict_source", "") or "",
            verdict_tb_id=args.get("verdict_tb_id", "") or ""),
        "task_archive": lambda args: svc.task_archive(
            task_id=args.get("task_id", "") or "",
            path=args.get("path", "") or "",
            start_line=args.get("start_line"),
            end_line=args.get("end_line"),
            conclusion=args.get("conclusion", "") or "",
            title=args.get("title", "") or "",
        ),
    }


class McpServer:
    def __init__(self, tools: VerifTools | None = None) -> None:
        self.tools_svc = tools or VerifTools()
        self.handlers = bind_tools(self.tools_svc)
        self._initialized = False

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        method = message.get("method")
        req_id = message.get("id", None)
        is_notification = "id" not in message
        params = message.get("params") or {}

        if method == "initialize":
            requested = (params.get("protocolVersion") or DEFAULT_PROTOCOL).strip()
            version = requested if requested in PROTOCOL_VERSIONS else DEFAULT_PROTOCOL
            self._initialized = True
            return _result(
                req_id,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": __version__},
                    "instructions": (
                        "Local chip-verification tools. Pack context with pack_context, then the "
                        "host must send retrieved + memory text plus its own instructions "
                        "(stay within the reserved instruction budget) to locally deployed "
                        "qwen4-35b-A3B. The official 1M context does not change the locked "
                        "32K default or 64K cap. This server never calls a cloud model."
                    ),
                },
            )
        if method == "notifications/initialized" or method == "initialized":
            return None
        if method == "ping":
            return None if is_notification else _result(req_id, {})
        if method == "tools/list":
            return _result(req_id, {"tools": _tool_schemas()})
        if method == "tools/call":
            name = params.get("name") or ""
            arguments = params.get("arguments") or {}
            handler = self.handlers.get(name)
            if handler is None:
                return _result(
                    req_id,
                    {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True},
                )
            try:
                payload = handler(arguments)
                text = json.dumps(payload, ensure_ascii=False, indent=2)
                return _result(req_id, {"content": [{"type": "text", "text": text}], "isError": False})
            except Exception as exc:  # noqa: BLE001 — tool failures are returned as isError
                return _result(
                    req_id,
                    {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True},
                )
        if is_notification:
            return None
        return _error(req_id, -32601, f"Method not found: {method}")


def serve(inp=None, out=None, tools: VerifTools | None = None) -> None:
    """Run the MCP stdio loop until EOF. Logs go to stderr only."""
    server = McpServer(tools)
    inp = inp or sys.stdin.buffer
    out = out or sys.stdout.buffer
    while True:
        try:
            message = read_message(inp)
        except Exception as exc:  # noqa: BLE001
            print(f"verif-mcp: failed to read message: {exc}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            return
        if message is None:
            return
        try:
            reply = server.handle(message)
        except Exception as exc:  # noqa: BLE001
            print(f"verif-mcp: handler error: {exc}", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            req_id = message.get("id")
            if req_id is not None:
                write_message(_error(req_id, -32603, f"Internal error: {exc}"), out)
            continue
        if reply is not None:
            write_message(reply, out)


def main() -> None:
    serve()
