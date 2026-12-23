"""Multi-agent orchestration M3: debug agent + TraceWeave refs.

Deterministic only (pure stdlib, no model calls, no TraceWeave
calls), same discipline as envelope.py (M0) / case_ledger.py
(M1) / review.py (M2): versioned records, structured errors,
unknown-field / absolute-path rejection, field caps (rejected,
never silently truncated).

Design section 3 + M3 acceptance (section 9), with the
VCS/Verdi/TraceWeave appendix seam contract (section 4):

- TraceWeave is reached only through the orchestration-layer
  proxy; the model never calls raw TraceWeave tools and never
  sees raw returns. What crosses the seam is an evidence
  reference: evidence_id + bounded summary + signal path /
  time window / waveform identifier / source path:line, so the
  reference stays checkable. Raw payload fields are rejected by
  name; a truncated summary must declare truncation and retain
  the signal+window reference for a later re-query (never
  silently dropped).
- The debug dispatch carries the case's excluded hypotheses
  and attempted actions from the M1 ledger, so excluded
  hypotheses are not re-explored; a returned hypothesis that
  deterministically matches an excluded one is flagged as a
  repeat (normalized-text match, no model judgement).
- Root-cause hypotheses are claims, not verdicts: each must
  cite dispatched evidence ids, and claim_check results are
  recorded per hypothesis with a measurable pass rate
  (ok / checked; unchecked claims never enter the rate, and
  no rate is invented when nothing was checked). claim_check
  only marks, never blocks and never proves a claim true --
  same口径 as the archive claim_check.
- The debug receipt carries no verdict_refs and no
  failure_class: it cannot close a case or reclassify a
  failure. Closure stays on the M1 dual path; newly excluded
  hypotheses and attempted actions are written back to the
  ledger as evidence appends.

M3 scope only: no real TraceWeave/harness/MCP wiring (the proxy
that produces evidence references is site integration), no
concurrency tokens or queue priority (M4). Evidence summaries
share the debug log bucket; the pack cap below is the declared
summary budget inside it, not a new bucket.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping, Sequence

from .envelope import (estimate_tokens_chars4, make_envelope,
                       make_receipt, validate_envelope)
from .loop import FAILURE_CLASSES

SCHEMA_VERSION = 1
DEBUG_TIER = "debug"            # design section 3: debug 128K
# TraceWeave evidence kinds, from the appendix tool surface
# (parse_sim_log / waveform window / explain_signal_driver /
# find_signal_loads / trace_signal_path / trace_x_source).
EVIDENCE_KINDS = ("sim_log", "waveform_window", "signal_driver",
                  "signal_loads", "signal_path", "x_source")
MAX_EVIDENCE_REFS = 16
MAX_SUMMARY_CHARS = 1000
# Declared summary budget for one dispatch, inside the shared
# 32K-token debug log bucket (appendix seam contract 1).
MAX_PACK_SUMMARY_CHARS = 8000
MAX_HYPOTHESES = 8
# Aligned with case_ledger MAX_TEXT_CHARS so a hypothesis can
# be recorded as excluded verbatim, never truncated into it.
MAX_HYPOTHESIS_CHARS = 200
MAX_SUGGESTED_ACTIONS = 8
MAX_ACTION_CHARS = 200
MAX_ID_CHARS = 128
MAX_SIGNAL_PATH_CHARS = 256

_EVIDENCE_FIELDS = {"evidence_id", "kind", "summary",
                    "signal_path", "time_window", "waveform_ref",
                    "source_ref", "truncated"}
# Raw TraceWeave payloads must never cross the seam; rejected
# by name so the audit reason is unambiguous.
_FORBIDDEN_EVIDENCE_FIELDS = {"raw", "raw_text", "raw_return",
                              "waveform_data", "fsdb", "dump"}
_HYPOTHESIS_FIELDS = {"statement", "evidence_ids", "citation",
                      "suggested_action"}
_FORBIDDEN_HYPOTHESIS_FIELDS = {"verdict", "score", "pass_fail",
                                "passed", "gate", "root_cause"}
_CITATION_RE = re.compile(r"^(.+):(\d+)(?:-(\d+))?$")


class DebugError(ValueError):
    """Debug dispatch/evidence/hypothesis rejection.

    ``errors`` is a list of {"field", "code", "message"} dicts.
    """

    def __init__(self, errors: Sequence[Mapping[str, str]]):
        self.errors = [dict(e) for e in errors]
        super().__init__("; ".join(
            f"{e['field']}: {e['message']}" for e in self.errors))


def _err(errors: list, field: str, code: str, message: str) -> None:
    errors.append({"field": field, "code": code, "message": message})


def _fail(field: str, code: str, message: str):
    raise DebugError([{"field": field, "code": code,
                       "message": message}])


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) \
        and not isinstance(value, bool)


def _check_str(errors, field, value, *, max_chars, required=True):
    if value is None:
        if required:
            _err(errors, field, "missing",
                 "required string is missing")
        return None
    if not isinstance(value, str):
        _err(errors, field, "type", "must be a string")
        return None
    if required and not value.strip():
        _err(errors, field, "empty", "must not be empty")
        return None
    if len(value) > max_chars:
        _err(errors, field, "too_long",
             f"exceeds {max_chars} chars (got {len(value)})")
        return None
    return value


def _check_relative_path(errors, field, value):
    """Relative paths only: no absolute/local paths in records."""
    text = _check_str(errors, field, value, max_chars=256)
    if text is None:
        return None
    parts = text.replace("\\", "/").split("/")
    if (text.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", text)
            or ".." in parts):
        _err(errors, field, "not_relative",
             "must be a relative path without '..'")
        return None
    return text


def _check_source_ref(errors, field, value):
    """source_ref is relative path:line[-line], checkable."""
    text = _check_str(errors, field, value, max_chars=256)
    if text is None:
        return None
    match = _CITATION_RE.match(text)
    if not match:
        _err(errors, field, "format",
             "must be relative path:line or path:start-end")
        return None
    if _check_relative_path(errors, field, match.group(1)) is None:
        return None
    start = int(match.group(2))
    end = int(match.group(3)) if match.group(3) else start
    if start < 1 or end < start:
        _err(errors, field, "range",
             "line range must satisfy 1 <= start <= end")
        return None
    return text


def evidence_ref_errors(refs: Any) -> list[dict]:
    """All schema errors for TraceWeave evidence refs ([] == ok).

    A ref is evidence_id + bounded summary + checkable pointer
    (signal path / time window / waveform id / source
    path:line). Raw payloads and absolute paths are rejected;
    truncated summaries must retain signal+window so the cut
    part can be re-queried by reference.
    """
    errors: list[dict] = []
    if not isinstance(refs, (list, tuple)):
        _err(errors, "evidence_refs", "type", "must be a list")
        return errors
    if len(refs) > MAX_EVIDENCE_REFS:
        _err(errors, "evidence_refs", "too_many",
             f"exceeds {MAX_EVIDENCE_REFS} refs "
             f"(got {len(refs)})")
    seen_ids: set[str] = set()
    total_summary = 0
    for i, item in enumerate(refs[:MAX_EVIDENCE_REFS]):
        field = f"evidence_refs[{i}]"
        if not isinstance(item, Mapping):
            _err(errors, field, "type", "must be an object")
            continue
        for key in item:
            if key in _FORBIDDEN_EVIDENCE_FIELDS:
                _err(errors, f"{field}.{key}", "raw_payload",
                     "raw TraceWeave returns never cross the "
                     "seam; cite evidence_id + bounded summary")
            elif key not in _EVIDENCE_FIELDS:
                _err(errors, f"{field}.{key}", "unknown_field",
                     "field is not in schema_version 1")
        evidence_id = _check_str(
            errors, f"{field}.evidence_id",
            item.get("evidence_id"), max_chars=MAX_ID_CHARS)
        if evidence_id is not None:
            if evidence_id in seen_ids:
                _err(errors, f"{field}.evidence_id", "duplicate",
                     "evidence_id declared twice")
            seen_ids.add(evidence_id)
        kind = item.get("kind")
        if kind not in EVIDENCE_KINDS:
            _err(errors, f"{field}.kind", "enum",
                 f"must be one of {EVIDENCE_KINDS}")
        summary = _check_str(errors, f"{field}.summary",
                             item.get("summary"),
                             max_chars=MAX_SUMMARY_CHARS)
        if summary is not None:
            total_summary += len(summary)
        signal_path = item.get("signal_path")
        if signal_path is not None:
            _check_str(errors, f"{field}.signal_path",
                       signal_path,
                       max_chars=MAX_SIGNAL_PATH_CHARS)
            if isinstance(signal_path, str) and (
                    signal_path.startswith(("/", "~"))
                    or re.match(r"^[A-Za-z]:", signal_path)):
                _err(errors, f"{field}.signal_path",
                     "not_relative",
                     "signal_path is a hierarchy path, not a "
                     "filesystem path")
        window = item.get("time_window")
        if window is not None:
            if not isinstance(window, (list, tuple)) \
                    or len(window) != 2 \
                    or not all(_is_number(v) for v in window) \
                    or window[0] < 0 or window[1] < window[0]:
                _err(errors, f"{field}.time_window", "range",
                     "must be [start, end] numbers with "
                     "0 <= start <= end")
        if item.get("waveform_ref") is not None:
            _check_str(errors, f"{field}.waveform_ref",
                       item["waveform_ref"],
                       max_chars=MAX_ID_CHARS)
        if item.get("source_ref") is not None:
            _check_source_ref(errors, f"{field}.source_ref",
                              item["source_ref"])
        truncated = item.get("truncated", False)
        if not isinstance(truncated, bool):
            _err(errors, f"{field}.truncated", "type",
                 "must be a boolean")
        elif truncated and (not signal_path or window is None):
            _err(errors, f"{field}.truncated",
                 "truncation_unreferenced",
                 "truncated evidence must retain signal_path "
                 "+ time_window for re-query by reference")
        # Checkable pointer: at least one of signal/source/log
        # anchor must be present, else the ref is uncheckable.
        if kind in ("waveform_window", "signal_driver",
                    "signal_loads", "signal_path", "x_source") \
                and not signal_path:
            _err(errors, f"{field}.signal_path", "missing",
                 f"{kind} evidence requires a signal_path")
        if kind == "signal_driver" \
                and item.get("source_ref") is None:
            _err(errors, f"{field}.source_ref", "missing",
                 "signal_driver evidence requires source "
                 "path:line")
    if total_summary > MAX_PACK_SUMMARY_CHARS:
        _err(errors, "evidence_refs", "pack_too_large",
             f"summaries total {total_summary} chars, exceeds "
             f"the declared {MAX_PACK_SUMMARY_CHARS}-char "
             "summary budget inside the debug log bucket; "
             "reference more, summarize less")
    return errors


def validate_evidence_refs(
        refs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Normalized evidence refs, or DebugError with all errors."""
    errors = evidence_ref_errors(refs)
    if errors:
        raise DebugError(errors)
    out = []
    for item in refs:
        entry = {"evidence_id": item["evidence_id"],
                 "kind": item["kind"],
                 "summary": item["summary"],
                 "truncated": bool(item.get("truncated", False))}
        for key in ("signal_path", "waveform_ref", "source_ref"):
            if item.get(key) is not None:
                entry[key] = item[key]
        if item.get("time_window") is not None:
            entry["time_window"] = list(item["time_window"])
        out.append(entry)
    return out


