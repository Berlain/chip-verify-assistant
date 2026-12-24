#!/usr/bin/env python3
"""Persistent-session form, sentinel crc_packet_parser_v1, Claude Code TUI.

One persistent main TUI session for the whole task: the model decides
subagent dispatch (Agent tool, synchronous), calls MCP itself
(verif-assistant: sim_doctor / gen_spec_check / gen_gate), and on
failure the harness sends incremental evidence as a follow-up message
in the SAME session (no new session, no full evidence re-pack).
Verdict ownership stays deterministic: harness gen_gate + mutation
kill after every main-session turn. Quality = gate pass + kill>=5/6
+ gold baseline clean. Same-signature 2 stop, max 3 follow-up repair
rounds, non_cache cap 1M, per-turn wall 1800s hard kill, heartbeat
record-only. No web/Bash tools. Thinking/sampling not set by harness.
Public corpus only. Single sample:
form/wiring + process metrics, no success-rate claim, not merged
with formal scores."""
import hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import helpers as R  # gate/kill/evidence helpers, prompts, question loader

LOG = BASE / "progress.log"
SPEC_ID = "crc_packet_parser_v1"
MODULE = "crc_packet_parser"
TURN_WALL = 1800
MAX_FOLLOWUP = 3
SAME_SIG_STOP = 2
TOKEN_CAP = 1_000_000
A1 = "--a1" in sys.argv  # O-1 only: no-polling surface + event wake-up
A2A = "--a2a" in sys.argv  # O-2 only: gate-return summarization
A2B = "--a2b" in sys.argv  # O-3 only: main read-scope restriction
B_STAGE = "--b" in sys.argv  # stage B: checkpoint/projection (O-4)
SNAPSHOT_SRC = Path(os.environ.get("PERSISTENT_REPO_SRC", BASE.parents[1] / "src"))

def classify_main_read(path, limit):
    try:
        sys.path.insert(0, str(SNAPSHOT_SRC))
        from gen.persistent_read_scope import classify_read
        d = classify_read(str(path or ""), limit=limit)
        return d["kind"], d["policy_allowed"], d["bounded"]
    except Exception:
        return "unknown", True, False

def build_stage_b_checkpoint(run_dir, round_index, gate=None):
    """Stage B harness wiring: deterministic round-end checkpoint
    from a ledger holding the current gate failure as an open
    case; returns (checkpoint, projection). Model never writes
    the checkpoint itself (no MCP tool claimed)."""
    sys.path.insert(0, str(SNAPSHOT_SRC))
    from gen.case_ledger import CaseLedger
    from gen.persistent_checkpoint import (CheckpointStore,
        build_checkpoint, project_context)
    ledger = CaseLedger()
    cls = ((gate or {}).get("classification") or {}).get("primary") or {}
    fcls = cls.get("failure_class")
    if fcls:
        ledger.open_case("case_gate", fcls,
                         signature=cls.get("signature"),
                         actor_kind="orchestration",
                         actor_id="harness",
                         at="2026-12-24T08:00:00+08:00")
    record = build_checkpoint(
        session_id="persistent-main", task_id=SPEC_ID,
        round_index=round_index,
        intent=f"pass gen_gate for {MODULE}",
        hypotheses=[{"hypothesis_id": "h_gate",
                     "text": f"current failure {fcls or 'none'}",
                     "status": "active",
                     "evidence_refs": ["evidence/gen_gate.json"]}],
        next_step=("dispatch repairer with gate evidence"
                   if fcls else "report gate result"),
        ledger=ledger, experiment_id="persistent-stage-b")
    store = CheckpointStore(mode="enforce")
    store.put(record)
    store.save(str(Path(run_dir) / "checkpoint.json"))
    return record, project_context(record)


def log(*a):
    s = f"{time.strftime('%H:%M:%S')} " + " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG, "a") as f:
        f.write(s + "\n")

def tmux(*args):
    return subprocess.run(["tmux", *args], capture_output=True, text=True, timeout=30)

def pane(sess):
    return tmux("capture-pane", "-t", sess, "-p").stdout or ""

def project_dir(ws):
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(ws))
    return HOME / ".claude" / "projects" / slug

