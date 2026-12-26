"""Formal evidence F0 observe / F1 evidence (formal-evidence-integration-design.md).

Deterministic only -- this module never calls a model. It translates
the supported concurrent-SVA subset to immediate assertions, drives
SymbiYosys (prove first, BMC fallback) per assertion, replays
counterexamples in Verilator --assert simulation, and returns a
graded evidence block. F0 is observe-only: the block never feeds
quality_gate_met / counts_as_pass, grades are never merged into a
single pass/fail, and unsupported constructs are reported per
assertion, never silently dropped.

Translation rules are the frozen spike rules
(formal-replay-spike-preregistration.md): single clock
@(posedge clk), optional disable iff, |-> / |=> / plain consequent,
$past/$rose/$fell/$stable pass through, ===/!== rewritten to ==/!=
(2-state semantics), $isunknown rewritten to 1'b0 and flagged --
a consequent that becomes constant-true is graded vacuous, not
proven. Immediate assertions in the checker tracking model are
stripped from per-assertion checkers and counted (their own
distribution is F2, design section 8 R5); they are never graded
here and the count is declared in the block.

Toolchain: OSS CAD Suite pinned (spike: 2026-12-24, Yosys
0.72+113 / sby 0.72 / bitwuzla 0.9.1). Discovery order:
FORMAL_BIN_DIR env, ~/workspace/tools/oss-cad-suite/oss-cad-suite/bin,
then PATH. Engine versions and suite sha256 (FORMAL_SUITE_SHA256
env) go into every block; cross-version results are not directly
comparable. Missing tools -> status skipped, never a failure.
CI does not install the suite: CI runs only the offline unit
tests for translation/grading; real sby runs are local.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Mapping

FORMAL_SCHEMA_VERSION = 1
FORMAL_MODES = ("off", "observe", "evidence")
CLASSIFICATIONS = ("checker_suspect", "env_assumption_missing",
                   "rtl_suspect", "unknown")
GRADES = ("proven_unbounded", "bounded_pass", "counterexample",
          "inconclusive", "unsupported", "vacuous")
FORMAL_GRADES = GRADES
# Design section 6.1 suggested budgets; F0 measures prove-first
# wall-clock before these are frozen as commitments.
DEFAULT_PER_ASSERTION_TIMEOUT_S = 180.0
DEFAULT_BUDGET_S = 600.0
BMC_DEPTH = 64
PROVE_DEPTH = 20
COVER_DEPTH = 64

UNSUPPORTED_TOKENS = (
    "##", "[*", "[=", "[->", "s_eventually", "until", "throughout",
    "within", "intersect", "first_match", "accept_on", "reject_on",
    "implies", "strong(", "weak(", "nexttime", "eventually",
    "cover property", "assume property", "restrict property",
)


class FormalError(ValueError):
    """Caller error (bad mode); tool faults never raise this."""


# --- translation -----------------------------------------------------

def _strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def _balanced(s: str, i: int) -> int:
    """i points at '('; return index of matching ')'."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "(":
            depth += 1
        elif s[j] == ")":
            depth -= 1
            if depth == 0:
                return j
    raise ValueError("unbalanced parens")


def _split_top(s: str, sep: str = ",") -> list[str]:
    parts, depth, cur = [], 0, ""
    for ch in s:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def _parse_module(src: str) -> tuple[str, list[tuple], int]:
    """Return (name, [(direction, width_str, name)], header_end)."""
    m = re.search(r"\bmodule\s+(\w+)", src)
    if not m:
        raise FormalError("no module declaration")
    name = m.group(1)
    j = src.find("(", m.end())
    if src[m.end():j].strip().startswith("#"):
        j = src.find("(", _balanced(src, j))
    k = _balanced(src, j)
    ports: list[tuple] = []
    last_dir = None
    for decl in _split_top(src[j + 1:k]):
        decl = " ".join(decl.split())
        if not decl:
            continue
        dm = re.match(r"(input|output|inout)\b\s*(.*)", decl)
        if dm:
            last_dir, rest = dm.group(1), dm.group(2)
        else:
            rest = decl
        rest = re.sub(r"^(wire|logic|reg|signed|unsigned)\s+", "", rest)
        rest = re.sub(r"^(wire|logic|reg|signed|unsigned)\s+", "", rest)
        wm = re.match(r"(\[[^\]]*\])\s*(.*)", rest)
        width = wm.group(1) if wm else ""
        pname = (wm.group(2) if wm else rest).strip().split("=")[0].strip()
        ports.append((last_dir, width, pname))
    return name, ports, k


def _find_top_op(s: str, ops: tuple) -> tuple[int, str | None]:
    depth, i = 0, 0
    while i < len(s):
        if s[i] in "([":
            depth += 1
        elif s[i] in ")]":
            depth -= 1
        elif depth == 0:
            for op in ops:
                if s.startswith(op, i):
                    return i, op
        i += 1
    return -1, None


def _replace_isunknown(expr: str) -> tuple[str, int]:
    n = 0
    while True:
        m = re.search(r"\$isunknown\s*\(", expr)
        if not m:
            return expr, n
        j = _balanced(expr, m.end() - 1)
        expr = expr[:m.start()] + "1'b0" + expr[j + 1:]
        n += 1


def _xf(expr: str | None, flags: list[str]) -> str | None:
    """2-state rewrites, flagged: $isunknown -> 1'b0, === -> ==."""
    if expr is None:
        return None
    out, n = _replace_isunknown(expr)
    if n:
        flags.append(f"isunknown_x{n}")
    c = out.count("===") + out.count("!==")
    if c:
        flags.append(f"case_eq_x{c}")
    return out.replace("===", "==").replace("!==", "!=")


def translate_body(body: str, *, clk: str = "clk") -> dict[str, Any]:
    """One concurrent-assert body -> kind/ant/cons/disable or reason."""
    b = " ".join(body.split())
    for tok in UNSUPPORTED_TOKENS:
        if tok in b:
            return {"status": "unsupported",
                    "reason": f"unsupported_construct: {tok}"}
    m = re.match(r"@\(\s*posedge\s+" + re.escape(clk) + r"\s*\)\s*(.*)", b)
    if not m:
        return {"status": "unsupported",
                "reason": f"unsupported_construct: clock not "
                          f"@(posedge {clk})"}
    rest = m.group(1)
    disable = None
    dm = re.match(r"disable\s+iff\s*\(", rest)
    if dm:
        j = _balanced(rest, dm.end() - 1)
        disable = rest[dm.end():j]
        rest = rest[j + 1:].strip()
    rest = rest.rstrip().rstrip(";").strip()
    idx, op = _find_top_op(rest, ("|=>", "|->"))
    if op:
        ant, cons = rest[:idx].strip(), rest[idx + len(op):].strip()
        kind = "nonoverlap" if op == "|=>" else "overlap"
    else:
        ant, cons, kind = None, rest.strip(), "plain"
    if not cons:
        return {"status": "unsupported",
                "reason": "unsupported_construct: empty consequent"}
    return {"status": "ok", "kind": kind, "antecedent": ant,
            "consequent": cons, "disable": disable}


def _emit_block(label: str, tr: dict, clk: str) -> tuple[str, list, bool]:
    flags: list[str] = []
    dis_x = _xf(tr["disable"], flags)
    ant_x = _xf(tr["antecedent"], flags)
    cons_x = _xf(tr["consequent"], flags)
    gate = f"!({dis_x})" if dis_x else "1'b1"
    if tr["kind"] == "overlap":
        code = (f"  always @(posedge {clk}) begin\n"
                f"    if (({gate}) && ({ant_x})) assert ({cons_x});\n"
                f"  end\n")
    elif tr["kind"] == "plain":
        code = (f"  always @(posedge {clk}) begin\n"
                f"    if ({gate}) assert ({cons_x});\n  end\n")
    else:
        p = f"pend_{label}"
        code = (f"  reg {p};\n  initial {p} = 1'b0;\n"
                f"  always @(posedge {clk}) begin\n"
                f"    if ({gate}) begin\n"
                f"      if ({p}) assert ({cons_x});\n"
                f"      {p} <= ({ant_x});\n"
                f"    end else begin\n"
                f"      {p} <= 1'b0;\n    end\n  end\n")
    vacuous = cons_x.replace(" ", "") in ("!(1'b0)", "!1'b0", "1'b1", "1")
    return code, flags, vacuous


def _emit_cover(tr: dict, clk: str) -> str:
    flags: list[str] = []
    dis_x = _xf(tr["disable"], flags)
    ant_x = _xf(tr["antecedent"], flags)
    gate = f"!({dis_x})" if dis_x else "1'b1"
    return (f"  always @(posedge {clk}) begin\n"
            f"    if (({gate}) && ({ant_x})) cover (1'b1);\n  end\n")


def _remove_immediate_asserts(src: str) -> tuple[str, int]:
    out, n, i = "", 0, 0
    pat = re.compile(r"(?:\w+\s*:\s*)?assert\s*\(")
    while True:
        m = pat.search(src, i)
        if not m:
            out += src[i:]
            return out, n
        if "property" in src[m.start():m.end() + 10]:
            out += src[i:m.end()]
            i = m.end()
            continue
        j = _balanced(src, m.end() - 1)
        k = j + 1
        em = re.match(r"\s*else\s*\$error\s*\(", src[k:])
        if em:
            k = _balanced(src, k + em.end() - 1) + 1
        sm = re.match(r"\s*;", src[k:])
        if sm:
            k += sm.end()
        out += src[i:m.start()] + "/*immediate-assert-stripped*/"
        i, n = k, n + 1


def translate_checker(rtl_src: str, sva_src: str, *, clk: str = "clk",
                      reset: str = "rst_n",
                      sva_name: str = "checker.sv",
                      extra_assumptions: list[Mapping[str, Any]]
                      | None = None) -> dict[str, Any]:
    """Translate one checker; every concurrent assertion gets a
    ledger entry (translated / vacuous / unsupported), none dropped.
    Returns ledger + generated sources (wrapper, per-assertion and
    cover checkers, direction-fixed original for replay)."""
    dut_name, dut_ports, _ = _parse_module(_strip_comments(rtl_src))
    src = re.sub(r"`timescale[^\n]*", "", _strip_comments(sva_src))
    chk_name, chk_ports, hdr_end = _parse_module(src)
    # Checker ports observe DUT signals: direction-fix header only.
    hdr_fixed, n_dir = re.subn(r"\boutput\b", "input", src[:hdr_end])
    src_fixed = hdr_fixed + src[hdr_end:]
    checker_orig = src_fixed

    props: dict[str, str] = {}

    def grab_prop(m: re.Match) -> str:
        props[m.group(1)] = m.group(2)
        return "/*property-removed*/"

    src_fixed = re.sub(r"property\s+(\w+)\s*;(.*?)endproperty",
                       grab_prop, src_fixed, flags=re.S)

    lines = sva_src.splitlines()

    def source_of(label: str) -> str:
        for i, line in enumerate(lines, 1):
            if re.search(r"\b" + re.escape(label) + r"\s*:\s*assert\s+"
                         r"property\b", line):
                return f"{sva_name}:{i}"
        return sva_name

    ledger: list[dict[str, Any]] = []
    out, i = "", 0
    pat = re.compile(r"(\w+)\s*:\s*assert\s+property\s*\(")
    while True:
        m = pat.search(src_fixed, i)
        if not m:
            out += src_fixed[i:]
            break
        j = _balanced(src_fixed, m.end() - 1)
        body = src_fixed[m.end():j].strip()
        k = j + 1
        em = re.match(r"\s*else\s*\$error\s*\(", src_fixed[k:])
        if em:
            k = _balanced(src_fixed, k + em.end() - 1) + 1
        sm = re.match(r"\s*;", src_fixed[k:])
        if sm:
            k += sm.end()
        via = f"property {body}" if body in props else "inline"
        body_full = props.get(body, body)
        tr = translate_body(body_full, clk=clk)
        entry: dict[str, Any] = {
            "id": m.group(1), "source": source_of(m.group(1)),
            "via": via, "body": " ".join(body_full.split())}
        ann = parse_checker_annotations(sva_src).get(m.group(1), {})
        entry["env_property"] = bool(ann.get("env_property"))
        entry["spec_refs"] = ann.get("spec_refs", [])
        if tr["status"] == "ok":
            code, flags, vacuous = _emit_block(m.group(1), tr, clk)
            entry.update(status="env_property" if entry["env_property"]
                         else "vacuous_2state" if vacuous
                         else "translated",
                         kind=tr["kind"], antecedent=tr["antecedent"],
                         consequent=tr["consequent"],
                         disable=tr["disable"], flags=flags,
                         vacuous_2state=vacuous, code=code,
                         cover_code=(_emit_cover(tr, clk)
                                     if tr["antecedent"] else None))
        else:
            entry.update(status="unsupported", reason=tr["reason"],
                         flags=[], vacuous_2state=False)
        ledger.append(entry)
        out += src_fixed[i:m.start()] + "/*concurrent-assert-removed*/"
        i = k

    stripped_src, n_imm = _remove_immediate_asserts(out)

    def xf_all(s: str) -> tuple[str, int, int]:
        s2, n1 = _replace_isunknown(s)
        n2 = s2.count("===") + s2.count("!==")
        return s2.replace("===", "==").replace("!==", "!="), n1, n2

    stripped_src, n_isu, n_ceq = xf_all(stripped_src)

    chk_w = {n: w for _, w, n in chk_ports}
    inputs = [(chk_w.get(n, w), n) for d, w, n in dut_ports
              if d == "input"]
    outputs = [(chk_w.get(n, w), n) for d, w, n in dut_ports
               if d == "output"]
    wrap = ["module formal_top(",
            ",\n".join(f"  input {w} {n}".replace("  ", " ")
                       for w, n in inputs),
            ");"]
    for w, n in outputs:
        wrap.append(f"  wire {w} {n};".replace("  wire  ", "  wire "))
    assumptions = []
    if any(n == reset for _, n in inputs):
        wrap.append(f"  initial assume(!{reset});")
        assumptions.append({
            "id": "asm_reset_initial", "kind": "reset",
            "statement": f"initial assume(!{reset})",
            "source": "harness",
            "justification": "cycle-0 reset, aligned with the "
                             "asynchronous reset pulse in replay; "
                             "sole default assumption (F0)"})
    for a in extra_assumptions or []:
        expr = _assumption_expr(a)
        if not expr:
            continue
        timing = a.get("timing", "initial")
        if timing == "always":
            wrap.append(f"  always @(posedge {clk}) assume({expr});")
        else:
            wrap.append(f"  initial assume({expr});")
        assumptions.append(dict(a))
    conns = ", ".join(f".{n}({n})" for _, _, n in dut_ports)
    wrap.append(f"  {dut_name} dut({conns});")
    chk_conns = ", ".join(f".{n}({n})" for _, _, n in chk_ports)
    wrap.append(f"  {chk_name} chk({chk_conns});")
    wrap.append("endmodule")

    def with_extra(extra: str) -> str:
        idx = stripped_src.rfind("endmodule")
        return stripped_src[:idx] + extra + stripped_src[idx:]

    checkers = {}
    for e in ledger:
        if e["status"] in ("translated", "vacuous_2state"):
            # env_property entries are excluded: environment
            # properties are not DUT obligations (design 5.2)
            checkers[e["id"]] = with_extra(e["code"])
            if e.get("cover_code"):
                checkers[f"cover:{e['id']}"] = with_extra(e["cover_code"])

    return {
        "dut": dut_name, "checker": chk_name,
        "dut_ports": dut_ports, "checker_ports": chk_ports,
        "direction_fixes": n_dir,
        "immediate_asserts_stripped": n_imm,
        "tracking_isunknown_replaced": n_isu,
        "tracking_case_eq_replaced": n_ceq,
        "assumptions": assumptions,
        "ledger": ledger,
        "wrapper_src": "\n".join(wrap) + "\n",
        "checker_orig_src": checker_orig,
        "checkers": checkers,
    }


def distribution_of(assertions: list[dict]) -> dict[str, int]:
    dist = {g: 0 for g in GRADES}
    for a in assertions:
        dist[a["grade"]] += 1
    return dist

# --- F1: classification, checker rules, weakening audit -------------

_IDENT_RE = re.compile(r"[A-Za-z_]\w*")
_SV_WORDS = frozenset(
    "posedge negedge disable iff property assert assume cover "
    "rose fell past stable isunknown clk rst_n".split())


def _idents(expr: str | None) -> set[str]:
    if not expr:
        return set()
    expr = re.sub(r"\d+'[bodh][0-9a-fA-FxzXZ_]+", " ", expr)
    expr = re.sub(r"\$(\w+)", r" \1 ", expr)
    return {t for t in _IDENT_RE.findall(expr) if t not in _SV_WORDS}


def parse_assertions(sva_src: str, *, clk: str = "clk") -> list[dict]:
    """Concurrent assertions in a checker: id/body/ant/cons/status.

    Deterministic parse shared by classification, checker-rule
    detection and the weakening audit; no model involvement."""
    src = re.sub(r"`timescale[^\n]*", "", _strip_comments(sva_src))
    props: dict[str, str] = {}

    def grab(m: re.Match) -> str:
        props[m.group(1)] = m.group(2)
        return "/*property-removed*/"

    src = re.sub(r"property\s+(\w+)\s*;(.*?)endproperty", grab,
                 src, flags=re.S)
    out: list[dict[str, Any]] = []
    for m in re.finditer(r"(\w+)\s*:\s*assert\s+property\s*\(", src):
        try:
            j = _balanced(src, m.end() - 1)
        except ValueError:
            continue
        body = src[m.end():j].strip()
        body_full = props.get(body, body)
        tr = translate_body(body_full, clk=clk)
        entry: dict[str, Any] = {
            "id": m.group(1), "body": " ".join(body_full.split()),
            "status": ("translated" if tr["status"] == "ok"
                       else "unsupported")}
        if tr["status"] == "ok":
            entry.update(kind=tr["kind"], antecedent=tr["antecedent"],
                         consequent=tr["consequent"],
                         disable=tr["disable"])
        else:
            entry["reason"] = tr["reason"]
        out.append(entry)
    return out


def _dut_directions(rtl_src: str | None) -> tuple[set[str], set[str]]:
    if not rtl_src:
        return set(), set()
    try:
        _, ports, _ = _parse_module(_strip_comments(rtl_src))
    except (FormalError, ValueError):
        return set(), set()
    return ({n for d, _, n in ports if d == "input"},
            {n for d, _, n in ports if d == "output"})


def classify_counterexample(
        entry: Mapping[str, Any], *, dut_inputs: set[str],
        dut_outputs: set[str], replay: str | None,
        proven_entries: list[Mapping[str, Any]] | None = None,
        gold_same_trigger: bool = False) -> dict[str, Any]:
    """Deterministic counterexample classification (design 4.1).

    Never model self-report: only mechanically checkable signals.
    Order matters -- replay first (invariant 5), then the pure
    environment shape, then checker shapes (gold / R1 / R2 /
    contradiction with a proven assertion), else rtl_suspect
    (design decision: one wasted repair round beats releasing a
    real bug)."""
    if replay != "reproduced":
        return {"classification": "unknown",
                "basis": [f"replay_{replay or 'not_run'}"]}
    ant = entry.get("antecedent") or ""
    cons = entry.get("consequent") or ""
    ant_ids, cons_ids = _idents(ant), _idents(cons)
    # R1: edge of a registered output, same-cycle input consequent
    # without $past alignment (spi a_accept_requires_start shape).
    for sig in re.findall(r"\$(?:rose|fell)\s*\(\s*(\w+)", ant):
        if sig in dut_outputs and cons_ids & dut_inputs \
                and "$past" not in cons:
            return {"classification": "checker_suspect",
                    "basis": [f"r1_registered_edge_same_cycle_input:"
                              f"{sig}"]}
    # Contradiction: a proven assertion accepts the same input and
    # produces the edge this assertion forbids without that input.
    for other in proven_entries or []:
        o_ant = _idents(other.get("antecedent"))
        o_cons = other.get("consequent") or ""
        if (cons_ids & dut_inputs) & o_ant and any(
                re.search(r"\b" + re.escape(sig) + r"\b", o_cons)
                for sig in re.findall(
                    r"\$(?:rose|fell)\s*\(\s*(\w+)", ant)):
            return {"classification": "checker_suspect",
                    "basis": ["contradicts_proven:"
                              + str(other.get("id"))]}
    # Environment property: consequent constrains only DUT inputs.
    if cons_ids and cons_ids <= dut_inputs:
        return {"classification": "env_assumption_missing",
                "basis": ["consequent_constrains_only_dut_inputs:"
                          + ",".join(sorted(cons_ids))]}
    if gold_same_trigger:
        return {"classification": "checker_suspect",
                "basis": ["gold_rtl_same_trigger"]}
    # R2 hold shape: antecedent is a lone checker-internal hold
    # flag (no completion guard), consequent compares a DUT output
    # to a checker-internal held value (spi a_rx_hold shape; the
    # guarded a_mosi_hold does not match and was proven).
    internal_ant = ant_ids - dut_inputs - dut_outputs
    internal_cons = cons_ids - dut_inputs - dut_outputs
    if ("hold" in str(entry.get("id", ""))
            and len(ant_ids) == 1 and internal_ant
            and cons_ids & dut_outputs and internal_cons):
        return {"classification": "checker_suspect",
                "basis": ["r2_hold_no_completion_exemption"]}
    return {"classification": "rtl_suspect",
            "basis": ["replay_reproduced_no_checker_or_env_shape"]}


def checker_rule_hits(sva_src: str, rtl_src: str | None = None,
                      *, clk: str = "clk") -> list[dict[str, Any]]:
    """R1-R5 deterministic checker-rule detection (design section 8).

    Hits are evidence for classification/repair prompts. Only the
    undeclared-assume hit is a hard scan intercept (design 4.3);
    the rest do not fail the scan stage, so existing gate verdicts
    do not change when a rule is added."""
    inputs, outputs = _dut_directions(rtl_src)
    hits: list[dict[str, Any]] = []
    lines = sva_src.splitlines()

    def line_of(pat: str) -> int | None:
        for i, line in enumerate(lines, 1):
            if re.search(pat, line):
                return i
        return None

    for e in parse_assertions(sva_src, clk=clk):
        ant, cons = e.get("antecedent") or "", e.get("consequent") or ""
        ant_ids, cons_ids = _idents(ant), _idents(cons)
        base = {"assertion_id": e["id"],
                "line": line_of(r"\b" + re.escape(e["id"])
                                + r"\s*:\s*assert\s+property\b")}
        for sig in re.findall(r"\$(?:rose|fell)\s*\(\s*(\w+)", ant):
            if (not outputs or sig in outputs) \
                    and cons_ids & inputs and "$past" not in cons:
                hits.append({**base, "rule": "R1",
                             "construct": f"$rose/$fell({sig}) |-> "
                                          "same-cycle input",
                             "alternative": "align with $past(input) "
                                            "or use |=> form"})
        internal_ant = ant_ids - inputs - outputs
        internal_cons = cons_ids - inputs - outputs
        if ("hold" in e["id"] and len(ant_ids) == 1 and internal_ant
                and cons_ids & outputs and internal_cons):
            hits.append({**base, "rule": "R2",
                         "construct": "hold assertion without "
                                      "completion-cycle exemption",
                         "alternative": "update the hold model in "
                                        "the completion cycle or "
                                        "exempt the done cycle"})
        r1_shape = any(sig in outputs for sig in re.findall(
            r"\$(?:rose|fell)\s*\(\s*(\w+)", ant))
        if cons_ids and inputs and cons_ids <= inputs \
                and not r1_shape:
            hits.append({**base, "rule": "R3",
                         "construct": "consequent constrains only "
                                      "DUT inputs (environment "
                                      "property)",
                         "alternative": "annotate // env_property "
                                        "and move to the "
                                        "environment model"})
        if "$isunknown" in e["body"]:
            hits.append({**base, "rule": "R4",
                         "construct": "$isunknown is constant-false "
                                      "under 2-state formal "
                                      "semantics (vacuous)",
                         "alternative": "assert a defined value "
                                        "after reset instead"})
    code = _strip_comments(sva_src)
    for m in re.finditer(r"\bassume\s*(?:property\s*)?\(", code):
        hits.append({"rule": "assume", "assertion_id": None,
                     "line": code.count("\n", 0, m.start()) + 1,
                     "construct": "undeclared assume in checker "
                                  "source",
                     "alternative": "assumptions come only from "
                                    "the declared assumption list"})
    # R5: immediate assertions inside async always_ff tracking.
    for m in re.finditer(r"always_ff\s*@\(([^)]*)\)", code):
        if "or" in m.group(1):
            hits.append({"rule": "R5", "assertion_id": None,
                         "line": code.count("\n", 0, m.start()) + 1,
                         "construct": "async always_ff tracking "
                                      "block (immediate asserts "
                                      "there are unsupported)",
                         "alternative": "single-clock always "
                                        "@(posedge clk) block with "
                                        "guarding condition"})
            break
    return hits


def _conjuncts(expr: str | None) -> list[str]:
    if not expr:
        return []
    expr = expr.strip()
    while expr.startswith("(") and _balanced(expr, 0) == len(expr) - 1:
        expr = expr[1:-1].strip()
    parts, depth, cur, i = [], 0, "", 0
    while i < len(expr):
        if expr[i] in "([":
            depth += 1
        elif expr[i] in ")]":
            depth -= 1
        if depth == 0 and expr.startswith("&&", i):
            parts.append(cur.strip())
            cur, i = "", i + 2
            continue
        cur += expr[i]
        i += 1
    if cur.strip():
        parts.append(cur.strip())
    return [" ".join(p.strip("() ").split()) for p in parts]


_EXEMPTION_RE = re.compile(
    r"^(!\s*\(?\s*\w*(?:done|complete|finish)\w*"
    r"|\w*(?:done|complete|finish)\w*\s*(?:===|==)\s*1'b0"
    r"|!\s*\$rose\s*\(\s*\w*(?:done|complete)\w*)", re.I)
_TAUTOLOGY = {"1'b1", "1", "true", "!(1'b0)", "!1'b0"}


def audit_assertion_weakening(
        before_src: str, after_src: str, *,
        failure_class: str | None = None) -> dict[str, Any]:
    """Deterministic weakening audit for checker repair (design 4.3).

    Deleting an assertion, making the consequent constant-true,
    narrowing the antecedent, adding an assume, or escaping into
    an unsupported construct are weakening events and reject the
    repair round. Timing alignment ($past) and completion-cycle
    exemption are the allowed checker fixes; annotating an
    environment property is the allowed env fix."""
    before = {e["id"]: e for e in parse_assertions(before_src)}
    after = {e["id"]: e for e in parse_assertions(after_src)}
    events: list[dict[str, Any]] = []
    allowed: list[dict[str, Any]] = []
    for aid, b in before.items():
        a = after.get(aid)
        if a is None:
            if (failure_class == "formal:env_assumption"
                    and re.search(r"env_property[^\n]*\b"
                                  + re.escape(aid) + r"\b",
                                  after_src)):
                allowed.append({"kind": "env_property_annotated",
                                "assertion_id": aid})
            else:
                events.append({"kind": "assertion_deleted",
                               "assertion_id": aid})
            continue
        if b["status"] == "translated" and a["status"] == "unsupported":
            events.append({"kind": "unsupported_escape",
                           "assertion_id": aid,
                           "reason": a.get("reason")})
            continue
        cons = " ".join((a.get("consequent") or "").split())
        if cons.replace(" ", "") in _TAUTOLOGY:
            events.append({"kind": "consequent_tautology",
                           "assertion_id": aid})
        b_conj = _conjuncts(b.get("antecedent"))
        a_conj = _conjuncts(a.get("antecedent"))
        added = [c for c in a_conj if c not in b_conj]
        removed = [c for c in b_conj if c not in a_conj]
        if added and not removed:
            if all(_EXEMPTION_RE.search(c) for c in added):
                allowed.append({"kind": "completion_exemption",
                                "assertion_id": aid, "added": added})
            else:
                events.append({"kind": "antecedent_narrowed",
                               "assertion_id": aid, "added": added})
        if (b.get("consequent") and a.get("consequent")
                and "$past" in a["consequent"]
                and "$past" not in b["consequent"]):
            allowed.append({"kind": "past_alignment",
                            "assertion_id": aid})
    n_before = len(re.findall(r"\bassume\s*(?:property\s*)?\(",
                              _strip_comments(before_src)))
    n_after = len(re.findall(r"\bassume\s*(?:property\s*)?\(",
                             _strip_comments(after_src)))
    if n_after > n_before:
        events.append({"kind": "new_assume", "assertion_id": None,
                       "before": n_before, "after": n_after})
    return {"rejected": bool(events),
            "weakening_events": events,
            "allowed_changes": allowed,
            "assertions_before": sorted(before),
            "assertions_after": sorted(after)}


def compare_formal_distributions(
        before: Mapping[str, int],
        after: Mapping[str, int]) -> list[dict[str, Any]]:
    """Cross-round guardrails (design 4.3): proven must not drop,
    and a counterexample must not disappear via unsupported."""
    events = []
    if after.get("proven_unbounded", 0) < before.get(
            "proven_unbounded", 0):
        events.append({"kind": "proven_drop",
                       "before": before.get("proven_unbounded", 0),
                       "after": after.get("proven_unbounded", 0)})
    if (after.get("counterexample", 0)
            < before.get("counterexample", 0)
            and after.get("unsupported", 0)
            > before.get("unsupported", 0)):
        events.append({"kind": "counterexample_via_unsupported",
                       "before": dict(before), "after": dict(after)})
    if after.get("unsupported", 0) > before.get("unsupported", 0):
        events.append({"kind": "unsupported_rise",
                       "before": before.get("unsupported", 0),
                       "after": after.get("unsupported", 0)})
    return events


def summarize_counterexample(
        entry: Mapping[str, Any], *, trace_path: str | None,
        dut_inputs: set[str], replay: str | None,
        classification: Mapping[str, Any] | None = None,
        max_chars: int = 1800) -> str:
    """Bounded deterministic trace summary for the evidence package
    (design 3.1): assertion verbatim, violation cycle, key signals
    +-2 cycles, input change points, replay, classification."""
    lines = [f"formal counterexample {entry.get('id')} "
             f"({entry.get('source')})",
             f"assertion: {entry.get('body')}",
             f"replay: {replay}"]
    if classification:
        lines.append(
            f"classification: {classification.get('classification')} "
            f"basis={','.join(classification.get('basis') or [])}")
    steps: list[dict] = []
    if trace_path and Path(trace_path).is_file():
        key = sorted(_idents(entry.get("antecedent"))
                     | _idents(entry.get("consequent")))
        steps = _parse_sby_vcd(trace_path, key + sorted(dut_inputs))
        failed = entry.get("failed_step")
        # sby reports the step after the violating sampled state;
        # archived traces consistently mark failed_step - 1.
        viol = (max(0, int(failed) - 1) if isinstance(failed, int)
                else len(steps) - 1)
        lines.append(f"trace steps: {len(steps)}; "
                     f"violation cycle: {viol}")
        for idx in range(max(0, viol - 2),
                         min(len(steps), viol + 3)):
            row = steps[idx]
            vals = " ".join(f"{k}={row.get(k, '?')}" for k in key
                            if k in row)
            if vals:
                mark = "*" if idx == viol else " "
                lines.append(f" cycle {idx}{mark}: {vals}")
        changes = []
        prev: dict = {}
        for idx, row in enumerate(steps):
            diff = {k: row[k] for k in sorted(dut_inputs)
                    if k in row and prev.get(k) != row[k] and idx}
            if diff:
                changes.append(f"@{idx}:" + ",".join(
                    f"{k}={v}" for k, v in diff.items()))
            prev = row
        if changes:
            lines.append("input changes: " + " ".join(changes[:12]))
    if entry.get("trace_ref"):
        lines.append(f"trace_ref: {entry['trace_ref']}")
    text = "\n".join(lines)
    return text[:max_chars]


# --- toolchain --------------------------------------------------------

def _bin_dir() -> Path | None:
    env = os.environ.get("FORMAL_BIN_DIR")
    if env and (Path(env) / "sby").is_file():
        return Path(env)
    pinned = (Path.home() / "workspace" / "tools" / "oss-cad-suite"
              / "oss-cad-suite" / "bin")
    if (pinned / "sby").is_file():
        return pinned
    found = shutil.which("sby")
    return Path(found).parent if found else None


def _tool_env(bin_dir: Path) -> dict[str, str]:
    return {**os.environ,
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", "")}


def engine_versions(bin_dir: Path) -> dict[str, Any]:
    env = _tool_env(bin_dir)

    def probe(cmd: list[str]) -> str | None:
        try:
            p = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=30, env=env)
            text = (p.stdout + p.stderr).strip().splitlines()
            return text[0].strip() if text else None
        except (OSError, subprocess.TimeoutExpired):
            return None

    return {"sby": probe(["sby", "--version"]),
            "yosys": probe(["yosys", "-V"]),
            "solver": ("bitwuzla " + (probe(["bitwuzla", "--version"])
                                      or "?")),
            "suite_sha256": os.environ.get("FORMAL_SUITE_SHA256"),
            "bin_dir": str(bin_dir)}


def _verilator() -> str | None:
    env = os.environ.get("VERILATOR_BIN")
    if env and Path(env).is_file():
        return env
    found = shutil.which("verilator")
    if found:
        return found
    pinned = Path.home() / "workspace" / "tools" / "eda" / "bin" / "verilator"
    return str(pinned) if pinned.is_file() else None


# --- sby runner --------------------------------------------------------

def _pick_trace(out_dir: Path) -> str | None:
    """Pick the most complete counterexample trace.

    Prove runs two engines; sby stops the loser, whose trace.vcd
    can be truncated mid-write (observed: timestamps with no
    values, replay_mismatch on a real counterexample). Choosing
    by rglob order made replay nondeterministic. Score by
    value-change lines; ties break by path for determinism."""
    best: tuple[int, str] | None = None
    for f in sorted(out_dir.rglob("trace.vcd")):
        try:
            score = sum(1 for line in
                        f.read_text(errors="replace").splitlines()
                        if line[:1] in "01bxzXZ" and not line.startswith("$"))
        except OSError:
            continue
        cand = (score, str(f))
        if best is None or cand[0] > best[0]:
            best = cand
    return best[1] if best else None


def _run_sby(work: Path, key: str, files: list[Path], mode: str,
             depth: int, engines: str, timeout_s: float,
             env: dict) -> dict[str, Any]:
    d = work / "runs" / key
    d.mkdir(parents=True, exist_ok=True)
    script = " ".join(str(f) for f in files)
    (d / "job.sby").write_text(
        f"[options]\nmode {mode}\ndepth {depth}\n[engines]\n{engines}\n"
        f"[script]\nread -formal {script}\nprep -top formal_top\n",
        encoding="utf-8")
    t0 = time.time()
    try:
        p = subprocess.run(["sby", "-f", "-d", str(d / "out"),
                            str(d / "job.sby")],
                           capture_output=True, text=True,
                           timeout=max(timeout_s, 1.0), env=env)
        out = p.stdout + p.stderr
        m = re.search(r"DONE \((\w+)", out)
        status = {"PASS": "pass", "FAIL": "fail",
                  "UNKNOWN": "unknown"}.get(m.group(1), "error") \
            if m else "error"
        failed = re.search(r"failed assertion (\S+) at (\S+) step (\d+)",
                           out)
        trace = _pick_trace(d / "out")
        return {"status": status, "rc": p.returncode,
                "wall_s": round(time.time() - t0, 2),
                "failed_step": int(failed.group(3)) if failed else None,
                "trace": trace, "log_tail": out[-2000:]}
    except subprocess.TimeoutExpired as e:
        tail = ((e.stdout or b"").decode(errors="replace")
                + (e.stderr or b"").decode(errors="replace"))[-2000:]
        return {"status": "timeout",
                "wall_s": round(time.time() - t0, 2), "log_tail": tail}
    except OSError as e:
        return {"status": "error", "wall_s": round(time.time() - t0, 2),
                "log_tail": str(e)}


# --- counterexample replay --------------------------------------------

def _parse_sby_vcd(path: str, input_names: list[str]) -> list[dict]:
    scope: list[str] = []
    ids: dict[str, str] = {}
    steps: dict[int, dict] = {}
    vals: dict[str, str] = {}
    cur_t = None
    for line in Path(path).read_text(errors="replace").splitlines():
        line = line.strip()
        if line.startswith("$scope"):
            scope.append(line.split()[2])
        elif line.startswith("$upscope"):
            scope.pop()
        elif line.startswith("$var"):
            p = line.split()
            if scope == ["formal_top"] and p[4] in input_names:
                ids[p[3]] = p[4]
        elif line.startswith("#"):
            cur_t = int(line[1:])
            if cur_t % 10 == 0:
                steps[cur_t] = dict(vals)
        elif line and cur_t is not None:
            m = re.match(r"b([01xzXZ]+)\s+(\S+)", line)
            if m and m.group(2) in ids:
                vals[ids[m.group(2)]] = m.group(1)
            else:
                m = re.match(r"([01xzXZ])(\S+)", line)
                if m and m.group(2) in ids:
                    vals[ids[m.group(2)]] = m.group(1)
            if cur_t % 10 == 0 and cur_t in steps:
                steps[cur_t] = dict(vals)
    return [steps[t] for t in sorted(steps)]


def _width_of(w: str) -> int:
    m = re.match(r"\[(\d+):(\d+)\]", w or "")
    return abs(int(m.group(1)) - int(m.group(2))) + 1 if m else 1


def replay_counterexample(work: Path, label: str, trace: str,
                          rtl_path: Path, trans: dict, *,
                          clk: str = "clk", reset: str = "rst_n",
                          timeout_s: float = 300.0) -> dict[str, Any]:
    """Replay one counterexample trace in Verilator --assert with the
    original concurrent SVA (only the target assertion kept, so an
    unrelated $stop cannot mask it). Reproduced only when the same
    named assertion fires (design invariant 5)."""
    verilator = _verilator()
    if not verilator:
        return {"replay": "not_run", "reason": "verilator not found"}
    chk_w = {n: w for _, w, n in trans["checker_ports"]}
    inputs = [(chk_w.get(n, w), n) for d, w, n in trans["dut_ports"]
              if d == "input"]
    input_names = [n for _, n in inputs]
    steps = _parse_sby_vcd(trace, input_names)
    d = work / "replay" / label
    d.mkdir(parents=True, exist_ok=True)
    chk_nc = _strip_comments(trans["checker_orig_src"])
    out, i = "", 0
    pat = re.compile(r"(\w+)\s*:\s*assert\s+property\s*\(")
    while True:
        m = pat.search(chk_nc, i)
        if not m:
            out += chk_nc[i:]
            break
        j = _balanced(chk_nc, m.end() - 1)
        k = j + 1
        em = re.match(r"\s*else\s*\$error\s*\(", chk_nc[k:])
        if em:
            k = _balanced(chk_nc, k + em.end() - 1) + 1
        sm = re.match(r"\s*;", chk_nc[k:])
        if sm:
            k += sm.end()
        if m.group(1) == label:
            out += chk_nc[i:k]
        else:
            out += chk_nc[i:m.start()]
        i = k
    out, _ = _remove_immediate_asserts(out)
    (d / "checker_replay.sv").write_text(out, encoding="utf-8")
    wrap = trans["wrapper_src"].replace(
        f"  initial assume(!{reset});\n", "")
    (d / "wrapper_replay.sv").write_text(wrap, encoding="utf-8")
    decls = [f"  logic {w} {n};".replace("logic  ", "logic ")
             for w, n in inputs]
    conns = ", ".join(f".{n}({n})" for _, n in inputs)
    body = []
    for row in steps:
        for w, n in inputs:
            if n == clk:
                continue
            v = str(row.get(n, "0")).replace("x", "0").replace("z", "0")
            v = v.replace("X", "0").replace("Z", "0")
            body.append(f"    {n} = {_width_of(w)}'b"
                        f"{v.zfill(_width_of(w))};")
        body.append(f"    #4 {clk} = 1; #5 {clk} = 0; #1;")
    tb = (f"`timescale 1ns/1ps\nmodule tb_replay;\n"
          f"{chr(10).join(decls)}\n"
          f"  formal_top dut({conns});\n"
          f"  initial begin\n    {clk} = 0;\n    {reset} = 1;\n    #1;\n"
          f"{chr(10).join(body)}\n"
          f"    #10 $display(\"REPLAY_DONE\");\n    $finish;\n"
          f"  end\nendmodule\n")
    (d / "tb_replay.sv").write_text(tb, encoding="utf-8")
    t0 = time.time()
    try:
        build = subprocess.run(
            [verilator, "--binary", "--timing", "--assert",
             "--top-module", "tb_replay", "-j", "4",
             "--Mdir", str(d / "obj"), "-Wno-fatal",
             str(rtl_path), str(d / "checker_replay.sv"),
             str(d / "wrapper_replay.sv"), str(d / "tb_replay.sv")],
            capture_output=True, text=True, timeout=timeout_s)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"replay": "build_error", "steps": len(steps),
                "wall_s": round(time.time() - t0, 2), "reason": str(e)}
    if build.returncode != 0:
        return {"replay": "build_error", "steps": len(steps),
                "wall_s": round(time.time() - t0, 2),
                "log_tail": (build.stdout + build.stderr)[-2000:]}
    run = subprocess.run([str(d / "obj" / "Vtb_replay")],
                         capture_output=True, text=True, timeout=60)
    out_text = run.stdout + run.stderr
    fired = bool(re.search(r"Assertion failed in \S*\."
                           + re.escape(label) + r"\b", out_text))
    return {"replay": "reproduced" if fired else "replay_mismatch",
            "steps": len(steps),
            "wall_s": round(time.time() - t0, 2),
            "output_tail": out_text[-2000:]}