def normalize_hypothesis(text: str) -> str:
    """Deterministic hypothesis normalization for repeat checks.

    Lowercase, punctuation to space, whitespace collapsed. No
    semantic judgement: near-duplicates with different wording
    are not repeats by this measure and stay a human call.
    """
    lowered = re.sub(r"[^\w]+", " ", str(text).lower(),
                     flags=re.UNICODE)
    return " ".join(lowered.split())


def is_excluded_repeat(statement: str,
                       excluded: Sequence[str]) -> bool:
    """True iff statement matches an excluded hypothesis.

    Normalized equality, or one normalized text containing the
    other (a reworded superset/subset of an excluded claim is
    still re-exploring it). Empty normalized text never matches.
    """
    norm = normalize_hypothesis(statement)
    if not norm:
        return False
    for entry in excluded:
        other = normalize_hypothesis(entry)
        if other and (norm == other or norm in other
                      or other in norm):
            return True
    return False


def debug_prompt(*, failure_class: str,
                 evidence_refs: Sequence[Mapping[str, Any]],
                 excluded_hypotheses: Sequence[str] = (),
                 attempted_actions: Sequence[str] = (),
                 detail: str = "") -> str:
    """Debug prompt (orchestration-layer text).

    Excluded hypotheses and attempted actions are stated as
    do-not-repeat; evidence is cited by id only -- the agent
    has no raw TraceWeave tool and must not invent signal
    values beyond the bounded summaries.
    """
    lines = [
        "Debug investigation. You do not own any verdict: do "
        "not output PASS or FAIL, do not edit files, and do not "
        "propose waivers. Hypotheses are claims to be checked "
        "(claim_check + reproduction), not conclusions.",
        f"Failure class: {failure_class}",
        "Evidence (cite by evidence_id; summaries are bounded "
        "and may be truncated -- do not invent values beyond "
        "them):",
    ]
    for ref in evidence_refs:
        pointer = ref.get("signal_path") or ref.get(
            "source_ref") or ref["kind"]
        mark = " [truncated]" if ref.get("truncated") else ""
        lines.append(
            f"- [{ref['evidence_id']}] ({ref['kind']}) "
            f"{pointer}: {ref['summary']}{mark}")
    if excluded_hypotheses:
        lines.append(
            "Already excluded -- do not re-explore these "
            "hypotheses:")
        lines += [f"- {text}" for text in excluded_hypotheses]
    if attempted_actions:
        lines.append("Already attempted:")
        lines += [f"- {text}" for text in attempted_actions]
    if detail:
        lines.append(f"Context: {detail}")
    lines.append(
        "Report hypotheses as a list; each hypothesis must "
        "carry statement, evidence_ids (from the list above), "
        "and citation (relative path:line supporting it) where "
        "available. Also list newly excluded hypotheses with "
        "the evidence that excluded them. An empty hypotheses "
        "list is a valid result.")
    return "\n".join(lines)