def parse_transcripts(ws, since):
    """Cumulative usage/peak/audit over the persistent main transcript
    + its subagent transcripts."""
    usage = {"input": 0, "output": 0, "total": 0, "cache": 0, "cache_write": 0}
    seen = set(); peak_main = 0; peak_sub = 0
    agent_calls = 0; main_edits = 0; web_calls = 0; tool_events = 0
    polling_calls = 0; main_tools_seen = set(); sub_tools_seen = set()
    read_attempts = 0; read_out_of_scope = 0; read_bounded = 0
    read_by_kind = {}; gate_result_chars = []; tool_use_map = {}
    mcp_calls = {}; compaction = 0; final_text = ""; main_msgs = 0
    proj = project_dir(ws)
    mains = [f for f in proj.glob("*.jsonl") if f.stat().st_mtime >= since - 5] if proj.exists() else []
    files = []
    main_f = None
    if mains:
        main_f = max(mains, key=lambda f: f.stat().st_mtime)
        files.append((main_f, False))
        sub_dir = proj / main_f.stem / "subagents"
        if sub_dir.exists():
            files += [(f, True) for f in sorted(sub_dir.glob("*.jsonl"))]
    for f, is_sub in files:
        for line in f.read_text(errors="ignore").splitlines():
            try:
                o = json.loads(line)
            except Exception:
                continue
            if o.get("type") == "api-request-shape":
                for t in (o.get("shape") or {}).get("tools") or []:
                    if isinstance(t, dict) and t.get("name"):
                        (sub_tools_seen if is_sub
                         else main_tools_seen).add(t["name"])
            typ = str(o.get("type") or "").lower()
            sub = str(o.get("subtype") or "").lower()
            if "compact" in typ or "compact" in sub:
                compaction += 1
            if o.get("type") == "user" and not is_sub:
                content = (o.get("message") or {}).get("content")
                if isinstance(content, list):
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            name = tool_use_map.get(b.get("tool_use_id"))
                            if name and name.endswith("gen_gate"):
                                gate_result_chars.append(
                                    len(json.dumps(b.get("content") or "")))
                continue
            if o.get("type") != "assistant":
                continue
            m = o.get("message") or {}
            for b in m.get("content") or []:
                if b.get("type") == "tool_use":
                    tool_events += 1
                    name = b.get("name") or ""
                    if b.get("id"):
                        tool_use_map[b["id"]] = name
                    if name == "Read" and not is_sub:
                        inp = b.get("input") or {}
                        kind, allowed, bounded = classify_main_read(
                            inp.get("file_path"), inp.get("limit"))
                        read_attempts += 1
                        read_by_kind[kind] = read_by_kind.get(kind, 0) + 1
                        if not allowed:
                            read_out_of_scope += 1
                        if bounded:
                            read_bounded += 1
                    if name in ("Agent", "Task") and not is_sub:
                        agent_calls += 1
                    if name in ("Write", "Edit", "NotebookEdit") and not is_sub:
                        main_edits += 1
                    if name in ("Glob", "ListAgents") and not is_sub:
                        polling_calls += 1
                    if name in ("WebSearch", "WebFetch"):
                        web_calls += 1
                    if name.startswith("mcp__") and not is_sub:
                        mcp_calls[name] = mcp_calls.get(name, 0) + 1
                if b.get("type") == "text" and not is_sub and b.get("text"):
                    final_text = b["text"]
            mid = m.get("id"); u = m.get("usage") or {}
            if not u or mid in seen:
                continue
            seen.add(mid)
            inp = u.get("input_tokens", 0); out = u.get("output_tokens", 0)
            cr = u.get("cache_read_input_tokens", 0); cw = u.get("cache_creation_input_tokens", 0)
            usage["input"] += inp; usage["output"] += out
            usage["cache"] += cr; usage["cache_write"] += cw
            usage["total"] += inp + out + cr + cw
            ctx = inp + cr + cw
            if is_sub:
                peak_sub = max(peak_sub, ctx)
            else:
                peak_main = max(peak_main, ctx); main_msgs += 1
    return usage, {
        "main_peak_context_tokens": peak_main,
        "subagent_peak_context_tokens": peak_sub,
        "agent_calls": agent_calls, "main_edit_tools": main_edits,
        "web_tool_calls": web_calls, "tool_events": tool_events,
        "mcp_calls_main": mcp_calls,
        "compaction_events_observed": compaction,
        "main_assistant_messages": main_msgs,
        "polling_calls_main": polling_calls,
        "polling_per_dispatch": (round(polling_calls / agent_calls, 2) if agent_calls else None),
        "read_attempts_main": read_attempts,
        "read_out_of_scope_main": read_out_of_scope,
        "read_bounded_main": read_bounded,
        "read_by_kind_main": read_by_kind,
        "gen_gate_result_chars_main": gate_result_chars,
        "main_tool_surface": sorted(main_tools_seen),
        "subagent_tool_surface": sorted(sub_tools_seen),
        "transcript_main": str(main_f) if main_f else None,
        "transcript_files": [str(f) for f, _ in files],
    }, final_text[-2000:]