# --- F2: assumption audit, spec mapping, immediate assertions -----
#
# Design section 5 / 7 F2 row. Three deliverables, all deterministic:
# (1) assumption audit -- declared assumptions only, forbidden shapes
#     rejected, satisfiability cover required before any proven grade
#     stands; (2) spec -> assertion mapping table with deterministic
#     coverage (annotations in checker source, never model-claimed);
# (3) immediate assertions in the tracking model extracted to a
#     single-clock form and graded as their own distribution
#     (design R5: async always_ff sensitivity is rewritten to
#     @(posedge clk), reset branch becomes synchronous -- a declared
#     semantics delta, so immediate grades are evidence only and are
#     never merged into the concurrent distribution or routed).

ASSUMPTION_SOURCES = ("harness", "spec", "human")


def parse_checker_annotations(sva_src: str) -> dict[str, dict[str, Any]]:
    """Per-assertion annotations from checker comments.

    `// env_property` and `// spec_ref: semantics.reset` on the
    assertion line or within the 3 lines above it. Deterministic:
    the mapping table is built from what the checker declares, and
    coverage is checked against the spec clause list -- an
    unannotated assertion maps to nothing, it is not guessed."""
    lines = sva_src.splitlines()
    out: dict[str, dict[str, Any]] = {}
    for i, line in enumerate(lines):
        m = re.search(r"\b(\w+)\s*:\s*assert\s+property\b", line)
        if not m:
            continue
        # contiguous comment lines immediately above + own line;
        # a fixed window would leak the previous assertion's
        # annotations into this one
        j = i - 1
        above = []
        while j >= 0 and lines[j].strip().startswith("//"):
            above.append(lines[j])
            j -= 1
        window = "\n".join(above + [line])
        out[m.group(1)] = {
            "env_property": bool(re.search(r"env_property", window)),
            "spec_refs": re.findall(r"spec_ref:\s*([\w.\-]+)", window),
        }
    return out