def debug_dispatch(*, task_id: str, case: Mapping[str, Any],
                   evidence_refs: Sequence[Mapping[str, Any]],
                   attempt: int = 1,
                   parent_task_id: str | None = None,
                   lease_id: str | None = None,
                   data_class: str = "local_only",
                   spec_refs: Sequence[str] = (),
                   detail: str = "",
                   executor_class: str = "local",
                   ) -> dict[str, Any]:
    """Envelope + prompt for one debug investigation.

    ``case`` is an M1 ledger case record (open only: a closed
    case is not re-debugged without reopening, which M1 does
    not provide). Excluded hypotheses / attempted actions ride
    the dispatch so they are not re-explored. Read-only:
    write_scope is empty; fixes go through the repair agent.
    """
    failure_class = case.get("failure_class")
    if failure_class not in FAILURE_CLASSES:
        _fail("case.failure_class", "enum",
              "debug dispatch requires a canonical failure "
              "class (loop.FAILURE_CLASSES)")
    if case.get("status") != "open":
        _fail("case.status", "not_open",
              "debug dispatch requires an open case; closed "
              "cases are not re-debugged")
    case_id = case.get("case_id")
    if not case_id:
        _fail("case.case_id", "missing",
              "debug dispatch requires the ledger case_id")
    refs = validate_evidence_refs(evidence_refs)
    excluded = list(case.get("excluded_hypotheses") or [])
    attempted = list(case.get("attempted_actions") or [])
    envelope = make_envelope(
        task_id=task_id, role="debug",
        goal=f"debug {failure_class} case {case_id}: root-cause "
             "hypotheses with evidence citations, no verdict",
        attempt=attempt, parent_task_id=parent_task_id,
        lease_id=lease_id, case_id=case_id,
        data_class=data_class, write_scope=[],
        spec_refs=spec_refs,
        artifact_refs=[ref["evidence_id"] for ref in refs],
        evidence_ref=refs[0]["evidence_id"] if refs else None,
        tier=DEBUG_TIER, max_rounds=1,
        executor_class=executor_class)
    summary_chars = sum(len(ref["summary"]) for ref in refs)
    return {
        "envelope": envelope,
        "prompt": debug_prompt(
            failure_class=failure_class, evidence_refs=refs,
            excluded_hypotheses=excluded,
            attempted_actions=attempted, detail=detail),
        "case_id": case_id,
        "failure_class": failure_class,
        "evidence_refs": refs,
        "excluded_hypotheses": excluded,
        "attempted_actions": attempted,
        "evidence_summary_chars": summary_chars,
        "evidence_summary_tokens_est":
            estimate_tokens_chars4("x" * summary_chars),
    }