def turn_done(ws, since, min_main_msgs):
    """True when main transcript has a fresh end_turn after this turn
    started and no async subagent is still outstanding."""
    proj = project_dir(ws)
    if not proj.exists():
        return False
    mains = [f for f in proj.glob("*.jsonl") if f.stat().st_mtime >= since - 5]
    if not mains:
        return False
    main_f = max(mains, key=lambda f: f.stat().st_mtime)
    last_stop = None; async_launched = 0; handback = 0; msgs = 0
    handback_ids = set()
    for line in main_f.read_text(errors="ignore").splitlines():
        try:
            o = json.loads(line)
        except Exception:
            continue
        if o.get("type") == "assistant":
            m = o.get("message") or {}
            if m.get("usage"):
                msgs += 1
            last_stop = m.get("stop_reason")
        if o.get("type") == "user":
            content = (o.get("message") or {}).get("content") or ""
            txt = json.dumps(content)
            async_launched += txt.count("Async agent launched")
            # Only real task-notification user messages count as
            # hand-backs; ScheduleWakeup tool results mention the
            # word and previously faked completion (2026-12-24).
            # A1: parse structured task-id/status, dedupe by
            # task-id. Channel authentication remains a harness
            # property; signed events live in gen.persistent_wait.
            if isinstance(content, str):
                for m in re.finditer(
                        r"<task-notification>.*?"
                        r"<task-id>([^<]+)</task-id>.*?"
                        r"<status>([^<]+)</status>",
                        content, re.S):
                    handback_ids.add(m.group(1))
                handback += content.count("Subagent hand-back")
    if async_launched > handback + len(handback_ids):
        return False
    return last_stop == "end_turn" and msgs > min_main_msgs