def spec_clauses(spec_text: str | None) -> list[dict[str, Any]]:
    """Deterministic clause list from a spec machine head + body.

    Clauses: semantics.<key> (the H7 checklist), constraint.<n>,
    behavior.p<n> (blank-line paragraphs of the behavior text).
    These are the units the mapping table must cover; free-text
    behavior paragraphs are coarse units by design -- coverage of a
    paragraph means at least one assertion claims it, completeness
    of the claim is the independent review in design 5.3."""
    if not spec_text:
        return []
    lines = spec_text.splitlines()
    clauses: list[dict[str, Any]] = []
    in_semantics = False
    behavior_lines: list[str] = []
    in_behavior = False
    n_constraint = 0
    for line in lines:
        if re.match(r"semantics:\s*$", line):
            in_semantics, in_behavior = True, False
            continue
        if re.match(r"behavior:\s*\|?\s*$", line):
            in_behavior, in_semantics = True, False
            continue
        if re.match(r"\w[\w]*:", line) and not line.startswith(" "):
            in_semantics = in_behavior = False
        if in_semantics:
            m = re.match(r"\s+(\w+):\s*(.*)", line)
            if m:
                clauses.append({"id": f"semantics.{m.group(1)}",
                                "kind": "semantics",
                                "text": m.group(2)[:160]})
        elif in_behavior and line.startswith("  "):
            behavior_lines.append(line[2:])
        elif re.match(r"\s+-\s+\S", line) and n_constraint >= 0:
            # constraint list items only count under constraints:
            pass
    # constraints: list items between 'constraints:' and next key
    in_constraints = False
    for line in lines:
        if re.match(r"constraints:\s*$", line):
            in_constraints = True
            continue
        if in_constraints:
            m = re.match(r"\s+-\s+(.*)", line)
            if m:
                n_constraint += 1
                clauses.append({"id": f"constraint.{n_constraint}",
                                "kind": "constraint",
                                "text": m.group(1).strip()[:160]})
            elif re.match(r"\w[\w]*:", line):
                in_constraints = False
    paras = [p.strip() for p in
             re.split(r"\n\s*\n", "\n".join(behavior_lines)) if p.strip()]
    for i, p in enumerate(paras, 1):
        clauses.append({"id": f"behavior.p{i}", "kind": "behavior",
                        "text": " ".join(p.split())[:160]})
    return clauses