def hypothesis_errors(
        hypotheses: Any, *,
        evidence_ids: Sequence[str]) -> list[dict]:
    """All schema errors for a hypotheses list ([] == valid).

    A hypothesis is a claim: statement + at least one
    dispatched evidence_id; verdict/root-cause vocabulary is
    rejected by name.
    """
    errors: list[dict] = []
    if not isinstance(hypotheses, (list, tuple)):
        _err(errors, "hypotheses", "type", "must be a list")
        return errors
    if len(hypotheses) > MAX_HYPOTHESES:
        _err(errors, "hypotheses", "too_many",
             f"exceeds {MAX_HYPOTHESES} hypotheses "
             f"(got {len(hypotheses)})")
    known = set(evidence_ids)
    for i, item in enumerate(hypotheses[:MAX_HYPOTHESES]):
        field = f"hypotheses[{i}]"
        if not isinstance(item, Mapping):
            _err(errors, field, "type", "must be an object")
            continue
        for key in item:
            if key in _FORBIDDEN_HYPOTHESIS_FIELDS:
                _err(errors, f"{field}.{key}", "verdict_field",
                     "hypotheses are claims, not verdicts or "
                     "established root causes")
            elif key not in _HYPOTHESIS_FIELDS:
                _err(errors, f"{field}.{key}", "unknown_field",
                     "field is not in schema_version 1")
        _check_str(errors, f"{field}.statement",
                   item.get("statement"),
                   max_chars=MAX_HYPOTHESIS_CHARS)
        ids = item.get("evidence_ids")
        if not isinstance(ids, (list, tuple)) or not ids:
            _err(errors, f"{field}.evidence_ids", "missing",
                 "each hypothesis must cite at least one "
                 "dispatched evidence_id")
        else:
            for j, evidence_id in enumerate(ids):
                if evidence_id not in known:
                    _err(errors,
                         f"{field}.evidence_ids[{j}]",
                         "not_dispatched",
                         "evidence_id was not in the dispatch")
        if item.get("citation") is not None:
            _check_source_ref(errors, f"{field}.citation",
                              item["citation"])
        if item.get("suggested_action") is not None:
            _check_str(errors, f"{field}.suggested_action",
                       item["suggested_action"],
                       max_chars=MAX_ACTION_CHARS)
    return errors


