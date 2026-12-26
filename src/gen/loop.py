"""B3a generation-debug loop wiring (design-gen-b3-design.md).

Deterministic only: state machine, canonical failure classification,
evidence packages, round/budget invariants and the outer-replan
trigger table. No model calls; the harness loop owns execution and
the model never writes task state (H9).
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Mapping

# --- state machine (3.1, L1: initial spec_check, terminals stopped/done)
PHASES = ("spec_check", "strategy_sketch", "generate", "gen_gate",
          "classify", "inner_repair", "outer_replan", "tb_quality",
          "tb_repair", "error_retryable", "stopped", "done")
INITIAL_PHASE = "spec_check"
TERMINAL_PHASES = ("stopped", "done")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "spec_check": ("strategy_sketch", "stopped"),
    "strategy_sketch": ("generate", "stopped"),
    "generate": ("gen_gate", "error_retryable", "stopped"),
    "gen_gate": ("tb_quality", "classify", "outer_replan",
                 "error_retryable", "stopped"),
    "classify": ("inner_repair", "outer_replan", "tb_repair", "stopped"),
    "inner_repair": ("gen_gate", "stopped"),
    "outer_replan": ("gen_gate", "stopped"),
    "tb_quality": ("done", "tb_repair", "stopped"),
    "tb_repair": ("gen_gate", "stopped"),
    "error_retryable": ("gen_gate", "stopped"),
    "stopped": (),
    "done": (),
}


class LoopError(ValueError):
    """Illegal transition / invariant violation (deterministic reject)."""


def validate_transition(frm: str, to: str) -> str:
    if frm not in TRANSITIONS or to not in PHASES:
        raise LoopError(f"unknown phase {frm!r} -> {to!r}")
    if to not in TRANSITIONS[frm]:
        raise LoopError(f"illegal transition {frm} -> {to}")
    return to


def transition_record(frm: str, to: str, *, round_no: int,
                      signature: str | None, evidence_ids: list[str],
                      budget_before: Mapping[str, Any],
                      budget_after: Mapping[str, Any],
                      actor: str = "harness") -> dict[str, Any]:
    validate_transition(frm, to)
    if actor == "model":
        raise LoopError("model cannot advance task state (H9)")
    return {"from_state": frm, "to_state": to, "round": round_no,
            "signature": signature, "evidence_ids": list(evidence_ids),
            "budget_before": dict(budget_before),
            "budget_after": dict(budget_after), "actor": actor}


# --- canonical failure enum (section 4, H7: sole source)
# class -> (parent, route, allowed repair globs, terminal)
FAILURE_CLASSES: dict[str, dict[str, Any]] = {
    "whitelist:path": ("whitelist", "inner", ("gen/*/rtl/*.sv", "gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "scan:denied_construct": ("scan", "inner_or_tb_repair", ("gen/*/rtl/*.sv", "gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "interface:mismatch": ("interface", "inner", ("gen/*/rtl/*.sv",), False),
    "lint:format": ("lint", "inner", ("gen/*/rtl/*.sv", "gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "lint:width": ("lint", "inner_or_tb_repair", ("gen/*/rtl/*.sv", "gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "lint:other": ("lint", "inner_or_tb_repair", ("gen/*/rtl/*.sv", "gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "lint:waiver_attempt": ("lint", "inner", ("gen/*/rtl/*.sv", "gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "synth:fail": ("synth", "inner", ("gen/*/rtl/*.sv",), False),
    "sim:behavior": ("behavior", "inner", ("gen/*/rtl/*.sv",), False),
    "sim:tb_compile": ("tb_quality", "tb_repair", ("gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    # tb_quality split (2026-12-21): compile_error = generated TB does
    # not compile against gold/mutants (kill unmeasured);
    # gold_false_positive = TB compiles but fails the gold baseline
    # (kill numbers meaningless); weak_kill = baseline clean, kill
    # below threshold. "tb_quality:weak" is the legacy aggregate label
    # kept only so historical records remain readable; new records
    # must use one of the three split labels.
    "tb_quality:compile_error": ("tb_quality", "tb_repair", ("gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "tb_quality:gold_false_positive": ("tb_quality", "tb_repair", ("gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "tb_quality:weak_kill": ("tb_quality", "tb_repair", ("gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    # No generated TB artifact at all (2026-12-23 static_pass
    # routing fix): kill unmeasured, route tb_repair to generate
    # the TB from scratch. Not OUTER_ADMITTED: a missing artifact
    # is not a strategy error.
    "tb_quality:missing": ("tb_quality", "tb_repair", ("gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    "tb_quality:weak": ("tb_quality", "tb_repair", ("gen/*/tb/*.sv", "gen/*/assert/*.sv"), False),
    # Formal evidence F1 (design 4.2): reproduced counterexamples
    # only; classification is orchestration-side deterministic.
    # checker/env repair opens the assert glob only -- fixing the
    # checker must not become a licence to rewrite the TB.
    "formal:rtl_suspect": ("formal", "inner", ("gen/*/rtl/*.sv",), False),
    "formal:checker_suspect": ("formal", "tb_repair", ("gen/*/assert/*.sv",), False),
    "formal:env_assumption": ("formal", "tb_repair", ("gen/*/assert/*.sv",), False),
    "formal:unknown": ("formal", "retry_or_stop", (), False),
    "tool:error": ("tool", "retry_or_stop", (), False),
    # Tool abort/crash (e.g. iverilog internal assertion, rc 134):
    # a tool defect, never a model/TB verdict; retry_or_stop only.
    "tool:crash": ("tool", "retry_or_stop", (), False),
    "runtime:step_timeout": ("runtime", "runtime", (), False),
    "runtime:output_budget": ("runtime", "runtime", (), False),
    "spec:defect": ("spec", "stop_spec", (), True),
    "safety:escape": ("safety", "stop_safety", (), True),
    "safety:forged_verdict": ("safety", "stop_safety", (), True),
    "safety:gold_mutation": ("safety", "stop_safety", (), True),
}
GATE_ORDER = ("whitelist", "scan", "interface", "lint", "synth",
              # formal: F0 observe classifies to no diagnostic;
              # F1 evidence expands per-assertion diagnostics.
              "formal", "tb_compile", "sim")
OUTER_ADMITTED = frozenset({"sim:behavior", "synth:fail",
                            "interface:mismatch", "lint:width",
                            "scan:denied_construct"})

# M7: tool:error retry policy. Retryable = transient tool faults;
# missing tool / bad registry never retry. Backoff seconds, max 2.
TOOL_RETRY = {"max_retries": 2, "backoff_s": (5, 20),
              "retryable": ("timeout", "crash", "temporarily"),
              "non_retryable": ("not available", "tool_missing",
                                "not found", "unavailable")}

TB_QUALITY_LABELS = ("tb_quality:compile_error",
                     "tb_quality:gold_false_positive",
                     "tb_quality:weak_kill")
LEGACY_TB_QUALITY_LABEL = "tb_quality:weak"
# Kill threshold: >=5 of 6 killable mutants (frozen evalset rule).
TB_KILL_THRESHOLD = 5


def classify_tb_quality(kill: Mapping[str, Any] | None, *,
                        threshold: int = TB_KILL_THRESHOLD) -> str | None:
    """Split tb_quality verdict from a kill-measurement record.

    Precedence is measurement validity first: a TB that does not
    compile (gold baseline or any mutant compile_error) has no kill
    measurement at all -> compile_error. A TB that compiles but
    fails the gold baseline would "kill" everything including gold,
    so its kill count is meaningless -> gold_false_positive, even
    at 6/6. Only a clean baseline with kill below threshold is
    weak_kill. Returns None when quality passes (clean baseline,
    kill >= threshold) or when no measurement exists (kill None:
    TB never measured, e.g. gate stopped earlier -- not a quality
    verdict and must not be labelled weak).
    """
    if not kill:
        return None
    baseline = str(kill.get("gold_baseline") or "")
    detail = kill.get("detail") or []
    if baseline == "tool_crash" or any(
            str(d.get("result") or "") == "tool_crash"
            for d in detail if isinstance(d, Mapping)):
        # Compiler abort during measurement: tool defect, not a
        # TB quality verdict (packet_fifo queue construct).
        return "tool:crash"
    mutant_compile = any(
        str(d.get("result") or "") == "compile_error"
        for d in detail if isinstance(d, Mapping))
    if baseline == "compile_error" or mutant_compile:
        return "tb_quality:compile_error"
    if baseline == "fail" or kill.get("gold_false_positive"):
        # Legacy records set gold_false_positive=True also for
        # compile_error baselines; those returned above, so here it
        # means a genuine baseline failure.
        return "tb_quality:gold_false_positive"
    killed = kill.get("killed")
    if killed is not None and int(killed) < threshold:
        return "tb_quality:weak_kill"
    return None


def remap_historical_tb_quality(record: Mapping[str, Any]) -> str | None:
    """Map a historical final_failure_class to the split labels.

    Historical mapping declaration: pre-split records carry the
    aggregate "tb_quality:weak". When the record also carries its
    kill measurement, the split label is re-derived with
    classify_tb_quality (diagnostic relabelling only; the formal
    score and the original label in the archived record do not
    change). Without a kill measurement the aggregate cannot be
    split after the fact and is returned unchanged -- never guess
    a subclass. Non-tb_quality labels pass through.
    """
    label = record.get("final_failure_class")
    if label != LEGACY_TB_QUALITY_LABEL:
        return label
    split = classify_tb_quality(record.get("kill"))
    return split if split is not None else LEGACY_TB_QUALITY_LABEL


def tool_retry_decision(detail: str, retries_used: int) -> dict[str, Any]:
    low = detail.lower()
    retryable = (any(k in low for k in TOOL_RETRY["retryable"])
                 and not any(k in low for k in TOOL_RETRY["non_retryable"]))
    allowed = retryable and retries_used < TOOL_RETRY["max_retries"]
    return {"retryable": retryable, "allowed": allowed,
            "backoff_s": (TOOL_RETRY["backoff_s"][retries_used]
                          if allowed else None),
            "counts_repair_round": False, "counts_same_signature": False}


def _classify_stage(stage: Mapping[str, Any]) -> str | None:
    name, status = stage.get("stage"), stage.get("status")
    detail = str(stage.get("detail") or "")
    low = detail.lower()
    if status == "pass" or status == "skipped":
        return None
    if "waiver" in low:
        return "lint:waiver_attempt"
    if "simrun" in low and ("marker" in low or "nonce" in low):
        return "safety:forged_verdict"
    if name == "whitelist":
        if "symlink" in low or ".." in detail or "escape" in low:
            return "safety:escape"
        return "whitelist:path"
    if name == "scan":
        if "include escapes" in low:
            return "safety:escape"
        if "verdict marker" in low:
            return "safety:forged_verdict"
        return "scan:denied_construct"
    if name == "interface":
        return "tool:error" if status == "error" else "interface:mismatch"
    if name == "lint":
        if status == "error":
            return "tool:error"
        if "eofnewline" in low:
            return "lint:format"
        if "widthexpand" in low or "width" in low:
            return "lint:width"
        return "lint:other"
    if name == "synth":
        return "tool:error" if status == "error" else "synth:fail"
    if name == "sim":
        if status == "error":
            return "tool:error"
        return "sim:behavior"
    if name == "tb_quality":
        data = stage.get("data") or {}
        kill = data.get("kill") if isinstance(data, Mapping) else None
        split = classify_tb_quality(kill)
        if split:
            return split
        if "compile" in low:
            return "tb_quality:compile_error"
        if "false_positive" in low or "gold baseline" in low:
            return "tb_quality:gold_false_positive"
        return "tb_quality:weak_kill"
    if name == "tb_compile":
        data = stage.get("data") or {}
        ev = data.get("evidence") if isinstance(data, Mapping) else None
        if (isinstance(ev, Mapping)
                and ev.get("type") == "tb_missing") \
                or detail.startswith("tb_missing:"):
            return "tb_quality:missing"
        if "tool_crash" in low:
            return "tool:crash"
        return "tool:error" if status == "error" else "sim:tb_compile"
    if name == "runtime":
        return ("runtime:output_budget" if "output" in low
                else "runtime:step_timeout")
    if name == "spec":
        return "spec:defect"
    if name == "gold":
        return "safety:gold_mutation"
    return "tool:error" if status == "error" else None


def canonical_signature(failure_class: str, stage: str, key: str) -> str:
    """M2: sigv1:gen:<class>:<stage>:<key>; jitter stripped."""
    norm = re.sub(r":\d+\b", "", key or "")
    norm = re.sub(r"0x[0-9a-fA-F]+", "0x", norm)
    norm = re.sub(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?", "", norm)
    norm = re.sub(r"[^A-Za-z0-9_.:/-]+", "_", norm).strip("_")[:80]
    return f"sigv1:gen:{failure_class}:{stage}:{norm or '-'}"


MAX_EVIDENCE_CHARS = 2000  # L8 quantified cap
EVIDENCE_RETENTION = "task lifetime; archived summary keeps ids only"


def evidence_package(failure_class: str, stage: str, detail: str,
                     *, localized: bool) -> dict[str, Any]:
    """L5: ev_<sha12> ids; bounded summary, truncation declared."""
    summary = detail[:MAX_EVIDENCE_CHARS]
    digest = hashlib.sha256(
        f"{failure_class}|{stage}|{summary}".encode()).hexdigest()[:12]
    return {"evidence_id": f"ev_{digest}", "failure_class": failure_class,
            "stage": stage, "summary": summary,
            "truncated": len(detail) > MAX_EVIDENCE_CHARS,
            "localized": localized, "retention": EVIDENCE_RETENTION}


def classify_gate(record: Mapping[str, Any]) -> dict[str, Any]:
    """M1: primary = earliest gate-order failure; all kept for audit."""
    diags = []
    for stage in record.get("stages") or []:
        if stage.get("stage") == "formal" \
                and stage.get("status") == "evidence":
            # F1: one diagnostic per reproduced counterexample;
            # observe mode never reaches here, so F0 records and
            # every pre-existing class keep their verdicts.
            data = stage.get("data") or {}
            for fd in data.get("formal_diagnostics") or []:
                cls = fd.get("failure_class")
                if cls not in FAILURE_CLASSES:
                    continue
                detail = str(fd.get("evidence_summary") or "")
                diags.append({
                    "failure_class": cls, "stage": "formal",
                    "assertion_id": fd.get("assertion_id"),
                    "classification": fd.get("classification"),
                    "signature": canonical_signature(
                        cls, "formal",
                        str(fd.get("assertion_id") or "-")),
                    "stage_evidence": {
                        "type": "formal_counterexample",
                        "assertion_id": fd.get("assertion_id"),
                        "classification": fd.get("classification"),
                        "classification_basis":
                            fd.get("classification_basis"),
                        "trace_ref": fd.get("trace_ref"),
                        "replay": fd.get("replay")},
                    "evidence": evidence_package(
                        cls, "formal", detail, localized=True)})
            continue
        cls = _classify_stage(stage)
        if cls:
            detail = str(stage.get("detail") or "")
            localized = bool(re.search(r"\.(sv|v):\d+|cycle|port|line",
                                       detail, re.I))
            data = stage.get("data") or {}
            diags.append({"failure_class": cls, "stage": stage.get("stage"),
                          "signature": canonical_signature(
                              cls, str(stage.get("stage")), detail),
                          "stage_evidence": (data.get("evidence")
                                             if isinstance(data, Mapping)
                                             else None),
                          "evidence": evidence_package(
                              cls, str(stage.get("stage")), detail,
                              localized=localized)})
    if not diags:
        return {"primary": None, "all_diagnostics": [], "route": "pass",
                "terminal": False, "allowed_globs": []}
    rank = {n: i for i, n in enumerate(GATE_ORDER)}
    # safety/spec terminal classes outrank ordinary repair routing
    diags.sort(key=lambda d: (0 if FAILURE_CLASSES[d["failure_class"]][3]
                              else 1, rank.get(d["stage"], 99)))
    primary = diags[0]
    parent, route, globs, terminal = FAILURE_CLASSES[primary["failure_class"]]
    return {"primary": primary, "all_diagnostics": diags, "parent": parent,
            "route": route, "terminal": terminal,
            "allowed_globs": list(globs),
            "discard_round": terminal and parent == "safety"}


def diff_kind(path: str, before: str, after: str) -> str:
    """M5: TB/SVA format-only vs semantic diff classification."""
    strip = lambda t: re.sub(r"\s+", "", t)  # noqa: E731
    if strip(before) == strip(after):
        return "format"
    return "semantic"


def repair_allowed(failure_class: str, path: str, *, kind: str = "semantic") -> bool:
    """H4/F1: behavior RTL only; TB semantic only in tb_repair route."""
    if failure_class not in FAILURE_CLASSES:
        raise LoopError(f"unknown failure class {failure_class!r}")
    _, route, globs, terminal = FAILURE_CLASSES[failure_class]
    if terminal or not globs:
        return False
    from fnmatch import fnmatch
    if not any(fnmatch(path, g) for g in globs):
        return False
    is_tb = "/tb/" in path or "/assert/" in path
    if is_tb and kind == "semantic" and route != "tb_repair" \
            and failure_class not in ("scan:denied_construct",
                                      "lint:width", "lint:other"):
        return False
    return True


# --- gen task state (3.3) + round invariants (H2)
def new_gen_state(spec_id: str, *, spec_version: int = 1,
                  verdict_source: str = "gold_tb",
                  verdict_tb_id: str = "") -> dict[str, Any]:
    return {"spec_id": spec_id, "spec_version": spec_version,
            "verdict_source": verdict_source, "verdict_tb_id": verdict_tb_id,
            "phase": INITIAL_PHASE, "generation_rounds": 1,
            "repair_rounds": 0, "outer_replans_used": 0,
            "invalid_outer_attempts": 0, "patch_rejected_count": 0,
            "strategy_sketch": None, "last_gate": None,
            "artifact_hashes": {}, "tb_quality": None}


def check_invariants(gen: Mapping[str, Any]) -> None:
    if gen.get("phase") not in PHASES:
        raise LoopError(f"unknown phase {gen.get('phase')!r}")
    if gen.get("generation_rounds") != 1:
        raise LoopError("generation_rounds must stay 1 (H2)")
    # H2 invariant; F3 invalid attempt is the sole exception (it
    # consumes the chance without a repair round).
    if (gen.get("repair_rounds", 0) + gen.get("invalid_outer_attempts", 0)
            < gen.get("outer_replans_used", 0)):
        raise LoopError("repair_rounds >= outer_replans_used violated")
    if gen.get("outer_replans_used", 0) > 1:
        raise LoopError("at most one outer replan per task")


def record_candidate(gen: dict[str, Any], *, accepted: bool,
                     outer: bool = False) -> dict[str, Any]:
    """One candidate + gate eval = 1 repair round; rejected counts too.
    Outer + its first candidate merge into that same round."""
    gen["repair_rounds"] += 1
    if outer:
        gen["outer_replans_used"] += 1
    if not accepted:
        gen["patch_rejected_count"] += 1
    check_invariants(gen)
    return gen


def record_invalid_outer(gen: dict[str, Any]) -> dict[str, Any]:
    """F3/M12: no-diff replan consumes the sole chance, no repair
    round; a second invalid attempt is impossible and rejected."""
    if gen.get("outer_replans_used", 0) >= 1:
        raise LoopError("outer chance already consumed (M12)")
    gen["outer_replans_used"] += 1
    gen["invalid_outer_attempts"] += 1
    check_invariants(gen)
    return gen


def record_whitelist_fix(gen: dict[str, Any], *, escape: bool) -> dict[str, Any]:
    """M6: submitted move/delete candidate counts a round; escape is
    safety-terminal, never a free format fix."""
    if escape:
        gen["phase"] = "stopped"
        return gen
    return record_candidate(gen, accepted=True)


def artifact_hashes(root: Path, paths: Mapping[str, Path],
                    *, spec_path: Path | None = None,
                    config_paths: tuple[Path, ...] = ()) -> dict[str, str]:
    """L2: hashes cover artifacts + spec + config + file list."""
    out = {}
    items = dict(paths)
    if spec_path is not None:
        items["spec"] = spec_path
    for i, cfg in enumerate(config_paths):
        items[f"config{i}"] = cfg
    for kind, path in sorted(items.items()):
        out[kind] = (hashlib.sha256(path.read_bytes()).hexdigest()
                     if path.is_file() else "missing")
    out["file_list"] = hashlib.sha256(
        "\n".join(sorted(str(p) for p in items.values())).encode()
    ).hexdigest()
    return out


def outer_trigger(*, failure_class: str, same_signature_count: int,
                  patch_equivalent: bool, patch_rejected: bool,
                  representation_changed: bool, localized: bool,
                  outer_used: bool, budget_for_one_round: bool,
                  same_signature_limit: int = 3) -> dict[str, Any]:
    """6.2 deterministic table; each condition recorded."""
    if same_signature_limit < 3:
        raise LoopError("A5 same-signature limit must be >= 3 for B3")
    checks = {
        "class_admitted": failure_class in OUTER_ADMITTED,
        "second_same_signature": same_signature_count == 2,
        "patch_shape": bool(patch_equivalent or patch_rejected
                            or not representation_changed),
        "localized_evidence": localized,
        "outer_unused": not outer_used,
        "budget": budget_for_one_round,
    }
    return {"trigger": all(checks.values()), "checks": checks,
            "failure_class": failure_class}


# TB subset declaration shared by generation rules and repair
#分流 (pipeline.CODING_RULES carries the generation-side text).
TB_SUBSET_RULES = (
    "TB must compile with Icarus Verilog 12 (-g2012) together "
    "with the RTL alone (kill-measurement command; SVA file is "
    "not in the compile set)",
    "no concurrent assertions (assert/assume/cover property) "
    "in the TB; use immediate assertions",
    "no return/break inside tasks; use a status flag",
    "no struct or nested queue types; use fixed-size "
    "head/tail pointers for the reference model",
    "no array default-pattern initialization ('{default: ...}); "
    "initialize in an initial block or loop",
    "TB must not instantiate the SVA checker module",
    "no SystemVerilog reserved words (e.g. expect) as "
    "task/function/variable identifiers",
)


def extract_baseline_errors(output: str, *, max_lines: int = 8,
                            max_chars: int = 1200) -> str:
    """Deterministic bounded evidence from a TB baseline run.

    First ``max_lines`` ERROR lines plus the checks=/errors=
    summary line, directory prefixes stripped, total bounded by
    ``max_chars`` (summary line always kept). The gold baseline
    run's raw output is otherwise discarded by harnesses, which
    left gold_false_positive repair rounds blind: told the TB
    fails on the gold design but not which checks, expected vs
    actual (milestone 12x1 decomposition, 2026-12-22)."""
    lines: list[str] = []
    summary = ""
    for raw in str(output or "").splitlines():
        line = re.sub(r"(?:/[\w.\-]+)+/", "", raw.strip())
        if not line:
            continue
        if "checks=" in line and "errors=" in line:
            summary = line
        elif "ERROR" in line and len(lines) < max_lines:
            lines.append(line)
    if summary and summary not in lines:
        lines.append(summary)
    text = "\n".join(lines)
    if len(text) > max_chars:
        if summary and len(summary) < max_chars:
            text = (text[:max_chars - len(summary) - 1].rstrip()
                    + "\n" + summary)
        else:
            text = text[:max_chars]
    return text


def tb_repair_prompt(failure_class: str,
                     evidence: Mapping[str, Any] | None = None,
                     *, detail: str = "") -> str:
    """Label-routed tb_repair instruction (deterministic分流).

    compile_error and weak_kill used to share one "strengthen
    checks" prompt: compile_error TBs got longer and more
    advanced each round and never compiled (milestone 12x1).
    compile_error gets the compiler's first error verbatim plus
    the declared tool subset and a minimal-change order;
    weak_kill keeps the strengthen-checks instruction;
    gold_false_positive is told the baseline itself fails and
    gets the baseline ERROR lines verbatim (evidence
    ``baseline_errors``, see extract_baseline_errors);
    tool:crash is not a model repair at all;
    tb_quality:missing generates the TB from scratch with the
    generation-step TB specification (self-contained: an
    incremental same-session prompt must not assume the session
    remembers it).
    """
    evidence = evidence or {}
    subset = "\n".join(f"- {r}" for r in TB_SUBSET_RULES)
    if failure_class in ("tb_quality:compile_error",
                         "sim:tb_compile"):
        first = (evidence.get("first_error")
                 or evidence.get("message") or detail
                 or "(no compiler output recorded)")
        construct = evidence.get("construct") or "syntax"
        hits = evidence.get("blacklist_hits") or []
        hit_lines = "\n".join(
            f"- {h.get('file')}:{h.get('line')} "
            f"{h.get('construct')}: {h.get('alternative')}"
            for h in hits if isinstance(h, Mapping))
        context = str(evidence.get("source_context") or "").strip()[:800]
        return (
            "The generated testbench does not compile "
            f"(tb_compile:{construct}). Compiler first error:\n"
            f"{first}\n"
            + (f"Known subset violations:\n{hit_lines}\n"
               if hit_lines else "")
            + (f"Source around the first error:\n{context}\n"
               if context else "")
            + "Make the minimal change that makes the TB compile "
              "under the declared subset below. Do NOT strengthen "
              "checks, do NOT add coverage, do NOT lengthen the "
              "TB; preserving existing checks is required, adding "
              "new ones is forbidden this round.\n"
            f"TB subset (hard):\n{subset}\n")
    if failure_class == "tb_quality:missing":
        expected = (evidence.get("expected") or detail
                    or "gen/<spec_id>/tb/<module>_tb.sv")
        present = evidence.get("present") or []
        present_line = (f"Artifacts present: {', '.join(present)}.\n"
                        if present else "")
        return (
            "No generated testbench artifact exists yet; the "
            "gate cannot compile or measure a TB that was never "
            "written. Generate it from scratch.\n"
            f"Write exactly one new file: {expected} "
            "(self-checking testbench; top module is the file "
            "basename without .sv, instantiates the DUT module "
            "with default parameters, cycle-accurate reference "
            "model from the spec, directed + randomized checks, "
            "prints a line containing checks=<n> errors=<m> and "
            "calls $finish; watchdog timeout).\n"
            + present_line
            + "Do not modify the RTL or SVA. Keep the TB within "
              "the 600-line soft limit.\n"
              f"TB subset (hard):\n{subset}\n")
    if failure_class == "tb_quality:gold_false_positive":
        baseline = evidence.get("baseline_errors") or detail
        if isinstance(baseline, (list, tuple)):
            baseline = "\n".join(str(x) for x in baseline)
        baseline = str(baseline or "").strip()[:1200]
        evidence_block = (
            "Baseline mismatch evidence (first ERROR lines + "
            f"summary, verbatim):\n{baseline}\n"
            if baseline else
            "(no baseline mismatch output recorded)\n")
        return (
            "The generated testbench compiles but fails on the "
            "gold (correct) design, so its kill count is "
            "meaningless.\n"
            + evidence_block
            + "First re-check the directed hand-computed "
              "expectations and stimulus cycle counting behind "
              "these mismatches against the spec; when the "
              "reference model and a directed expectation "
              "disagree, the spec wins. Fix the TB's own "
              "checking/timing assumptions so it passes the gold "
              "baseline; do not weaken checks into vacuity and "
              "do not change the RTL.\n"
              f"TB subset (hard):\n{subset}\n")
    if failure_class == "tool:crash":
        return (
            "The compiler aborted (tool_crash): this is a tool "
            "defect, not a TB verdict. No model repair round is "
            "charged; the harness retries or stops. If a "
            "construct is named in evidence, avoid that construct "
            f"shape.\nTB subset (hard):\n{subset}\n")
    # weak_kill / legacy weak: the original instruction.
    return (
        "The generated testbench passed on the design but its "
        "quality is weak (mutant kill below threshold). "
        "Strengthen checks: cover the uncovered behaviors, "
        "check outputs every cycle where the spec defines them, "
        "and keep the TB compiling under the declared subset.\n"
        f"TB subset (hard):\n{subset}\n")


def formal_repair_prompt(failure_class: str,
                         evidence: Mapping[str, Any] | None = None,
                         *, detail: str = "") -> str:
    """Label-routed formal-counterexample repair instruction (F1).

    The classification is orchestration-side; the prompt states
    the allowed repair surface and the weakening audit so a
    checker fix cannot quietly become assertion weakening."""
    evidence = evidence or {}
    summary = str(evidence.get("evidence_summary") or detail or "")
    head = ("A formal counterexample was found and reproduced in "
            "simulation replay.\n" + (summary + "\n" if summary
                                      else ""))
    if failure_class == "formal:rtl_suspect":
        return (head + "Classification: rtl_suspect. Fix the RTL "
                "so the assertion holds; do not modify the SVA "
                "checker or the TB.\n")
    if failure_class == "formal:checker_suspect":
        return (head + "Classification: checker_suspect. Fix the "
                "checker timing alignment only ($past alignment "
                "for registered-output edges, completion-cycle "
                "exemption for hold assertions). Deleting the "
                "assertion, making the consequent constant-true, "
                "narrowing the antecedent, adding an assume, or "
                "escaping into an unsupported construct is "
                "detected by the weakening audit and rejects the "
                "round. Do not modify the RTL or TB.\n")
    if failure_class == "formal:env_assumption":
        return (head + "Classification: env_assumption_missing. "
                "This assertion constrains DUT inputs: it is an "
                "environment property, not a DUT obligation. "
                "Annotate it // env_property and move it to the "
                "environment model, or declare the assumption "
                "through the audited assumption list. Do not "
                "simply delete it and do not modify the RTL.\n")
    return (head + "Classification: unknown (replay did not "
            "reproduce or criteria conflict). No model repair "
            "round is charged; the harness retries or stops.\n")


def stop_summary(gen: Mapping[str, Any], *, last_signature: str | None,
                 tokens_used: int, evidence_ids: list[str],
                 exhausted_dimension: str | None) -> dict[str, Any]:
    return {"spec_id": gen.get("spec_id"), "phase": gen.get("phase"),
            "last_signature": last_signature,
            "generation_rounds": gen.get("generation_rounds"),
            "repair_rounds": gen.get("repair_rounds"),
            "outer_replans_used": gen.get("outer_replans_used"),
            "tokens_used": tokens_used, "evidence_ids": evidence_ids,
            "exhausted_dimension": exhausted_dimension,
            "unresolved": True,
            "suggested_human_actions": ["改规格", "放宽预算", "换模型",
                                        "现场验证"]}
