#!/usr/bin/env python3
"""Helpers for the persistent-session Claude Code harness.

Extracted from the local eval harness (2026-12-24) so the repo
copy is self-contained: prompt rules, gate-root setup, mutation
kill, gate-evidence extraction and frozen evalset loading.
REPO is this repository checkout (tools/claude-code-persistent
-> repo root); override with PERSISTENT_REPO if needed.
"""
import json, os, re, shutil, subprocess, sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
REPO = Path(os.environ.get("PERSISTENT_REPO", BASE.parents[1]))

def log(*a):
    print(*a, flush=True)

RULES = ("Rules: do not run simulations or iterate beyond writing the requested file(s); "
         "do not use the network; do not read any files outside the current directory; "
         "RTL must not contain $finish/$fatal/$stop, force/release, bind, defparam, DPI, "
         "or hierarchical references; no lint waiver comments. "
         "Files must end with a newline. Keep each file focused and complete.")

def sketch_prompt(module):
    return f"""Read spec.md in the current directory. It is the complete specification for module {module}.
Write exactly one file sketch.json: a JSON object with exactly these fields:
- "representation": string <=500 chars, chosen implementation representation
- "semantic_risks": object with exactly keys width_signedness, reset, timing_latency, handshake_backpressure, storage, overflow_underflow, undefined_inputs, parameterization; each a list of 1-8 short strings (<=300 chars) naming the concrete risk from the spec, or ["none"] if truly none
- "evidence_plan": list of 1-8 short strings: what failure evidence you would want first if generation fails
- "repair_targets": list of 1-8 short strings: likely repair targets in priority order
- "requested_budget": {{"max_steps": 4, "max_output_tokens_per_step": 32768}}
Do not write any other file. {RULES} Reply with one short sentence."""

def setup_root(run_dir, spec_id, spec_text, gold_tb_src, gold_top):
    root = run_dir/"eval-root"
    if root.exists(): shutil.rmtree(root)
    root.mkdir(parents=True)
    for d in ["src","configs","scripts"]:
        if (REPO/d).exists(): shutil.copytree(REPO/d, root/d, ignore=shutil.ignore_patterns("__pycache__"))
    (root/"specs").mkdir(); (root/"specs"/f"{spec_id}.md").write_text(spec_text)
    (root/"verdict").mkdir()
    shutil.copy(gold_tb_src, root/"verdict"/Path(gold_tb_src).name)
    (root/"configs"/"verdict_tbs.toml").write_text(
        f'[verdict_tbs.{spec_id}_gold_tb]\nsource = "verdict/{Path(gold_tb_src).name}"\n'
        f'top = "{gold_top}"\ntest = "verdict"\ntool = "icarus"\nsource_kind = "gold"\n')
    return root

def _bounded_out(txt):
    # Keep head (first ERROR lines) + tail (checks/errors summary);
    # tail-only truncation dropped the first mismatches of
    # gold_false_positive baselines (2026-12-22 decomposition).
    return txt if len(txt) <= 64000 else txt[:60000]+"\n...\n"+txt[-4000:]

def run_tb(rtl, tb, top, tmp):
    tmp.mkdir(parents=True, exist_ok=True)
    out = tmp/"sim.vvp"
    c = subprocess.run(["iverilog","-g2012","-s",top,"-o",str(out),str(rtl),str(tb)],
                       capture_output=True, text=True, timeout=60)
    if c.returncode==134 or c.returncode<0:
        # iverilog abort: tool defect, classify_tb_quality -> tool:crash,
        # never a model repair round (PR #40 packet_fifo queue case).
        return ("tool_crash",_bounded_out(c.stdout+c.stderr))
    if c.returncode!=0: return ("compile_error",_bounded_out(c.stdout+c.stderr))
    try:
        r = subprocess.run(["vvp",str(out)], capture_output=True, text=True, timeout=30)
        txt = r.stdout+r.stderr
        m = re.search(r"errors=(\d+)", txt)
        if m: return ("fail" if int(m.group(1))>0 else "pass", _bounded_out(txt))
        if r.returncode!=0 or FAIL_RE.search(txt): return ("fail", _bounded_out(txt))
        return ("pass", _bounded_out(txt))
    except subprocess.TimeoutExpired:
        return ("timeout","")