def _default_claim_checker():
    """ingest.tasks.check_claim, imported lazily.

    gen must not hard-depend on the ingest index stack; when it
    is unavailable the checker is None and claims are reported
    unchecked with the reason, never silently passed.
    """
    try:
        from ingest.tasks import check_claim
    except Exception:
        return None
    return check_claim


def run_claim_checks(
        hypotheses: Sequence[Mapping[str, Any]], *,
        checker: Callable[..., Mapping[str, Any]] | None = None,
        chunk_store: Any = None) -> dict[str, Any]:
    """claim_check per hypothesis + measurable pass rate.

    ``checker`` has the ingest check_claim signature
    (conclusion, path, start_line, end_line, chunk_store).
    A hypothesis without a citation, or with no checker/index,
    is unchecked and stays out of the rate denominator;
    pass_rate is None when nothing was checked -- a rate is
    never invented from no checks. Markers only: a warning
    flags claim_unverified, it does not block or disprove.
    """
    if checker is None:
        checker = _default_claim_checker()
    results = []
    checked = ok = warning = unchecked = 0
    for item in hypotheses:
        citation = item.get("citation")
        if checker is None or not citation:
            reason = ("no claim checker available"
                      if checker is None
                      else "no citation to check against")
            results.append({
                "statement": item["statement"],
                "status": "unchecked", "ok": None,
                "claim_unverified": True,
                "warnings": [reason]})
            unchecked += 1
            continue
        match = _CITATION_RE.match(citation)
        path = match.group(1)
        start = int(match.group(2))
        end = int(match.group(3)) if match.group(3) else start
        outcome = dict(checker(item["statement"], path, start,
                               end, chunk_store))
        status = outcome.get("status", "unchecked")
        if status == "unchecked" or not outcome.get("checked"):
            unchecked += 1
            status = "unchecked"
        elif outcome.get("ok"):
            checked += 1
            ok += 1
            status = "ok"
        else:
            checked += 1
            warning += 1
            status = "warning"
        results.append({
            "statement": item["statement"], "status": status,
            "ok": outcome.get("ok"),
            "claim_unverified":
                bool(outcome.get("claim_unverified", True)),
            "warnings": list(outcome.get("warnings") or [])})
    return {
        "results": results,
        "checked": checked, "ok": ok, "warning": warning,
        "unchecked": unchecked,
        "pass_rate": (ok / checked) if checked else None,
    }