def build_spec_mapping(spec_text: str | None, sva_src: str,
                       assertion_ids: list[str]) -> dict[str, Any]:
    """spec clause -> assertion ids, from checker annotations only.

    Unknown spec_ref targets are violations (a claim pointing at a
    clause that does not exist is not coverage). Unmapped clauses
    are listed as coverage gaps; coverage is a ratio over clauses,
    never merged into any pass verdict."""
    clauses = spec_clauses(spec_text)
    clause_ids = {c["id"] for c in clauses}
    ann = parse_checker_annotations(sva_src)
    mapping: dict[str, list[str]] = {c["id"]: [] for c in clauses}
    violations: list[dict[str, Any]] = []
    unannotated: list[str] = []
    for aid in assertion_ids:
        refs = ann.get(aid, {}).get("spec_refs", [])
        if not refs:
            unannotated.append(aid)
        for ref in refs:
            if ref not in clause_ids:
                violations.append({"assertion": aid, "spec_ref": ref,
                                   "kind": "unknown_spec_ref"})
            elif aid not in mapping[ref]:
                mapping[ref].append(aid)
    covered = [cid for cid, aids in mapping.items() if aids]
    return {
        "clauses": clauses,
        "mapping": mapping,
        "covered_clauses": covered,
        "unmapped_clauses": [c["id"] for c in clauses
                             if not mapping[c["id"]]],
        "unannotated_assertions": unannotated,
        "violations": violations,
        "coverage": (round(len(covered) / len(clauses), 4)
                     if clauses else None),
        "note": "annotation-based; unannotated assertions map to "
                "nothing and are not guessed",
    }