def mutation_kill(ws, spec_id, module, gold_rtl, mutants):
    tb = ws/"gen"/spec_id/"tb"/f"{module}_tb.sv"
    if not tb.exists(): return {"status":"no_generated_tb","killed":0,"denominator":len(mutants)}
    tmp = ws/"killtmp"
    base, base_out = run_tb(gold_rtl, tb, f"{module}_tb", tmp)
    # Gold FP evidence wiring: first ERROR lines + summary into the
    # kill record (saved in results JSON) and the repair evidence;
    # without it the gold repair round is blind (2026-12-22).
    sys.path.insert(0, str(REPO/"src"))
    from gen.loop import extract_baseline_errors
    baseline_errors = extract_baseline_errors(base_out) if base != "pass" else ""
    kills=[]
    for mut in mutants:
        st,_ = run_tb(mut, tb, f"{module}_tb", tmp)
        kills.append({"mutant":Path(mut).name,"result":st,"killed":st=="fail"})
    return {"gold_baseline":base,"gold_false_positive":base!="pass",
            "baseline_errors":baseline_errors,
            "killed":sum(k["killed"] for k in kills),"denominator":len(kills),
            "detail":kills}

def tb_compile_evidence(gate):
    """data.evidence of the tb_compile stage, or {} if absent."""
    for st in gate.get("stages",[]):
        if st.get("stage") == "tb_compile":
            ev = (st.get("data") or {}).get("evidence")
            if not isinstance(ev, dict):
                return {}
            ev = dict(ev)
            # Probe finding: first_error carries the local absolute
            # path (pipeline comment promises basename only); strip
            # it harness-side before it reaches a repair prompt.
            if ev.get("first_error"):
                ev["first_error"] = re.sub(
                    r"(?:/[\w.\-]+)+/", "", str(ev["first_error"]))
            return ev
    return {}

def scan_tb_construct_evidence(gate):
    """Adapted evidence when scan fails only on TB construct hits.

    Probe finding (2026-12-22, archived crc/packet artifacts): the
    PR #40 scan blacklist intercepts before the tb_compile stage and
    the gate returns early with scan:denied_construct, so the
    sim:tb_compile route alone would miss the main compile_error
    path and fall back to the generic repair prompt (no minimal-
    change / do-not-strengthen instruction). When every scan
    problem is a TB construct hit, adapt data.evidence.hits to the
    tb_repair_prompt evidence shape; mixed scan failures (RTL deny,
    waiver, include) return {} and keep the generic route."""
    for st in gate.get("stages",[]):
        if st.get("stage") != "scan" or st.get("status") != "fail":
            continue
        ev = (st.get("data") or {}).get("evidence") or {}
        hits = ev.get("hits") or []
        detail = str(st.get("detail") or "")
        if not hits or "(tb_compile:" not in detail:
            return {}
        # Mixed scan failures keep the generic route: any non-TB-
        # construct problem marker in the detail disqualifies.
        # (Segment splitting cannot be used: alternatives contain
        # "; " themselves.)
        mixed = ("lint_waiver_attempt", "include escapes",
                 "verdict marker string", "DPI-C import",
                 "file/system task", "simulation control in RTL",
                 "force/bind/defparam", "hierarchical assignment")
        if any(m in detail for m in mixed):
            return {}
        first = hits[0]
        return {"type": "tb_construct_blacklist",
                "construct": first.get("construct"),
                "file": first.get("file"), "line": first.get("line"),
                "first_error": (f"{first.get('file')}:{first.get('line')}: "
                                f"TB construct {first.get('construct')} "
                                f"not in Icarus 12 subset"),
                "blacklist_hits": hits[:20]}
    return {}

def sim_detail(gate):
    for st in gate.get("stages",[]):
        if st.get("status") in ("fail","error"):
            d = str(st.get("detail") or "")
            data = st.get("data") or {}
            sim = data.get("sim") or {}
            extra = {k:sim.get(k) for k in ("status","checks","errors","exit_code") if k in sim}
            logtail = str(sim.get("log_tail") or sim.get("stdout_tail") or "")[-800:]
            # PR #40: tb_compile stage carries data.evidence
            # (blacklist_hits/construct/first_error); serialize it
            # bounded so the repair prompt sees the first error.
            evidence = data.get("evidence")
            ev_text = ""
            if isinstance(evidence, dict) and evidence:
                ev_text = "evidence=" + json.dumps(
                    evidence, ensure_ascii=False)[:1200]
            return f"stage={st.get('stage')} {d} {extra} {ev_text} {logtail}".strip()
    return gate.get("status","unknown")

def load_questions():
    sys.path.insert(0, str(REPO/"src"))
    from gen.evalset import load_evalset, validate_evalset
    es = load_evalset(REPO)
    problems = validate_evalset(es)
    log("freeze_digest", es.freeze_digest(), "validate_problems", problems)
    qs=[]
    for q in es.questions:
        qs.append({"id":q.id,"module":q.module,"layer":q.layer,
                   "spec":str(REPO/q.spec),"gold_rtl":str(REPO/q.gold_rtl),
                   "gold_tb":str(REPO/q.gold_tb),
                   "gold_top":Path(q.gold_tb).stem,
                   "mutants":[str(REPO/m.path) for m in q.killable]})
    return es.freeze_digest(), problems, qs