def debug_receipt(dispatch: Mapping[str, Any], *,
                  hypotheses: Sequence[Mapping[str, Any]] = (),
                  newly_excluded: Sequence[str] = (),
                  execution_status: str = "done",
                  conclusion: str = "",
                  exit_reason: str = "",
                  retryable: bool = False,
                  metering: Mapping[str, Any] | None = None,
                  claim_checker: Callable[..., Any] | None = None,
                  chunk_store: Any = None,
                  ) -> dict[str, Any]:
    """Receipt + validated hypotheses for a debug dispatch.

    By construction the receipt carries no verdict_refs and no
    failure_class. Repeat hypotheses (matching the dispatch's
    excluded list) are flagged and counted, not silently
    accepted as new exploration; claim_check outcomes and the
    pass rate ride beside the receipt.
    """
    envelope = validate_envelope(dispatch["envelope"])
    if envelope["role"] != "debug":
        _fail("envelope.role", "enum",
              "debug_receipt requires a debug dispatch")
    if envelope["write_scope"]:
        _fail("envelope.write_scope", "not_empty",
              "debug is read-only; write_scope must be empty")
    evidence_ids = [ref["evidence_id"]
                    for ref in dispatch["evidence_refs"]]
    errors = hypothesis_errors(hypotheses,
                               evidence_ids=evidence_ids)
    excluded = list(dispatch.get("excluded_hypotheses") or [])
    for i, text in enumerate(newly_excluded):
        _check_str(errors, f"newly_excluded[{i}]", text,
                   max_chars=MAX_HYPOTHESIS_CHARS)
    if len(newly_excluded) > MAX_HYPOTHESES:
        _err(errors, "newly_excluded", "too_many",
             f"exceeds {MAX_HYPOTHESES} entries")
    if errors:
        raise DebugError(errors)
    checked_hypotheses = []
    repeats = 0
    for item in hypotheses:
        repeat = is_excluded_repeat(item["statement"], excluded)
        repeats += 1 if repeat else 0
        entry = {"statement": item["statement"],
                 "evidence_ids": list(item["evidence_ids"]),
                 "repeat_of_excluded": repeat}
        if item.get("citation") is not None:
            entry["citation"] = item["citation"]
        if item.get("suggested_action") is not None:
            entry["suggested_action"] = item["suggested_action"]
        checked_hypotheses.append(entry)
    claim = run_claim_checks(checked_hypotheses,
                             checker=claim_checker,
                             chunk_store=chunk_store)
    for entry, result in zip(checked_hypotheses,
                             claim["results"]):
        entry["claim_check"] = {
            "status": result["status"], "ok": result["ok"],
            "claim_unverified": result["claim_unverified"],
            "warnings": result["warnings"]}
    if not conclusion:
        rate = claim["pass_rate"]
        conclusion = (
            f"debug {dispatch['failure_class']}: "
            f"{len(checked_hypotheses)} hypothesis(es), "
            f"{repeats} repeat(s) of excluded, claim_check "
            f"ok {claim['ok']}/{claim['checked']} checked"
            + (f" (pass_rate {rate:.2f})" if rate is not None
               else " (pass_rate unmeasured)")
            + "; no verdict")
    open_items = [
        f"repeat of excluded: {entry['statement']}"[:200]
        for entry in checked_hypotheses
        if entry["repeat_of_excluded"]]
    open_items += [
        f"claim {entry['claim_check']['status']}: "
        f"{entry['statement']}"[:200]
        for entry in checked_hypotheses
        if entry["claim_check"]["status"] != "ok"]
    receipt = make_receipt(
        task_id=envelope["task_id"], attempt=envelope["attempt"],
        execution_status=execution_status, conclusion=conclusion,
        exit_reason=exit_reason, retryable=retryable,
        artifacts=(), verdict_refs=(), failure_class=None,
        open_items=open_items[:8], metering=metering)
    return {"receipt": receipt,
            "hypotheses": checked_hypotheses,
            "newly_excluded": list(newly_excluded),
            "repeat_count": repeats,
            "claim_check": {key: claim[key] for key in
                            ("checked", "ok", "warning",
                             "unchecked", "pass_rate")}}