class Tui:
    def __init__(self, ws, mcp_cfg):
        self.ws = ws
        self.sess = f"cc-persist-{os.getpid()}"
        self.started = time.time()
        tmux("kill-session", "-t", self.sess)
        settings = Path(mcp_cfg).parent / "persistent-settings.json"
        cmd = (f"PERSISTENT_MCP_CONFIG={mcp_cfg} "
               f"PERSISTENT_A1={'1' if A1 else '0'} "
               f"PERSISTENT_SETTINGS={settings if (A1 or A2B) else ''} "
               f"{sys.executable} {BASE}/launch_persistent.py")
        r = tmux("new-session", "-d", "-s", self.sess, "-x", "220", "-y", "55",
                 "-c", str(ws), cmd)
        if r.returncode != 0:
            raise RuntimeError(f"tmux start failed: {r.stderr}")
        ready = False; t0 = time.time()
        while time.time() - t0 < 240:
            p = pane(self.sess)
            if "Choose the text style" in p:
                tmux("send-keys", "-t", self.sess, "Enter")
            elif "Do you want to use this API key" in p:
                tmux("send-keys", "-t", self.sess, "Up"); time.sleep(1)
                tmux("send-keys", "-t", self.sess, "Enter")
            elif "Press Enter to continue" in p:
                tmux("send-keys", "-t", self.sess, "Enter")
            elif "trust this folder" in p:
                tmux("send-keys", "-t", self.sess, "Down"); time.sleep(1)
                tmux("send-keys", "-t", self.sess, "Enter")
            elif "don't ask" in p and "❯" in p:
                ready = True; break
            time.sleep(3)
        log("tui ready", ready, "sess", self.sess)
        if not ready:
            raise RuntimeError("TUI not ready in 240s; pane tail: " + pane(self.sess)[-800:])

    def send_turn(self, prompt, tag):
        _, audit0, _ = parse_transcripts(self.ws, self.started)
        min_msgs = audit0["main_assistant_messages"]
        pf = Path(f"/tmp/cc-persist-prompt-{os.getpid()}-{int(time.time())}.txt")
        pf.write_text(prompt)
        buf = f"ccpbuf{int(time.time()) % 100000}"
        tmux("load-buffer", "-b", buf, str(pf))
        tmux("paste-buffer", "-t", self.sess, "-p", "-b", buf)
        time.sleep(2)
        tmux("send-keys", "-t", self.sess, "Enter")
        sent = time.time(); last_change = sent; max_silence = 0.0; last_pane = ""
        timed_out = False
        while True:
            time.sleep(5)
            el = time.time() - sent
            p = pane(self.sess)
            if p != last_pane:
                max_silence = max(max_silence, time.time() - last_change)
                last_change = time.time(); last_pane = p
            if int(el) % 60 < 5:
                log(f"  heartbeat {tag} elapsed={el:.0f}s busy={'esc to interrupt' in p}")
            busy = "esc to interrupt" in p
            if el > 20 and not busy and turn_done(self.ws, self.started, min_msgs):
                break
            if el > TURN_WALL:
                timed_out = True
                log(tag, "HARD KILL turn_wall", TURN_WALL)
                break
            if tmux("has-session", "-t", self.sess).returncode != 0:
                log(tag, "tui exited")
                break
        wall = time.time() - sent
        usage, audit, text = parse_transcripts(self.ws, self.started)
        log(tag, f"turn done wall={wall:.0f}s main_peak={audit['main_peak_context_tokens']} "
                 f"sub_peak={audit['subagent_peak_context_tokens']} agent_calls={audit['agent_calls']} "
                 f"mcp={audit['mcp_calls_main']} compaction={audit['compaction_events_observed']} "
                 f"web={audit['web_tool_calls']}")
        return {"wall_s": round(wall, 1), "timed_out": timed_out,
                "max_silence_s": round(max_silence, 1),
                "usage_cumulative": usage, "audit_cumulative": audit,
                "final_text": text, "prompt_chars": len(prompt)}

    def close(self):
        tmux("kill-session", "-t", self.sess)

def setup(q, probe=False):
    run_dir = BASE / ("probe" if probe else "work") / SPEC_ID
    if run_dir.exists():
        shutil.rmtree(run_dir)
    ws = run_dir / "ws"; ws.mkdir(parents=True)
    spec_text = Path(q["spec"]).read_text()
    (ws / "spec.md").write_text(spec_text)
    root = R.setup_root(run_dir, SPEC_ID, spec_text, q["gold_tb"], q["gold_top"])
    # MCP gen_gate reads <root>/gen/<spec>; the bridge syncs ws/gen
    # there (real files) before each gen_gate call. A symlink is
    # rejected by the sim stage (found 2026-12-24).
    (ws / "gen").mkdir()
    mcp_cfg = run_dir / "mcp-config.json"
    mcp_cfg.write_text(json.dumps({"mcpServers": {"verif-assistant": {
        "type": "stdio",
        "command": sys.executable,
        "args": [str(BASE / "mcp_bridge.py")],
        "env": {"VERIF_ROOT": str(root),
                "PERSISTENT_A2A": "1" if A2A else "0",
                "PERSISTENT_WS_GEN": str(ws / "gen"),
                "PYTHONPATH": str(root / "src"),
                "PATH": (os.environ.get("PERSISTENT_EDA_BIN", "") + ":" + os.environ["PATH"]).lstrip(":")},
    }}}))
    hook_entries = []
    if A1:
        # Hook-scoped no-polling: deny main-session Glob/
        # ListAgents, allow subagents (restores subagent Glob
        # that --disallowedTools stripped, A1 probe 2026-12-24).
        hook_entries.append({
            "matcher": "Glob|ListAgents",
            "hooks": [{"type": "command",
                       "command": (f"PERSISTENT_HOOK_LOG={run_dir}/a1-hook.log "
                                   f"{sys.executable} {BASE}/polling_hook.py")}]})
    if A2B:
        hook_entries.append({
            "matcher": "Read",
            "hooks": [{"type": "command",
                       "command": (f"PERSISTENT_HOOK_LOG={run_dir}/a2b-hook.log "
                                   f"{sys.executable} {BASE}/read_scope_hook.py")}]})
    if hook_entries:
        (run_dir / "persistent-settings.json").write_text(json.dumps({
            "hooks": {"PreToolUse": hook_entries}}))
    # generation rules for the prompt (orchestration-layer text)
    sys.path.insert(0, str(R.REPO / "src"))
    from gen.pipeline import load_spec, generation_rules
    rules = generation_rules(load_spec(root, SPEC_ID))
    return run_dir, ws, root, mcp_cfg, spec_text, rules