def _assumption_expr(a: Mapping[str, Any]) -> str:
    if a.get("expr"):
        return str(a["expr"])
    m = re.search(r"assume\s*\((.*)\)\s*;?\s*$",
                  str(a.get("statement", "")))
    return m.group(1) if m else ""


def audit_assumptions(
        assumptions: list[Mapping[str, Any]], *,
        dut_inputs: set[str], dut_outputs: set[str],
        internal_signals: set[str] | None = None,
        assertion_consequents: list[str] | None = None,
        checker_src: str | None = None) -> dict[str, Any]:
    """Static assumption audit (design 5.1). Deterministic rejects:

    - source outside harness/spec/human; spec-derived without a
      spec_ref back to a clause; human without a waiver approver;
    - assumption constraining a DUT output or checker-internal
      signal (assuming the conclusion);
    - assumption expression identical in shape to an assertion
      consequent;
    - undeclared assume in checker source (scan also hard-blocks).
    Satisfiability (cover) is checked in run_formal, not here."""
    internal = internal_signals or set()
    cons_norm = {" ".join((c or "").split())
                 for c in assertion_consequents or []}
    violations: list[dict[str, Any]] = []
    for a in assumptions:
        aid = str(a.get("id", "<unnamed>"))
        source = a.get("source")
        if source not in ASSUMPTION_SOURCES:
            violations.append({"assumption": aid,
                               "kind": "undeclared_source",
                               "detail": f"source={source!r}"})
        if source == "spec" and not a.get("spec_ref"):
            violations.append({"assumption": aid,
                               "kind": "spec_assumption_without_ref"})
        if source == "human" and not a.get("approver"):
            violations.append({"assumption": aid,
                               "kind": "human_assumption_without_waiver"})
        expr = _assumption_expr(a)
        if not expr:
            violations.append({"assumption": aid,
                               "kind": "empty_assumption_expr"})
            continue
        ids = _idents(expr)
        bad_out = sorted(ids & dut_outputs)
        if bad_out:
            violations.append({"assumption": aid,
                               "kind": "assumes_dut_output",
                               "detail": ",".join(bad_out)})
        bad_int = sorted(ids & internal)
        if bad_int:
            violations.append({"assumption": aid,
                               "kind": "assumes_internal_signal",
                               "detail": ",".join(bad_int)})
        if " ".join(expr.split()) in cons_norm:
            violations.append({"assumption": aid,
                               "kind": "assumption_matches_consequent"})
    if checker_src is not None:
        code = _strip_comments(checker_src)
        if re.search(r"\bassume\s*(?:property\s*)?\(", code):
            violations.append({"assumption": "<checker_source>",
                               "kind": "undeclared_assume_in_checker"})
    return {"ok": not violations, "violations": violations,
            "checked": len(assumptions),
            "satisfiability": "not_checked"}


