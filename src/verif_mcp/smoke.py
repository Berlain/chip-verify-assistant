"""Local MCP stdio smoke test. Does not start Claude Code, Deepseek, or any model."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .paths import index_path, memory_path, project_root
from .server import read_message, write_message


class SmokeError(RuntimeError):
    pass


def _rpc(proc: subprocess.Popen, method: str, params: dict | None = None, req_id: int = 1) -> dict:
    msg: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        msg["params"] = params
    assert proc.stdin is not None and proc.stdout is not None
    write_message(msg, proc.stdin)
    reply = read_message(proc.stdout)
    if reply is None:
        stderr = ""
        if proc.stderr is not None:
            stderr = proc.stderr.read().decode("utf-8", errors="replace")
        raise SmokeError(f"EOF waiting for {method}. stderr:\n{stderr}")
    if "error" in reply:
        raise SmokeError(f"{method} JSON-RPC error: {reply['error']}")
    return reply


def _notify(proc: subprocess.Popen, method: str, params: dict | None = None) -> None:
    msg: dict = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    assert proc.stdin is not None
    write_message(msg, proc.stdin)


def _call_tool(proc: subprocess.Popen, name: str, arguments: dict, req_id: int) -> tuple[dict, bool, str]:
    reply = _rpc(proc, "tools/call", {"name": name, "arguments": arguments}, req_id=req_id)
    result = reply.get("result") or {}
    content = result.get("content") or []
    text = content[0]["text"] if content else ""
    is_error = bool(result.get("isError"))
    payload: dict = {}
    if not is_error:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SmokeError(f"{name} returned non-JSON text: {text[:400]}") from exc
    return payload, is_error, text


def _check_citations(items: list[dict], label: str) -> None:
    if not items:
        raise SmokeError(f"{label}: expected at least one cited item")
    missing = []
    for item in items:
        citation = item.get("citation") or ""
        path = item.get("path") or ""
        start = item.get("start_line")
        end = item.get("end_line")
        loc = f"{path}:{start}-{end}" if path and start is not None and end is not None else ""
        if not citation or not loc or loc not in citation:
            missing.append(item)
    if missing:
        raise SmokeError(f"{label}: missing path+line citation on {missing[:3]}")


def run() -> int:
    root = project_root()
    index = index_path(root)
    memory = memory_path(root)
    if not index.is_file():
        print(f"FAIL: chunk index not found: {index}", file=sys.stderr)
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="verif-mcp-smoke-"))
    try:
        smoke_memory = tmp / "verif_memory.jsonl"
        if memory.is_file():
            shutil.copy(memory, smoke_memory)
        else:
            smoke_memory.write_text("", encoding="utf-8")

        env = os.environ.copy()
        env["PYTHONPATH"] = str(root / "src") + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["PYTHONUNBUFFERED"] = "1"
        env["VERIF_ROOT"] = str(root)
        env["VERIF_INDEX"] = str(index)
        env["VERIF_MEMORY"] = str(smoke_memory)
        # Deterministic budget behaviour regardless of the caller's shell.
        for var in ("VERIF_BUDGET_TIER", "VERIF_BUDGET_MAX_TIER", "VERIF_BUDGET_CONFIG",
                    "VERIF_ACCOUNTING", "VERIF_STOP_ENABLED"):
            env.pop(var, None)
        # Stage 5 accounting goes to the smoke temp dir, never the repo data/.
        smoke_accounting = tmp / "pack_usage.jsonl"
        env["VERIF_ACCOUNTING_PATH"] = str(smoke_accounting)
        # Stage 6 task state goes to the smoke temp dir too.
        env["VERIF_TASKS_DIR"] = str(tmp / "tasks")
        # A1 sim runner work dirs go to the smoke temp dir too.
        env["VERIF_SIMRUN_DIR"] = str(tmp / "simrun")

        proc = subprocess.Popen(
            [sys.executable, "-m", "verif_mcp"],
            cwd=str(root),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            init = _rpc(
                proc,
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "verif-mcp-smoke", "version": "0.4.0"},
                },
                req_id=1,
            )
            server = (init.get("result") or {}).get("serverInfo") or {}
            print(f"initialized: {server.get('name')} {server.get('version')}")
            _notify(proc, "notifications/initialized")

            listed = _rpc(proc, "tools/list", {}, req_id=2)
            names = [t["name"] for t in (listed.get("result") or {}).get("tools") or []]
            expected = {"search_chunks", "pack_context", "pack_context_stepwise", "memory_search", "memory_write", "memory_list", "memory_ingest_log", "get_budget", "task_create", "task_get", "task_list", "task_update", "task_check_stop", "task_archive",
                       "sim_doctor", "sim_run", "gen_spec_check", "gen_gate", "gen_register"}
            missing = expected - set(names)
            if missing:
                raise SmokeError(f"tools/list missing {missing}; got {names}")
            # H4: resume must never enter the model tool surface.
            if "task_resume" in names:
                raise SmokeError("task_resume must not be an MCP tool (H4)")
            print(f"tools: {', '.join(names)}")
            schemas = {t["name"]: t for t in (listed.get("result") or {}).get("tools") or []}
            for tool_name in ("pack_context", "pack_context_stepwise", "get_budget"):
                props = ((schemas.get(tool_name) or {}).get("inputSchema") or {}).get("properties") or {}
                tier_schema = props.get("tier") or {}
                if tier_schema.get("enum") != ["lookup", "locate", "debug"]:
                    raise SmokeError(f"{tool_name} tier parameter missing/wrong: {tier_schema}")
            print("tier parameter present on pack_context/pack_context_stepwise/get_budget")
            for tool_name in ("pack_context", "pack_context_stepwise"):
                props = ((schemas.get(tool_name) or {}).get("inputSchema") or {}).get("properties") or {}
                if "log_file" not in props or "log_text" not in props:
                    raise SmokeError(f"{tool_name} log bucket parameters missing: {sorted(props)}")
            print("log bucket parameters present on pack_context/pack_context_stepwise")

            search, err, raw = _call_tool(proc, "search_chunks", {"query": "target clock stretching", "k": 5}, 3)
            if err:
                raise SmokeError(f"search_chunks failed: {raw}")
            _check_citations(search.get("hits") or [], "search_chunks")
            print("search_chunks:")
            for hit in search["hits"]:
                print(f"  {hit['score']:.2f}  {hit['source_type']:<10}  {hit['citation']}")

            packed, err, raw = _call_tool(
                proc,
                "pack_context",
                {"query": "target clock stretching", "input_budget": 32000, "include_memory": True},
                4,
            )
            if err:
                raise SmokeError(f"pack_context failed: {raw}")
            retrieved = packed["packed_retrieved_tokens"]
            retrieved_cap = packed["retrieved_budget"]
            mem_tokens = packed["packed_memory_tokens"]
            mem_cap = packed["reserved_memory_tokens"]
            if retrieved > retrieved_cap:
                raise SmokeError(f"retrieved {retrieved} exceeds budget {retrieved_cap}")
            if mem_tokens > mem_cap:
                raise SmokeError(f"memory {mem_tokens} exceeds budget {mem_cap}")
            if retrieved_cap != 20000 or mem_cap != 6000 or packed["reserved_instruction_tokens"] != 6000:
                raise SmokeError(f"unexpected bucket split: {packed}")
            if mem_tokens <= 0:
                raise SmokeError("memory bucket was empty; expected seeded memory hits")
            _check_citations(packed.get("retrieved_citations") or [], "pack_context retrieved")
            _check_citations(packed.get("memory_citations") or [], "pack_context memory")
            print("pack_context (target clock stretching):")
            print(
                f"  retrieved {retrieved}/{retrieved_cap} unused={packed['unused_retrieved_tokens']} "
                f"items={packed['packed_items']}"
            )
            print(
                f"  memory    {mem_tokens}/{mem_cap} unused={packed['unused_memory_tokens']} "
                f"items={packed['packed_memory_items']}"
            )
            print(f"  instruction reserved={packed['reserved_instruction_tokens']} (unfilled by this server)")
            print(f"  output reserve={packed['output_reserve_tokens']}")
            print("  top retrieved citations:")
            for item in packed["retrieved_citations"][:5]:
                print(f"    - {item['source_type']:<10}  {item['citation']}")
            print("  memory citations:")
            for item in packed["memory_citations"]:
                print(f"    - {item['memory_type']:<14}  {item['citation']}")

            written, err, raw = _call_tool(
                proc,
                "memory_write",
                {
                    "memory_type": "conclusion",
                    "title": "Smoke test: target clock stretching is documented in three cases",
                    "text": (
                        "Smoke-test conclusion: the target stretches SCL in three documented cases "
                        "(address, write, read). See Theory of Operation."
                    ),
                    "path": "doc/theory_of_operation.md",
                    "start_line": 185,
                    "end_line": 191,
                    "tags": ["sample", "smoke-test", "clock-stretching"],
                    "sample": True,
                },
                5,
            )
            if err:
                raise SmokeError(f"memory_write (conclusion) failed: {raw}")
            if "citation" not in written or "theory_of_operation.md:185-191" not in written["citation"]:
                raise SmokeError(f"memory_write missing citation: {written}")
            print(f"memory_write ok: {written['citation']}")

            _, err, raw = _call_tool(
                proc,
                "memory_write",
                {
                    "memory_type": "tool_result",
                    "from_file": str(tmp / "waves" / "dump.fsdb"),
                    "title": "should be rejected",
                },
                6,
            )
            if not err:
                raise SmokeError("memory_write of a .fsdb path should have been rejected")
            lowered = raw.lower()
            if "waveform" not in lowered and "fsdb" not in lowered:
                raise SmokeError(f"fsdb rejection message unexpected: {raw}")
            print(f"memory_write .fsdb rejected: {raw}")

            _, err, raw = _call_tool(
                proc,
                "memory_ingest_log",
                {"from_file": str(tmp / "waves" / "dump.fsdb")},
                7,
            )
            if not err:
                raise SmokeError("memory_ingest_log of a .fsdb path should have been rejected")
            lowered = raw.lower()
            if "waveform" not in lowered and "fsdb" not in lowered:
                raise SmokeError(f"memory_ingest_log fsdb rejection unexpected: {raw}")
            print(f"memory_ingest_log .fsdb rejected: {raw}")

            sim_log = root / "data" / "memory" / "samples" / "sim" / "i2c_target_stretch_timeout.log"
            ingested, err, raw = _call_tool(
                proc,
                "memory_ingest_log",
                {"from_file": str(sim_log), "log_kind": "auto"},
                8,
            )
            if err:
                raise SmokeError(f"memory_ingest_log (sim sample) failed: {raw}")
            cites = ingested.get("citations") or []
            _check_citations(cites, "memory_ingest_log")
            print(f"memory_ingest_log ok: {[c.get('citation') for c in cites]}")

            packed_fail, err, raw = _call_tool(
                proc,
                "pack_context",
                {"query": "i2c_target_stretch_timeout", "input_budget": 32000, "include_memory": True},
                9,
            )
            if err:
                raise SmokeError(f"pack_context after log ingest failed: {raw}")
            mem_cites = packed_fail.get("memory_citations") or []
            _check_citations(mem_cites, "pack_context after log ingest")
            if not any("i2c_target_stretch_timeout.log" in (c.get("path") or "") for c in mem_cites):
                raise SmokeError(f"pack memory bucket did not recall ingested sim log: {mem_cites}")
            print("pack_context recalled ingested sim log:")
            for item in mem_cites:
                print(f"    - {item.get('memory_type', ''):<14}  {item['citation']}")

            budget, err, raw = _call_tool(proc, "get_budget", {}, 10)
            if err:
                raise SmokeError(f"get_budget failed: {raw}")
            tiers = budget.get("tiers") or {}
            if set(tiers) != {"lookup", "locate", "debug"}:
                raise SmokeError(f"get_budget tiers wrong: {tiers}")
            if tiers["debug"]["input_budget"] != 128000 or budget.get("hard_max_input_budget") != 128000:
                raise SmokeError(f"get_budget hard top wrong: {budget}")
            if budget.get("default_tier") != "lookup" or budget.get("input_budget") != 32000:
                raise SmokeError(f"get_budget default wrong: {budget}")
            accounting = budget.get("accounting") or {}
            if accounting.get("enabled") is not True or not accounting.get("observe_only"):
                raise SmokeError(f"get_budget accounting wrong: {accounting}")
            print(f"get_budget ok: default={budget['default_tier']} tiers={sorted(tiers)}")

            debug_pack, err, raw = _call_tool(
                proc, "pack_context",
                {"query": "target clock stretching", "tier": "debug",
                 "include_memory": True, "include_text": True,
                 "log_file": str(sim_log)}, 11)
            if err:
                raise SmokeError(f"pack_context tier=debug failed: {raw}")
            if debug_pack.get("tier") != "debug" or debug_pack.get("input_budget") != 128000:
                raise SmokeError(f"debug pack tier markers wrong: {debug_pack}")
            if debug_pack.get("reserved_log_tokens") != 32000 or debug_pack.get("tier_capped"):
                raise SmokeError(f"debug pack log reserve/cap wrong: {debug_pack}")
            if debug_pack.get("assembly_order") != [
                    "system_prompt", "verification_memory",
                    "retrieved_context", "failure_log", "user_question"]:
                raise SmokeError(f"assembly_order wrong: {debug_pack.get('assembly_order')}")
            if not debug_pack.get("packed_log_tokens"):
                raise SmokeError(f"debug log bucket not filled: {debug_pack}")
            log_cites = debug_pack.get("log_citations") or []
            _check_citations(log_cites, "pack_context debug log bucket")
            if "STRETCH_TIMEOUT" not in (debug_pack.get("log_text") or ""):
                raise SmokeError("debug log_text missing failure evidence")
            print("pack_context tier=debug ok: 128K, log bucket filled with citations, stable assembly order")
            if not debug_pack.get("accounting_recorded") or debug_pack.get("accounting_warning"):
                raise SmokeError(f"debug pack accounting wrong: {debug_pack}")
            records = [json.loads(line) for line in
                       smoke_accounting.read_text(encoding="utf-8").splitlines() if line.strip()]
            if not records or any(r.get("entrypoint") != "mcp" for r in records):
                raise SmokeError(f"accounting records wrong: {records}")
            if not any(r.get("tier") == "debug" and r["buckets"]["log"]["used"] > 0
                       for r in records):
                raise SmokeError(f"accounting debug record missing: {records}")
            print(f"accounting ok: {len(records)} mcp pack records, counts only")

            _, err, raw = _call_tool(
                proc, "pack_context",
                {"query": "target clock stretching", "tier": "debug",
                 "log_file": str(root / "waves" / "top.fsdb")}, 13)
            if not err or "waveform" not in raw.lower():
                raise SmokeError(f"waveform log_file should be rejected: {raw}")
            print(f"waveform log_file rejected: {raw}")

            _, err, raw = _call_tool(
                proc, "pack_context",
                {"query": "target clock stretching", "tier": "huge"}, 12)
            if not err or "tier" not in raw:
                raise SmokeError(f"invalid tier should be rejected clearly: {raw}")
            print(f"invalid tier rejected: {raw}")

            # Stage 6 task tools: create -> pack counts a round -> update
            # outcome -> archive into (temp) verification memory.
            created, err, raw = _call_tool(
                proc, "task_create",
                {"goal": "smoke: fix stretch timeout", "tier": "debug",
                 "task_id": "smoke-task", "next_step": "pack evidence"}, 14)
            if err or created.get("status") != "active":
                raise SmokeError(f"task_create failed: {raw}")
            task_pack, err, raw = _call_tool(
                proc, "pack_context",
                {"query": "target clock stretching", "tier": "debug",
                 "task_id": "smoke-task", "include_text": False}, 15)
            if err or task_pack.get("task_round") != 1:
                raise SmokeError(f"pack with task_id failed: {raw}")
            if "smoke: fix stretch" not in (task_pack.get("task_summary_text") or ""):
                raise SmokeError(f"task summary missing from pack: {task_pack}")
            updated, err, raw = _call_tool(
                proc, "task_update",
                {"task_id": "smoke-task", "result": "fail", "tool": "vcs",
                 "failure_class": "stretch-timeout",
                 "key_error": "STRETCH_TIMEOUT", "path": "dv/tb.sv",
                 # JSON-encoded strings (loop-test degradation) must be
                 # parsed server-side, not stored as approach text.
                 "tried": json.dumps({"approach": "raise timeout",
                                      "result": "fail"}),
                 "rejected": json.dumps({"approach": "disable stretch",
                                         "reason": "spec forbids"})}, 16)
            if err or not (updated.get("current_failure") or {}).get("signature"):
                raise SmokeError(f"task_update failed: {raw}")
            if (updated.get("tried") or [{}])[-1].get("approach") != "raise timeout" \
                    or (updated.get("rejected") or [{}])[-1].get("reason") != "spec forbids":
                raise SmokeError(f"JSON-string delta not parsed: {raw}")
            decision, err, raw = _call_tool(
                proc, "task_check_stop", {"task_id": "smoke-task"}, 24)
            if err or decision.get("action") != "continue" \
                    or decision.get("enabled") is not True:
                raise SmokeError(f"task_check_stop wrong: {raw}")
            listed_tasks, err, raw = _call_tool(proc, "task_list", {}, 17)
            if err or not any(r["task_id"] == "smoke-task"
                              for r in listed_tasks.get("tasks") or []):
                raise SmokeError(f"task_list failed: {raw}")
            _, err, raw = _call_tool(
                proc, "pack_context",
                {"query": "target clock stretching", "task_id": "no-such-task"}, 18)
            if not err or "task" not in raw.lower():
                raise SmokeError(f"unknown task_id should error clearly: {raw}")
            done, err, raw = _call_tool(
                proc, "task_update",
                {"task_id": "smoke-task", "status": "done", "result": "pass"}, 19)
            if err or done.get("status") != "done":
                raise SmokeError(f"task done update failed: {raw}")
            archived, err, raw = _call_tool(
                proc, "task_archive",
                {"task_id": "smoke-task", "path": "doc/theory_of_operation.md",
                 "start_line": 185, "end_line": 191}, 20)
            if err or (archived.get("memory_item") or {}).get("memory_type") != "conclusion":
                raise SmokeError(f"task_archive failed: {raw}")
            if "claim_check" not in archived or \
                    archived["claim_check"].get("status") not in (
                        "ok", "warning", "unchecked"):
                raise SmokeError(f"archive claim_check missing: {raw}")
            print("task tools ok: create/pack-round/update/check-stop/list/archive, stop enforcement on, no resume tool")

            # A1 sim runner: doctor reports tools honestly; an
            # unregistered case is rejected; raw top is rejected;
            # the registered counter smoke either passes (tool
            # present) or reports tool_missing (CI without EDA tools).
            doctor, err, raw = _call_tool(proc, "sim_doctor", {}, 21)
            if err or set(doctor.get("tools") or {}) != {
                    "verilator", "icarus", "cocotb"}:
                raise SmokeError(f"sim_doctor failed: {raw}")
            print(f"sim_doctor ok: "
                  f"{ {k: v['available'] for k, v in doctor['tools'].items()} }")
            _, err, raw = _call_tool(
                proc, "sim_run",
                {"case_id": "nope", "test_id": "x"}, 22)
            if not err or "unregistered" not in raw:
                raise SmokeError(f"unregistered sim case should error: {raw}")
            _, err, raw = _call_tool(
                proc, "sim_run",
                {"case_id": "counter", "test_id": "icarus_smoke",
                 "top": "evil"}, 23)
            if not err or "unknown field" not in raw:
                raise SmokeError(f"raw top should be rejected: {raw}")
            sim, err, raw = _call_tool(
                proc, "sim_run",
                {"case_id": "counter", "test_id": "icarus_smoke",
                 "task_id": "smoke-task"}, 24)
            if err or sim.get("status") not in ("pass", "tool_missing"):
                raise SmokeError(f"sim_run counter smoke failed: {raw}")
            if sim.get("status") == "pass" and (
                    (sim.get("verdict") or {}).get("marker") != "pass"):
                raise SmokeError(f"sim_run verdict wrong: {raw}")
            print(f"sim_run ok: counter/icarus_smoke status={sim.get('status')}")


            # B1 generation pipeline: spec check, static gate, and the
            # H1 rule that a generated TB cannot be the verdict.
            spec, err, raw = _call_tool(
                proc, "gen_spec_check", {"spec_id": "counter_v1"}, 25)
            if err or spec.get("status") != "ok":
                raise SmokeError(f"gen_spec_check failed: {raw}")
            gate, err, raw = _call_tool(
                proc, "gen_gate", {"spec_id": "counter_v1"}, 26)
            if err or gate.get("status") not in ("static_pass", "error"):
                raise SmokeError(f"gen_gate failed: {raw}")
            _, err, raw = _call_tool(
                proc, "gen_register",
                {"spec_id": "counter_v1", "verdict_source": "gold_tb",
                 "verdict_tb_id": "counter_tb"}, 27)
            if not err or "generated TB" not in raw:
                raise SmokeError(
                    f"generated TB as verdict should be refused: {raw}")
            print(f"gen tools ok: spec ok, gate {gate.get('status')}, "
                  "generated-TB verdict refused (H1)")
            print("\nSMOKE TEST PASSED")
            return 0
        finally:
            if proc.stdin:
                proc.stdin.close()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            if proc.returncode not in (0, None) and proc.returncode is not None:
                err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
                if err.strip():
                    print(f"server stderr:\n{err}", file=sys.stderr)
    except SmokeError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    raise SystemExit(run())


if __name__ == "__main__":
    main()