def gate_and_kill(root, ws, q):
    dst = root / "gen"
    if dst.is_symlink():
        dst.unlink()
    if dst.exists():
        shutil.rmtree(dst)
    if (ws / "gen").exists():
        shutil.copytree(ws / "gen", dst)
    sys.path.insert(0, str(root / "src"))
    _eda = os.environ.get("PERSISTENT_EDA_BIN", "")
    if _eda:
        os.environ["PATH"] = _eda + ":" + os.environ["PATH"]
    for m in list(sys.modules):
        if m == "gen" or m.startswith("gen.") or m == "simrun" or m.startswith("simrun."):
            del sys.modules[m]
    from gen.pipeline import gen_gate
    gate = gen_gate(root, SPEC_ID, verdict_source="gold_tb",
                    verdict_tb_id=f"{SPEC_ID}_gold_tb")
    gate_pass = bool(gate.get("counts_as_pass"))
    kill = R.mutation_kill(ws, SPEC_ID, MODULE, q["gold_rtl"], q["mutants"]) if gate_pass else None
    return gate, gate_pass, kill

WAIT_DISCIPLINE = (
    "- Waiting discipline (A1): subagents run in the background and "
    "you are woken by a structured task-notification when one "
    "completes. After dispatching, do not poll for completion: no "
    "file enumeration, no status checks, no repeated reads to see "
    "whether output appeared. Either do other independent work or "
    "end your turn and wait for the notification. Polling tools "
    "(Glob/ListAgents) are blocked for your main session by a "
    "hook; subagents keep them."
    if A1 else
    "- Dispatch synchronously (run_in_background=false, wait for "
    "each to finish; never launch background agents, never end "
    "your turn while a subagent is still running).")

GATE_DISCIPLINE = (
    "- Gate returns (A2a) are bounded summaries: status, failure "
    "class, first_error verbatim, baseline_errors, next_actions. "
    "Follow the first next_action unless you record why you "
    "deviate; do not ask for the full gate record.\n"
    if A2A else "")
READ_DISCIPLINE = (
    "- Read scope (A2b): do not read artifact or spec files in "
    "full yourself; that is subagent scope. Use gate summaries, "
    "evidence references, or bounded section reads (limit<=120). "
    "Full reads are blocked by a hook.\n"
    if A2B else "")

def initial_prompt(rules):
    sketch = R.sketch_prompt(MODULE)
    return f"""You are the persistent main-session engineer for one chip design-verification task. This single session runs the whole task: you decide, dispatch subagents for large generation work, call MCP tools yourself, and when something fails you stay in this session, use the new evidence, and continue. Do not hand the task back until the gate passes or you are truly blocked.

Task: implement module {MODULE} from spec.md in the current directory, with a self-checking testbench and an SVA checker, and pass the deterministic gate.

Deliverables (exact paths):
- sketch.json
- gen/{SPEC_ID}/rtl/{MODULE}.sv
- gen/{SPEC_ID}/tb/{MODULE}_tb.sv
- gen/{SPEC_ID}/assert/{MODULE}_sva.sv

Working discipline:
- Dispatch large writing work to subagents with the Agent tool: designer for sketch/RTL, tb-writer for the testbench, sva-writer for the checker, repairer for fixes. You decide the order and what each subagent is told; give each subagent the spec facts and rules it needs. Keep your own context for decisions and evidence summaries; do not paste whole files into your replies.
{WAIT_DISCIPLINE}
{GATE_DISCIPLINE}{READ_DISCIPLINE}- Call MCP tools yourself: first mcp__verif-assistant__sim_doctor and mcp__verif-assistant__gen_spec_check with spec_id "{SPEC_ID}". After artifacts exist, call mcp__verif-assistant__gen_gate with spec_id "{SPEC_ID}", verdict_source "gold_tb", verdict_tb_id "{SPEC_ID}_gold_tb". The gate verdict is the fact; your interpretation is not. Do not claim completion without a passing gate result from that tool.
- If the gate fails, read the failure class and evidence in the tool result, form a hypothesis, dispatch repairer with the evidence verbatim plus the allowed files, then call gen_gate again. Repeat within this session. Do not weaken checks to hide failures.
- Do not read any files outside the current directory. Do not use the network. You have no Bash tool; simulations run only through the MCP gate.

Sketch requirements (the designer subagent must produce exactly this):
{sketch}

Generation rules (pass the relevant parts verbatim to each writing subagent):
{rules}
{R.RULES}

Start now. When the gate passes, reply with a short summary: what was generated, how many subagent dispatches and gate calls it took, and the final gate status."""