def _checker_internal_signals(sva_src: str,
                              dut_ports: list[tuple]) -> set[str]:
    """Checker-declared signals that are not DUT ports."""
    port_names = {n for _, _, n in dut_ports}
    src = _strip_comments(sva_src)
    names: set[str] = set()
    for m in re.finditer(
            r"\b(?:logic|reg|wire|bit|int|integer|genvar)\b"
            r"(?:\s*\[[^\]]*\])?\s+([\w,\s]+?);", src):
        for part in m.group(1).split(","):
            name = part.strip().split("=")[0].strip()
            name = re.sub(r"\[.*\]$", "", name).strip()
            if re.fullmatch(r"\w+", name):
                names.add(name)
    return names - port_names


def extract_immediate_assertions(
        sva_src: str, *, clk: str = "clk") -> list[dict[str, Any]]:
    """Immediate assertions in the tracking model, with enclosing
    block classification. Runnable only when enclosed in a clocked
    block (@(posedge clk), async reset allowed -- rewritten to
    single-clock at extraction); combinational / non-clocked
    enclosures are unsupported with the reason named, never
    silently dropped."""
    src = re.sub(r"`timescale[^\n]*", "", _strip_comments(sva_src))
    lines = sva_src.splitlines()
    blocks: list[tuple[int, str]] = []
    for m in re.finditer(
            r"\balways(?:_ff|_comb|_latch)?\b\s*(@\s*\([^)]*\)|@\s*\*)?",
            src):
        blocks.append((m.start(), m.group(0)))
    out: list[dict[str, Any]] = []
    pat = re.compile(r"(?:(\w+)\s*:\s*)?assert\s*\(")
    for idx, m in enumerate(pat.finditer(src)):
        if "property" in src[m.start():m.end() + 10]:
            continue
        try:
            j = _balanced(src, m.end() - 1)
        except ValueError:
            continue
        expr = " ".join(src[m.end():j].split())
        enclosing = ""
        for pos, text in blocks:
            if pos < m.start():
                enclosing = text
            else:
                break
        label = m.group(1) or f"imm_{len(out) + 1}"
        line_no = src[:m.start()].count("\n") + 1
        clocked = bool(re.search(
            r"@\s*\(\s*posedge\s+" + re.escape(clk) + r"\b", enclosing))
        entry: dict[str, Any] = {
            "id": label, "index": len(out), "expr": expr,
            "source_line": line_no, "enclosing": " ".join(enclosing.split()),
        }
        if clocked:
            entry["status"] = "runnable"
        else:
            entry["status"] = "unsupported"
            entry["reason"] = ("unsupported_construct: immediate "
                               "assertion outside a clocked block "
                               f"({entry['enclosing'] or 'no always'})")
        out.append(entry)
    return out


def single_clock_checker_src(sva_src: str, keep_index: int, *,
                             clk: str = "clk",
                             reset: str = "rst_n") -> str:
    """Checker source for one immediate assertion: concurrent
    assertions and properties removed, other immediate assertions
    stripped, async sensitivity rewritten to @(posedge clk)
    (reset branch becomes synchronous -- declared delta), header
    direction-fixed like translate_checker."""
    src = re.sub(r"`timescale[^\n]*", "", _strip_comments(sva_src))
    _, _, hdr_end = _parse_module(src)
    src = re.sub(r"\boutput\b", "input", src[:hdr_end]) + src[hdr_end:]
    src = re.sub(r"property\s+\w+\s*;.*?endproperty",
                 "/*property-removed*/", src, flags=re.S)
    # remove concurrent assertions
    out, i = "", 0
    pat = re.compile(r"\w+\s*:\s*assert\s+property\s*\(")
    while True:
        m = pat.search(src, i)
        if not m:
            out += src[i:]
            break
        j = _balanced(src, m.end() - 1)
        k = j + 1
        em = re.match(r"\s*else\s*\$error\s*\(", src[k:])
        if em:
            k = _balanced(src, k + em.end() - 1) + 1
        sm = re.match(r"\s*;", src[k:])
        if sm:
            k += sm.end()
        out += src[i:m.start()] + "/*concurrent-assert-removed*/"
        i = k
    src = out
    # keep only the keep_index-th immediate assertion
    out, i, n = "", 0, -1
    pat = re.compile(r"(?:\w+\s*:\s*)?assert\s*\(")
    while True:
        m = pat.search(src, i)
        if not m:
            out += src[i:]
            break
        if "property" in src[m.start():m.end() + 10]:
            out += src[i:m.end()]
            i = m.end()
            continue
        n += 1
        j = _balanced(src, m.end() - 1)
        k = j + 1
        em = re.match(r"\s*else\s*\$error\s*\(", src[k:])
        if em:
            k = _balanced(src, k + em.end() - 1) + 1
        sm = re.match(r"\s*;", src[k:])
        if sm:
            k += sm.end()
        if n == keep_index:
            # Yosys formal frontend rejects assert-else-$error;
            # the else clause is simulation reporting only
            out += src[i:m.start()] + src[m.start():j + 1] + ";"
        else:
            out += src[i:m.start()] + "/*immediate-assert-stripped*/"
        i = k
    src = out
    # single-clock rewrite: drop async reset from sensitivity
    src = re.sub(r"@\s*\(\s*posedge\s+" + re.escape(clk) +
                 r"\s+or\s+negedge\s+\w+\s*\)",
                 f"@(posedge {clk})", src)
    src, _ = _replace_isunknown(src)
    return src.replace("===", "==").replace("!==", "!=")


# --- top level ----------------------------------------------------------