def record_debug_outcome(ledger: Any, dispatch: Mapping[str, Any],
                         bundle: Mapping[str, Any], *,
                         actor_kind: str = "subagent",
                         actor_id: str = "debug-agent",
                         at: str | None = None,
                         ) -> dict[str, Any]:
    """Write a debug outcome back to the M1 case ledger.

    Evidence appends only: dispatched evidence ids are
    referenced on the case, newly excluded hypotheses join the
    excluded list (so the next dispatch does not re-explore
    them), and the investigation is recorded as an attempted
    action. Repeat hypotheses are not re-excluded (already
    there) and nothing here closes the case.
    """
    case_id = dispatch["case_id"]
    for ref in dispatch["evidence_refs"]:
        ledger.add_evidence(case_id, ref["evidence_id"],
                            actor_kind=actor_kind,
                            actor_id=actor_id, at=at)
    case = ledger.get_case(case_id)
    already = {normalize_hypothesis(text)
               for text in case["excluded_hypotheses"]}
    recorded_excluded = []
    for text in bundle.get("newly_excluded") or []:
        if normalize_hypothesis(text) in already:
            continue
        ledger.exclude_hypothesis(case_id, text,
                                  actor_kind=actor_kind,
                                  actor_id=actor_id, at=at)
        recorded_excluded.append(text)
    claim = bundle.get("claim_check") or {}
    action = (
        f"debug dispatch {dispatch['envelope']['task_id']}: "
        f"{len(bundle.get('hypotheses') or [])} hypothesis(es), "
        f"{bundle.get('repeat_count', 0)} repeat(s), "
        f"claim_check ok {claim.get('ok', 0)}/"
        f"{claim.get('checked', 0)}")[:200]
    ledger.record_attempt(case_id, action,
                          actor_kind=actor_kind,
                          actor_id=actor_id, at=at)
    return {"case": ledger.get_case(case_id),
            "recorded_excluded": recorded_excluded,
            "attempted_action": action}