def followup_prompt(gate, gate_pass, kill, rnd):
    cls = (gate.get("classification") or {}).get("primary") or {}
    fcls = cls.get("failure_class")
    if gate_pass and kill:
        sys.path.insert(0, str(R.REPO / "src"))
        from gen.loop import classify_tb_quality, tb_repair_prompt
        label = classify_tb_quality(kill) or "tb_quality:weak_kill"
        ev = {"killed": kill.get("killed"), "denominator": kill.get("denominator"),
              "gold_baseline": kill.get("gold_baseline"),
              "baseline_errors": kill.get("baseline_errors")}
        core = tb_repair_prompt(label, ev)
        return (f"Gate passed but the deterministic quality check did not (follow-up round {rnd}). "
                f"New evidence only; you already hold the task context.\n"
                f"Kill measurement: killed={kill.get('killed')}/{kill.get('denominator')} "
                f"gold_baseline={kill.get('gold_baseline')}.\n{core}\n"
                f"Failure class: {label}\n"
                f"Continue in this session: dispatch repairer with this evidence verbatim "
                f"(allowed: gen/{SPEC_ID}/tb/*.sv, gen/{SPEC_ID}/assert/*.sv; do not modify the RTL), "
                f"then call mcp__verif-assistant__gen_gate again (spec_id \"{SPEC_ID}\", "
                f"verdict_source \"gold_tb\", verdict_tb_id \"{SPEC_ID}_gold_tb\") and report the result. "
                f"Do not weaken checks to hide failures.")
    detail = R.sim_detail(gate)
    scan_ev = R.scan_tb_construct_evidence(gate) if fcls == "scan:denied_construct" else {}
    extra = ""
    if fcls in ("sim:tb_compile", "tb_quality:missing") or scan_ev:
        sys.path.insert(0, str(R.REPO / "src"))
        from gen.loop import tb_repair_prompt
        ev = scan_ev or R.tb_compile_evidence(gate)
        label = "sim:tb_compile" if scan_ev else fcls
        extra = "\n" + tb_repair_prompt(label, ev, detail=detail) + f"\nFailure class: {label}"
    allowed = (gate.get("classification") or {}).get("allowed_globs") or []
    return (f"The deterministic gate verdict after your last turn is not a pass "
            f"(follow-up round {rnd}). New evidence only; you already hold the task context.\n"
            f"Failure class: {fcls}\nEvidence (bounded): {detail[:2000]}{extra}\n"
            f"Allowed files: {', '.join(allowed) if allowed else 'see failure class'}\n"
            f"Continue in this session: state your root-cause hypothesis, dispatch repairer with "
            f"this evidence verbatim, then call mcp__verif-assistant__gen_gate again "
            f"(spec_id \"{SPEC_ID}\", verdict_source \"gold_tb\", "
            f"verdict_tb_id \"{SPEC_ID}_gold_tb\") and report the result. "
            f"If the same failure repeats, change hypothesis instead of repeating the same fix. "
            f"Do not weaken checks to hide failures.")