def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_formal(*, spec_id: str, rtl_path: Path, sva_path: Path,
               spec_path: Path | None, work_dir: Path,
               mode: str = "observe", clk: str = "clk",
               reset: str = "rst_n",
               per_assertion_timeout_s: float =
               DEFAULT_PER_ASSERTION_TIMEOUT_S,
               budget_s: float = DEFAULT_BUDGET_S,
               workers: int = 4, replay: bool = True,
               trace_ref_base: Path | None = None,
               gold_rtl_path: Path | None = None,
               declared_assumptions: list[Mapping[str, Any]]
               | None = None) -> dict[str, Any]:
    """Formal run for one spec. Returns the formal block (design
    section 2 schema). observe (F0) records the graded distribution
    only; evidence (F1) additionally classifies reproduced
    counterexamples deterministically and attaches a bounded trace
    summary for repair routing. Neither mode feeds
    quality_gate_met / counts_as_pass. gold_rtl_path is eval-only:
    a reproduced counterexample that also triggers on gold RTL is
    checker_suspect (design 4.1); it is never exposed via MCP.
    Never raises for tool faults; only bad mode raises FormalError."""
    if mode not in FORMAL_MODES or mode == "off":
        raise FormalError(f"run_formal mode must be 'observe' or "
                          f"'evidence', got {mode!r}")
    t_start = time.time()
    deadline = t_start + budget_s
    block: dict[str, Any] = {
        "schema_version": FORMAL_SCHEMA_VERSION, "mode": mode,
        "status": "completed", "engine": None,
        "artifact_hashes": {}, "assumptions": [],
        "translation": {"total": 0, "translated": 0,
                        "unsupported": [], "vacuous_rewrites": 0,
                        "immediate_asserts_stripped": 0},
        "assertions": [], "distribution": distribution_of([]),
        "wall_s": 0.0,
    }
    if not sva_path.is_file():
        block.update(status="skipped",
                     reason=f"missing SVA artifact {sva_path.name}")
        return block
    if not rtl_path.is_file():
        block.update(status="skipped",
                     reason=f"missing RTL artifact {rtl_path.name}")
        return block
    block["artifact_hashes"] = {
        "rtl": _sha256(rtl_path), "sva": _sha256(sva_path),
        "spec": _sha256(spec_path) if spec_path
        and spec_path.is_file() else None}
    try:
        rtl_src = rtl_path.read_text(encoding="utf-8",
                                     errors="replace")
        sva_src = sva_path.read_text(encoding="utf-8",
                                     errors="replace")
        trans = translate_checker(
            rtl_src, sva_src, clk=clk, reset=reset,
            sva_name=sva_path.name,
            extra_assumptions=declared_assumptions)
    except (FormalError, ValueError) as e:
        block.update(status="skipped",
                     reason=f"translation failed: {e}")
        return block
    block["assumptions"] = trans["assumptions"]
    ledger = trans["ledger"]
    # F2: static assumption audit + spec mapping. A failed audit
    # means no proven grade may stand (design 5.1): runnable
    # assertions are graded vacuous with the reason named, sby is
    # not run under rejected assumptions.
    dut_inputs_all = {n for d, _, n in trans["dut_ports"]
                      if d == "input"}
    dut_outputs_all = {n for d, _, n in trans["dut_ports"]
                       if d == "output"}
    audit = audit_assumptions(
        trans["assumptions"], dut_inputs=dut_inputs_all,
        dut_outputs=dut_outputs_all,
        internal_signals=_checker_internal_signals(
            sva_src, trans["dut_ports"]),
        assertion_consequents=[e.get("consequent") for e in ledger],
        checker_src=sva_src)
    block["assumption_audit"] = audit
    spec_text = (spec_path.read_text(encoding="utf-8",
                                     errors="replace")
                 if spec_path and spec_path.is_file() else None)
    block["spec_mapping"] = build_spec_mapping(
        spec_text, sva_src, [e["id"] for e in ledger])
    block["env_properties"] = [
        {"id": e["id"], "source": e["source"],
         "note": "environment property, excluded from DUT "
                 "distribution (design 5.2)"}
        for e in ledger if e["status"] == "env_property"]
    block["translation"] = {
        "total": len(ledger),
        "translated": sum(1 for e in ledger
                          if e["status"] in ("translated",
                                             "vacuous_2state")),
        "env_properties": sum(1 for e in ledger
                              if e["status"] == "env_property"),
        "unsupported": [{"id": e["id"], "reason": e["reason"]}
                        for e in ledger if e["status"] == "unsupported"],
        "vacuous_rewrites": sum(1 for e in ledger
                                if e["status"] == "vacuous_2state"),
        "immediate_asserts_stripped":
            trans["immediate_asserts_stripped"],
        "direction_fixes": trans["direction_fixes"],
    }

    bin_dir = _bin_dir()
    results: dict[str, dict[str, Any]] = {}
    runnable = [e for e in ledger if e["status"] == "translated"]
    if not audit["ok"]:
        for e in runnable:
            results[e["id"]] = {
                "grade": "vacuous",
                "reason": "assumption_audit_rejected",
                "wall_s": 0.0}
    elif bin_dir is None:
        block.update(status="skipped",
                     reason="sby not found (FORMAL_BIN_DIR / pinned "
                            "OSS CAD Suite / PATH)")
        for e in runnable:
            results[e["id"]] = {"grade": "inconclusive",
                                "reason": "tool_missing", "wall_s": 0.0}
    else:
        block["engine"] = engine_versions(bin_dir)
        env = _tool_env(bin_dir)
        work_dir.mkdir(parents=True, exist_ok=True)
        rtl_copy = work_dir / "rtl.sv"
        shutil.copyfile(rtl_path, rtl_copy)
        wrapper = work_dir / "wrapper.sv"
        wrapper.write_text(trans["wrapper_src"], encoding="utf-8")
        checker_files = {}
        for e in runnable:
            f = work_dir / f"checker_{e['id']}.sv"
            f.write_text(trans["checkers"][e["id"]], encoding="utf-8")
            checker_files[e["id"]] = f
            if e.get("cover_code"):
                cf = work_dir / f"checker_cover_{e['id']}.sv"
                cf.write_text(trans["checkers"][f"cover:{e['id']}"],
                              encoding="utf-8")
                checker_files[f"cover:{e['id']}"] = cf

        def remaining() -> float:
            return deadline - time.time()

        def job(e: dict) -> tuple[str, dict]:
            label = e["id"]
            if remaining() <= 0:
                return label, {"grade": "inconclusive",
                               "reason": "budget_exhausted",
                               "wall_s": 0.0}
            t0 = time.time()
            files = [rtl_copy, checker_files[label], wrapper]
            prove = _run_sby(work_dir, f"{label}__prove", files,
                             "prove", PROVE_DEPTH,
                             "smtbmc bitwuzla\nabc pdr",
                             min(per_assertion_timeout_s, remaining()),
                             env)
            rec: dict[str, Any] = {"prove_status": prove["status"]}
            if prove["status"] == "pass":
                rec["grade"] = "proven_unbounded"
                if e.get("cover_code") and remaining() > 0:
                    cover = _run_sby(
                        work_dir, f"{label}__cover",
                        [rtl_copy, checker_files[f"cover:{label}"],
                         wrapper],
                        "cover", COVER_DEPTH, "smtbmc bitwuzla",
                        min(per_assertion_timeout_s, remaining()), env)
                    rec["cover"] = {
                        "antecedent_reachable":
                            True if cover["status"] == "pass" else
                            False if cover["status"] == "fail" else None,
                        "depth": COVER_DEPTH,
                        "status": cover["status"]}
            elif prove["status"] == "fail":
                rec.update(grade="counterexample",
                           failed_step=prove.get("failed_step"),
                           _trace=prove.get("trace"))
            else:
                if remaining() <= 0:
                    rec.update(grade="inconclusive",
                               reason="budget_exhausted")
                else:
                    bmc = _run_sby(work_dir, f"{label}__bmc", files,
                                   "bmc", BMC_DEPTH, "smtbmc bitwuzla",
                                   min(per_assertion_timeout_s,
                                       remaining()), env)
                    rec["bmc_status"] = bmc["status"]
                    if bmc["status"] == "pass":
                        rec.update(grade="bounded_pass",
                                   depth=BMC_DEPTH)
                    elif bmc["status"] == "fail":
                        rec.update(grade="counterexample",
                                   failed_step=bmc.get("failed_step"),
                                   _trace=bmc.get("trace"))
                    elif bmc["status"] == "error":
                        rec.update(grade="inconclusive",
                                   reason="tool_error",
                                   log_tail=bmc.get("log_tail"))
                    else:
                        rec.update(grade="inconclusive",
                                   reason=bmc["status"])
            rec["wall_s"] = round(time.time() - t0, 2)
            return label, rec

        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            futs = [ex.submit(job, e) for e in runnable]
            for f in as_completed(futs):
                label, rec = f.result()
                results[label] = rec

        # Replay counterexamples sequentially (Verilator builds).
        for e in runnable:
            rec = results[e["id"]]
            if rec["grade"] != "counterexample":
                continue
            trace = rec.pop("_trace", None)
            if trace and Path(trace).is_file():
                trace_dir = work_dir / "traces"
                trace_dir.mkdir(parents=True, exist_ok=True)
                dst = trace_dir / f"{e['id']}.vcd"
                shutil.copyfile(trace, dst)
                rec["trace_ref"] = (
                    str(dst.relative_to(trace_ref_base))
                    if trace_ref_base
                    and dst.is_relative_to(trace_ref_base)
                    else str(dst))
                if replay:
                    rep = replay_counterexample(
                        work_dir, e["id"], str(dst), rtl_copy, trans,
                        clk=clk, reset=reset)
                    rec["replay"] = rep["replay"]
                    rec["replay_steps"] = rep.get("steps")
                    rec["replay_wall_s"] = rep.get("wall_s")
                    if rep["replay"] != "reproduced":
                        rec["replay_detail"] = (
                            rep.get("reason")
                            or rep.get("log_tail")
                            or rep.get("output_tail"))
                else:
                    rec["replay"] = "not_run"
            else:
                rec["replay"] = "not_run"
                rec["replay_detail"] = "no trace produced"

    # F2: assumption satisfiability cover + cover-mandatory
    # downgrade + immediate-assertion distribution. All before
    # evidence classification so downgraded grades never route.
    if audit["ok"] and bin_dir is not None and work_dir.is_dir():
        env_chk = work_dir / "checker_envcover.sv"
        ports_decl = ", ".join(
            f"input {w} {n}".replace("  ", " ")
            for _, w, n in trans["checker_ports"])
        env_chk.write_text(
            f"module {trans['checker']}({ports_decl});\n"
            f"  always @(posedge {clk}) cover (1'b1);\n"
            f"endmodule\n", encoding="utf-8")
        sat = _run_sby(work_dir, "assumption_satisfiability",
                       [rtl_copy, env_chk, wrapper], "cover",
                       COVER_DEPTH, "smtbmc bitwuzla",
                       min(per_assertion_timeout_s,
                           max(deadline - time.time(), 1.0)),
                       _tool_env(bin_dir))
        if sat["status"] == "pass":
            audit["satisfiability"] = "cover_reachable"
        elif sat["status"] == "fail":
            audit["satisfiability"] = "contradictory_assumptions"
            audit["ok"] = False
            audit["violations"].append({
                "assumption": "<set>",
                "kind": "contradictory_assumptions",
                "detail": "no trace satisfies all assumptions "
                          f"within cover depth {COVER_DEPTH}"})
            for e in runnable:
                rec = results[e["id"]]
                if rec["grade"] == "proven_unbounded":
                    rec["grade"] = "vacuous"
                    rec["reason"] = "contradictory_assumptions"
        else:
            audit["satisfiability"] = f"unknown_{sat['status']}"
        # Cover mandatory (design 5.3): proven implication whose
        # antecedent is unreachable is vacuous, not proven.
        for e in runnable:
            rec = results[e["id"]]
            if rec["grade"] != "proven_unbounded":
                continue
            cover = rec.get("cover")
            if cover is not None and \
                    cover.get("antecedent_reachable") is False:
                rec["grade"] = "vacuous"
                rec["reason"] = "antecedent_unreachable"
            elif e.get("cover_code") and cover is None:
                rec["cover_missing"] = True
    elif audit["ok"]:
        audit["satisfiability"] = "not_checked_tool_missing"

    # F2: immediate assertions, own distribution, never merged
    # into the concurrent distribution and never routed (single-
    # clock extraction semantics delta declared in the block).
    imm_entries = extract_immediate_assertions(sva_src, clk=clk)
    imm_results: dict[int, dict[str, Any]] = {}
    imm_runnable = [e for e in imm_entries
                    if e["status"] == "runnable"]
    if not audit["ok"] and audit["satisfiability"] != \
            "contradictory_assumptions":
        for e in imm_runnable:
            imm_results[e["index"]] = {
                "grade": "vacuous",
                "reason": "assumption_audit_rejected", "wall_s": 0.0}
    elif bin_dir is None:
        for e in imm_runnable:
            imm_results[e["index"]] = {
                "grade": "inconclusive", "reason": "tool_missing",
                "wall_s": 0.0}
    elif imm_runnable:
        work_dir.mkdir(parents=True, exist_ok=True)
        if not (work_dir / "rtl.sv").is_file():
            shutil.copyfile(rtl_path, work_dir / "rtl.sv")
            (work_dir / "wrapper.sv").write_text(
                trans["wrapper_src"], encoding="utf-8")
        imm_env = _tool_env(bin_dir)

        def imm_job(e: dict) -> tuple[int, dict]:
            label = f"imm_{e['index']}_{e['id']}"
            if deadline - time.time() <= 0:
                return e["index"], {"grade": "inconclusive",
                                    "reason": "budget_exhausted",
                                    "wall_s": 0.0}
            cf = work_dir / f"checker_{label}.sv"
            cf.write_text(single_clock_checker_src(
                sva_src, e["index"], clk=clk, reset=reset),
                encoding="utf-8")
            files = [work_dir / "rtl.sv", cf, work_dir / "wrapper.sv"]
            t0 = time.time()
            prove = _run_sby(
                work_dir, f"{label}__prove", files, "prove",
                PROVE_DEPTH, "smtbmc bitwuzla\nabc pdr",
                min(per_assertion_timeout_s,
                    max(deadline - time.time(), 1.0)), imm_env)
            rec: dict[str, Any] = {"prove_status": prove["status"]}
            if prove["status"] == "pass":
                rec["grade"] = "proven_unbounded"
            elif prove["status"] == "fail":
                rec.update(grade="counterexample",
                           failed_step=prove.get("failed_step"),
                           replay="not_run",
                           replay_detail="immediate counterexamples "
                                         "are evidence-only in F2, "
                                         "not routed")
            elif deadline - time.time() <= 0:
                rec.update(grade="inconclusive",
                           reason="budget_exhausted")
            else:
                bmc = _run_sby(
                    work_dir, f"{label}__bmc", files, "bmc",
                    BMC_DEPTH, "smtbmc bitwuzla",
                    min(per_assertion_timeout_s,
                        max(deadline - time.time(), 1.0)), imm_env)
                rec["bmc_status"] = bmc["status"]
                if bmc["status"] == "pass":
                    rec.update(grade="bounded_pass", depth=BMC_DEPTH)
                elif bmc["status"] == "fail":
                    rec.update(grade="counterexample",
                               failed_step=bmc.get("failed_step"),
                               replay="not_run")
                else:
                    rec.update(grade="inconclusive",
                               reason=bmc["status"])
            if audit["satisfiability"] == \
                    "contradictory_assumptions" and \
                    rec["grade"] == "proven_unbounded":
                rec["grade"] = "vacuous"
                rec["reason"] = "contradictory_assumptions"
            rec["wall_s"] = round(time.time() - t0, 2)
            return e["index"], rec

        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            futs = [ex.submit(imm_job, e) for e in imm_runnable]
            for f in as_completed(futs):
                idx, rec = f.result()
                imm_results[idx] = rec
    imm_assertions = []
    for e in imm_entries:
        if e["status"] == "unsupported":
            imm_assertions.append({
                "id": e["id"], "source_line": e["source_line"],
                "expr": e["expr"], "grade": "unsupported",
                "reason": e["reason"], "wall_s": 0.0})
        else:
            imm_assertions.append({
                "id": e["id"], "source_line": e["source_line"],
                "expr": e["expr"], "enclosing": e["enclosing"],
                **imm_results[e["index"]]})
    block["immediate_assertions"] = {
        "total": len(imm_entries),
        "distribution": distribution_of(imm_assertions),
        "assertions": imm_assertions,
        "semantics_delta": "async sensitivity rewritten to "
                           f"@(posedge {clk}); reset branch "
                           "synchronous; evidence only, not "
                           "merged into concurrent distribution, "
                           "not routed",
    }

    if mode == "evidence":
        dut_inputs = {n for d, _, n in trans["dut_ports"]
                      if d == "input"}
        dut_outputs = {n for d, _, n in trans["dut_ports"]
                       if d == "output"}
        proven_entries = [e for e in runnable
                          if results[e["id"]]["grade"]
                          == "proven_unbounded"]
        for e in runnable:
            rec = results[e["id"]]
            if rec["grade"] != "counterexample":
                continue
            gold_same = False
            if (gold_rtl_path is not None
                    and Path(gold_rtl_path).is_file()
                    and rec.get("replay") == "reproduced"
                    and bin_dir is not None):
                gold_dir = work_dir / "gold"
                gold_dir.mkdir(parents=True, exist_ok=True)
                gold_copy = gold_dir / "gold_rtl.sv"
                shutil.copyfile(gold_rtl_path, gold_copy)
                gold_run = _run_sby(
                    work_dir, f"{e['id']}__gold",
                    [gold_copy, checker_files[e["id"]], wrapper],
                    "bmc", BMC_DEPTH, "smtbmc bitwuzla",
                    per_assertion_timeout_s, _tool_env(bin_dir))
                gold_same = gold_run["status"] == "fail"
                rec["gold_check"] = gold_run["status"]
            cls = classify_counterexample(
                e, dut_inputs=dut_inputs, dut_outputs=dut_outputs,
                replay=rec.get("replay"),
                proven_entries=proven_entries,
                gold_same_trigger=gold_same)
            rec["classification"] = cls["classification"]
            rec["classification_basis"] = cls["basis"]
            trace_abs = None
            if rec.get("trace_ref"):
                cand = Path(rec["trace_ref"])
                trace_abs = str(cand if cand.is_absolute()
                                else (trace_ref_base / cand
                                      if trace_ref_base else cand))
            rec["evidence_summary"] = summarize_counterexample(
                {**e, **rec}, trace_path=trace_abs,
                dut_inputs=dut_inputs, replay=rec.get("replay"),
                classification=cls)
        block["checker_rule_hits"] = checker_rule_hits(
            sva_path.read_text(encoding="utf-8", errors="replace"),
            rtl_path.read_text(encoding="utf-8", errors="replace"),
            clk=clk)

    assertions = []
    for e in ledger:
        if e["status"] == "env_property":
            continue
        if e["status"] == "unsupported":
            assertions.append({"id": e["id"], "source": e["source"],
                               "grade": "unsupported",
                               "reason": e["reason"], "wall_s": 0.0})
        elif e["status"] == "vacuous_2state":
            assertions.append({"id": e["id"], "source": e["source"],
                               "grade": "vacuous",
                               "flags": e["flags"], "wall_s": 0.0})
        else:
            rec = results[e["id"]]
            assertions.append({"id": e["id"], "source": e["source"],
                               "flags": e["flags"], **rec})
    block["assertions"] = assertions
    block["distribution"] = distribution_of(assertions)
    block["wall_s"] = round(time.time() - t_start, 2)
    return block