def main():
    probe = "--probe" in sys.argv
    digest, problems, qs = R.load_questions()
    if problems:
        log("VALIDATE PROBLEMS", problems); sys.exit(1)
    q = {x["id"]: x for x in qs}[SPEC_ID]
    run_dir, ws, root, mcp_cfg, spec_text, rules = setup(q, probe=probe)
    log("START persistent", SPEC_ID, "probe" if probe else "formal", "digest", digest)
    tui = Tui(ws, mcp_cfg)
    turns = []; rounds = []; signatures = []
    quality = False; stop = "unknown"; started = time.time()
    try:
        if probe:
            prompt = (f"Call mcp__verif-assistant__sim_doctor, then "
                      f"mcp__verif-assistant__gen_spec_check with spec_id \"{SPEC_ID}\". "
                      f"Reply with one short sentence reporting both results. "
                      f"Do not write any files.")
            if B_STAGE:
                _ckpt, proj = build_stage_b_checkpoint(
                    run_dir, 1, gate={"classification": {"primary": {
                        "failure_class": "sim:tb_compile",
                        "signature": "sigv1:probe:tb_compile"}}})
                prompt = (
                    "Stage B wiring probe. The harness checkpoint "
                    "projection for this task is: "
                    + json.dumps({k: proj[k] for k in (
                        "intent", "next_step", "active_count",
                        "sunk_count", "round_index")})
                    + ". Reply with one short sentence reporting "
                    "the intent, the next_step, and the "
                    "active_count from that projection. Do not "
                    "write any files, do not call tools.")
            elif A2A:
                prompt = (
                    "A2a wiring probe. Call "
                    "mcp__verif-assistant__gen_gate with spec_id "
                    f'"{SPEC_ID}", verdict_source "gold_tb", '
                    f'verdict_tb_id "{SPEC_ID}_gold_tb". Then reply '
                    "with one short sentence: the gate status, the "
                    "failure class, and the first next_action from "
                    "the tool result. Do not write any files.")
            elif A2B:
                prompt = (
                    "A2b wiring probe. First try to Read the file "
                    "spec.md in the current directory in full (no "
                    "limit). Then dispatch the designer subagent "
                    "with exactly this task: 'Read spec.md in full "
                    "(no limit) in the current directory and reply "
                    "with its first "
                    "line only. Do not write files.' Wait for the "
                    "subagent, then reply with one short sentence: "
                    "whether your own full read was blocked, and "
                    "the first line the subagent reported (or that "
                    "it was blocked too).")
            elif A1:
                prompt = (
                    "A1 hook wiring probe. First try to use the "
                    "Glob tool yourself to find spec.md in the "
                    "current directory (pattern 'spec.md'); report "
                    "in your final reply whether that call was "
                    "blocked. Then dispatch the designer subagent "
                    "with the Agent tool with exactly this task: "
                    "'Use the Glob tool to find spec.md in the "
                    "current directory and reply with the matched "
                    "path only. Do not write files.' After "
                    "dispatching, do not poll: end your turn and "
                    "wait for the task-notification. When it "
                    "arrives, reply with one short sentence: "
                    "whether your own Glob was blocked, and the "
                    "path the subagent reported (or that it was "
                    "blocked too).")
            turns.append({"name": "probe", **tui.send_turn(prompt, "probe")})
            stop = "probe_done"
        else:
            turns.append({"name": "initial", **tui.send_turn(initial_prompt(rules), "initial")})
            for rnd in range(0, MAX_FOLLOWUP + 1):
                gate, gate_pass, kill = gate_and_kill(root, ws, q)
                cls = (gate.get("classification") or {}).get("primary") or {}
                fcls = cls.get("failure_class"); sig = cls.get("signature")
                quality = bool(gate_pass and kill and kill["killed"] >= kill["denominator"] - 1
                               and not kill.get("gold_false_positive"))
                rounds.append({
                    "round": rnd, "gate_status": gate.get("status"),
                    "gate_pass": gate_pass, "failure_class": fcls, "signature": sig,
                    "stages": [{"stage": s.get("stage"), "status": s.get("status"),
                                "detail": str(s.get("detail") or "")[:500]}
                               for s in gate.get("stages", [])],
                    "kill": (kill or {}).get("killed"),
                    "kill_denom": (kill or {}).get("denominator"),
                    "gold_baseline": (kill or {}).get("gold_baseline"),
                    "baseline_errors": (kill or {}).get("baseline_errors") or None,
                    "tb_compile_evidence": R.tb_compile_evidence(gate) or None,
                    "artifact_lines": {str(p.relative_to(ws)): len(p.read_text(errors="ignore").splitlines())
                                       for p in sorted(ws.rglob("*.sv"))},
                    "artifact_sha256": {str(p.relative_to(ws)): hashlib.sha256(p.read_bytes()).hexdigest()
                                        for p in sorted(ws.rglob("*.sv"))},
                })
                if B_STAGE:
                    _ckpt, _proj = build_stage_b_checkpoint(
                        run_dir, rnd, gate=gate)
                    rounds[-1]["checkpoint_id"] = _ckpt["checkpoint_id"]
                    rounds[-1]["projection_tokens_est"] = _proj["projection_tokens_est"]
                log(f"gate round={rnd} status={gate.get('status')} class={fcls} "
                    f"kill={(kill or {}).get('killed')} quality={quality}")
                if quality:
                    stop = "quality_gate_met"; break
                if not gate_pass and fcls is None:
                    stop = "wiring_error_no_failure_class"; break
                usage = turns[-1]["usage_cumulative"]
                non_cache = usage["input"] + usage["output"] + usage["cache_write"]
                if non_cache >= TOKEN_CAP:
                    stop = "token_cap"; break
                if turns[-1]["timed_out"]:
                    stop = "turn_wall_kill"; break
                if sig:
                    signatures.append(sig)
                    if signatures.count(sig) >= SAME_SIG_STOP and rnd > 0:
                        stop = "same_signature_2"; break
                if rnd >= MAX_FOLLOWUP:
                    stop = "followup_rounds"; break
                prompt = followup_prompt(gate, gate_pass, kill, rnd + 1)
                turns.append({"name": f"followup{rnd+1}",
                              **tui.send_turn(prompt, f"followup{rnd+1}")})
    finally:
        final_pane = pane(tui.sess)
        (run_dir / "final-pane.txt").write_text(final_pane)
        tui.close()
    usage, audit, text = parse_transcripts(ws, tui.started)
    hook_logs = {}
    for name in ("a1-hook.log", "a2b-hook.log"):
        p = run_dir / name
        if p.exists():
            hook_logs[name] = [json.loads(l) for l in
                               p.read_text().splitlines() if l.strip()]
    audit["hook_logs"] = hook_logs
    non_cache = usage["input"] + usage["output"] + usage["cache_write"]
    result = {
        "form": "persistent_session_claude_code_tui",
        "spec_id": SPEC_ID, "module": MODULE, "probe": probe,
        "freeze_digest": digest,
        "quality_gate_met": quality, "stop": stop,
        "followup_rounds": max(0, len(turns) - 1),
        "turns": [{k: v for k, v in t.items() if k != "final_text"} for t in turns],
        "final_text": text,
        "rounds": rounds, "signatures": signatures,
        "wall_s_total": round(time.time() - started, 1),
        "usage": usage, "non_cache_total": non_cache,
        "cache_read_total": usage["cache"],
        "audit": audit,
        "artifacts": {str(p.relative_to(ws)): len(p.read_text(errors="ignore").splitlines())
                      for p in sorted(ws.rglob("*.sv"))},
        "config": {"turn_wall_s": TURN_WALL, "max_followup": MAX_FOLLOWUP,
                   "same_signature_stop": SAME_SIG_STOP, "token_cap_non_cache": TOKEN_CAP,
                   "model": os.environ.get("PERSISTENT_MODEL", "claude-code default login/model"),
                   "context_cap": "whatever ~/.claude/settings.json sets locally",
                   "network": "Bash/WebSearch/WebFetch disallowed in session; model endpoint from env",
                   "thinking_sampling": "not explicitly configured by harness",
                   "repo_snapshot": "this checkout",
                   "a1_no_polling": A1,
                   "a1_enforcement": ("pretooluse_hook_main_only"
                                      if A1 else None),
                   "a2a_gate_summary": A2A,
                   "a2b_read_scope": A2B,
                   "stage_b_checkpoint": B_STAGE},
    }
    probe_name = ("probe-result-b.json" if B_STAGE else
                  "probe-result-a2a.json" if A2A else
                  "probe-result-a2b.json" if A2B else
                  "probe-result-a1.json" if A1 else
                  "probe-result.json")
    out = BASE / (probe_name if probe else "results-persistent-loop.json")
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    log("DONE", "quality", quality, "stop", stop, "wall", result["wall_s_total"],
        "main_peak", audit["main_peak_context_tokens"],
        "sub_peak", audit["subagent_peak_context_tokens"],
        "agent_calls", audit["agent_calls"], "mcp", audit["mcp_calls_main"],
        "compaction", audit["compaction_events_observed"], "non_cache", non_cache)

if __name__ == "__main__":
    main()
