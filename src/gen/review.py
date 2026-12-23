"""Multi-agent orchestration M2: review agent advisory wiring.

Deterministic only (pure stdlib, no model calls), same discipline
as envelope.py (M0) / case_ledger.py (M1): versioned records,
structured errors, unknown-field / absolute-path rejection, field
caps (rejected, never silently truncated).

Design section 3 + M2 acceptance (section 9): the review agent is
advisory only --

- dispatched only after the gate passes or when diagnosis is
  ambiguous, with a bounded file scope (never "read all RTL") and
  a checklist subset selected deterministically by failure class;
- findings must carry file/line evidence inside the dispatched
  scope and reference a checklist item from the dispatched subset;
- no score, no PASS/FAIL, no verdict: a review receipt carries no
  verdict_refs and no failure_class, so it cannot participate in
  the success verdict by construction. The deterministic gate
  stays the sole verdict owner (verdict口径 unchanged);
- wall-clock increment is measurable: review metering rides the
  receipt, and wall_clock_increment() reports the review step's
  wall time against a declared baseline.

Findings that contradict a gate verdict are not verdicts either:
file_review_disagreements() routes major findings into the M1
case-ledger triage queue, where models cannot dispose of their
own disagreements.

M2 scope only: no debug agent / TraceWeave wiring (M3), no
concurrency tokens or queue priority enforcement (M4; review is
declared lowest priority in the design, metering already records
queue_wait_s). Checklist items are the anti-pattern subset
relevant to the known failure classes (borrowed pattern from
rtl-agent-team code-quality-reviewer, scoring/verdict dropped).
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence

from .envelope import (make_envelope, make_receipt,
                       validate_envelope)
from .loop import FAILURE_CLASSES

SCHEMA_VERSION = 1
REVIEW_TRIGGERS = ("gate_passed", "ambiguous_diagnosis")
# Severity is a triage hint for humans, never a score and never a
# gate input.
FINDING_SEVERITIES = ("info", "minor", "major")
REVIEW_TIER = "locate"          # design section 3: locate 64K
# Bounded scope: review reads a declared file list, not the tree.
MAX_REVIEW_SCOPE_FILES = 8
MAX_FINDINGS = 32
MAX_EVIDENCE_CHARS = 500
MAX_SUGGESTION_CHARS = 300
MAX_ID_CHARS = 128

# Checklist subset per failure-class parent (loop.FAILURE_CLASSES
# parents). "general" applies to the gate_passed trigger, where
# there is no failure class: post-gate advisory review only.
# Item ids are stable; findings must reference a dispatched id.
CHECKLISTS: dict[str, tuple[tuple[str, str], ...]] = {
    "general": (
        ("gen-magic-number",
         "magic numbers without a named parameter/localparam"),
        ("gen-deep-nesting",
         "deeply nested always/if/case that hides a missing "
         "default or else branch"),
        ("gen-oversized-module",
         "module doing several unrelated jobs; split candidate"),
        ("gen-duplicated-logic",
         "duplicated logic across modules that can drift apart"),
        ("gen-cross-module-consistency",
         "inconsistent naming/width/reset convention across the "
         "scoped modules"),
    ),
    "whitelist": (
        ("wl-path-scope",
         "artifact written outside the declared gen/<spec> tree"),
        ("wl-undeclared-file",
         "extra file not covered by the spec artifact list"),
    ),
    "scan": (
        ("scan-denied-construct",
         "construct outside the declared simulator subset "
         "(concurrent assertion, break, struct, nested queue, "
         "array default init, task return)"),
        ("scan-reserved-word",
         "reserved word used as an identifier"),
        ("scan-sva-instantiation",
         "TB instantiating the SVA file (file-set contract)"),
    ),
    "interface": (
        ("if-port-name",
         "port name differs from the spec interface table"),
        ("if-direction-width",
         "port direction or width differs from the spec table; "
         "semantic mismatch is not auto-repairable"),
        ("if-missing-extra-port",
         "missing or extra port versus the spec table"),
    ),
    "lint": (
        ("lint-width-truncation",
         "implicit width truncation/extension on assignment or "
         "port connection"),
        ("lint-waiver-attempt",
         "lint waiver or suppression instead of a fix; silent "
         "waiver is forbidden"),
        ("lint-format-only",
         "format-only churn masking a semantic change"),
    ),
    "synth": (
        ("synth-non-synthesizable",
         "non-synthesizable construct in RTL (delay, initial "
         "block state, unbounded loop)"),
        ("synth-latch",
         "inferred latch from an incomplete combinational "
         "assignment"),
        ("synth-multi-driver",
         "signal driven from more than one always block"),
    ),
    "behavior": (
        ("beh-spec-corner",
         "spec corner case (reset, overflow, backpressure, "
         "empty/full) with no handling branch"),
        ("beh-off-by-one",
         "counter/pointer boundary off by one versus the spec"),
        ("beh-blocking-assignment",
         "blocking assignment in sequential logic creating a "
         "race"),
    ),
    "tb_quality": (
        ("tb-hand-computed-expectation",
         "directed expectation hand-computed without deriving "
         "it from the reference model / cycle count"),
        ("tb-reference-divergence",
         "reference model and directed expectation can diverge "
         "on a corner the TB does not pin down"),
        ("tb-weak-stimulus",
         "stimulus that cannot distinguish the mutants it "
         "claims to kill (no corner/negative checks)"),
        ("tb-unseeded-random",
         "random stimulus without a fixed, simulator-accepted "
         "seed"),
    ),
}
# Parents where an advisory review adds nothing deterministic
# handling does not already own: tool/runtime faults are
# retry_or_stop, spec/safety are terminal.
REVIEW_EXCLUDED_PARENTS = ("tool", "runtime", "spec", "safety")


class ReviewError(ValueError):
    """Review dispatch/finding rejection, envelope-style.

    ``errors`` is a list of {"field", "code", "message"} dicts.
    """

    def __init__(self, errors: Sequence[Mapping[str, str]]):
        self.errors = [dict(e) for e in errors]
        super().__init__("; ".join(
            f"{e['field']}: {e['message']}" for e in self.errors))


def _err(errors: list, field: str, code: str, message: str) -> None:
    errors.append({"field": field, "code": code, "message": message})


def _fail(field: str, code: str, message: str):
    raise ReviewError([{"field": field, "code": code,
                        "message": message}])


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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


def checklist_for(trigger: str,
                  failure_class: str | None = None,
                  ) -> list[dict[str, str]]:
    """Deterministic checklist subset for a review dispatch.

    gate_passed -> general subset (failure_class must be None:
    the gate passed, there is no failure to review against).
    ambiguous_diagnosis -> the failure class parent's subset;
    terminal and tool/runtime classes are rejected -- advisory
    review never reopens a terminal verdict and adds nothing to
    deterministic retry_or_stop handling.
    """
    if trigger not in REVIEW_TRIGGERS:
        _fail("trigger", "enum",
              f"must be one of {REVIEW_TRIGGERS}")
    if trigger == "gate_passed":
        if failure_class is not None:
            _fail("failure_class", "unexpected",
                  "gate_passed review has no failure class; use "
                  "ambiguous_diagnosis to review a failure")
        items = CHECKLISTS["general"]
    else:
        if failure_class not in FAILURE_CLASSES:
            _fail("failure_class", "enum",
                  "ambiguous_diagnosis review requires a "
                  "canonical failure class "
                  "(loop.FAILURE_CLASSES)")
        parent, _route, _globs, terminal = \
            FAILURE_CLASSES[failure_class]
        if terminal or parent in REVIEW_EXCLUDED_PARENTS:
            _fail("failure_class", "not_reviewable",
                  f"{failure_class} is terminal/deterministic; "
                  "advisory review must not reopen it")
        items = CHECKLISTS[parent]
    return [{"id": item_id, "text": text}
            for item_id, text in items]


def _scope_errors(scope: Any) -> tuple[list[dict], list[str]]:
    errors: list[dict] = []
    if not isinstance(scope, (list, tuple)) or not scope:
        _err(errors, "scope", "missing",
             "review scope must declare at least one file "
             "(bounded scope, never the whole tree)")
        return errors, []
    if len(scope) > MAX_REVIEW_SCOPE_FILES:
        _err(errors, "scope", "too_many",
             f"exceeds {MAX_REVIEW_SCOPE_FILES} files "
             f"(got {len(scope)}); narrow the scope instead of "
             "reviewing everything")
    paths: list[str] = []
    for i, item in enumerate(scope[:MAX_REVIEW_SCOPE_FILES]):
        path = _check_relative_path(errors, f"scope[{i}]", item)
        if path is not None:
            if path in paths:
                _err(errors, f"scope[{i}]", "duplicate",
                     "scope file declared twice")
            else:
                paths.append(path)
    return errors, paths


def review_prompt(*, trigger: str, scope: Sequence[str],
                  checklist: Sequence[Mapping[str, str]],
                  failure_class: str | None = None,
                  detail: str = "") -> str:
    """Advisory review prompt (orchestration-layer text).

    The prompt forbids the verdict vocabulary outright: no score,
    no PASS/FAIL, no edits, no waiver. Findings are evidence for
    humans and the triage queue, not gate input.
    """
    lines = [
        "Advisory code review. You do not own any verdict: do "
        "not output a score, PASS, or FAIL, do not edit files, "
        "and do not propose waivers. The deterministic gate "
        "verdict stands whatever you report.",
        f"Trigger: {trigger}"
        + (f" (failure class {failure_class})"
           if failure_class else ""),
        "Review only these files, nothing else:",
    ]
    lines += [f"- {path}" for path in scope]
    lines.append("Check only these checklist items:")
    lines += [f"- [{item['id']}] {item['text']}"
              for item in checklist]
    if detail:
        lines.append(f"Context: {detail}")
    lines.append(
        "Report findings as a list; each finding must carry "
        "checklist_id (from the list above), severity "
        "(info|minor|major), file (one of the scoped files), "
        "line (1-based), and evidence quoting or describing the "
        "code at that line. A finding without file/line evidence "
        "is rejected. Report nothing outside the scope or the "
        "checklist; an empty findings list is a valid result.")
    return "\n".join(lines)


def review_dispatch(*, task_id: str, trigger: str,
                    scope: Sequence[str],
                    failure_class: str | None = None,
                    attempt: int = 1,
                    case_id: str | None = None,
                    parent_task_id: str | None = None,
                    lease_id: str | None = None,
                    data_class: str = "local_only",
                    spec_refs: Sequence[str] = (),
                    evidence_ref: str | None = None,
                    detail: str = "",
                    executor_class: str = "local",
                    ) -> dict[str, Any]:
    """Envelope + prompt + checklist for one advisory review.

    The envelope is role=review at the locate tier with an empty
    write_scope (read-only by construction) and the scoped files
    as artifact_refs; data_class dispatch guard applies as in M0.
    """
    checklist = checklist_for(trigger, failure_class)
    errors, paths = _scope_errors(scope)
    if errors:
        raise ReviewError(errors)
    envelope = make_envelope(
        task_id=task_id, role="review",
        goal=f"advisory review ({trigger}) of "
             f"{len(paths)} scoped file(s); findings only, "
             "no verdict",
        attempt=attempt, parent_task_id=parent_task_id,
        lease_id=lease_id, case_id=case_id,
        data_class=data_class, write_scope=[],
        spec_refs=spec_refs, artifact_refs=paths,
        evidence_ref=evidence_ref, tier=REVIEW_TIER,
        max_rounds=1, executor_class=executor_class)
    return {
        "envelope": envelope,
        "prompt": review_prompt(
            trigger=trigger, scope=paths, checklist=checklist,
            failure_class=failure_class, detail=detail),
        "trigger": trigger,
        "failure_class": failure_class,
        "scope": paths,
        "checklist": checklist,
    }


_FINDING_FIELDS = {"checklist_id", "severity", "file", "line",
                   "evidence", "suggestion"}
# Verdict vocabulary is rejected by name, not just as an unknown
# field, so the rejection reason is unambiguous in audit.
_FORBIDDEN_FINDING_FIELDS = {"verdict", "score", "pass_fail",
                             "passed", "gate"}


def finding_errors(findings: Any, *, scope: Sequence[str],
                   checklist_ids: Sequence[str]) -> list[dict]:
    """All schema errors for a findings list ([] == valid).

    A finding is evidence, not a verdict: it must cite a scoped
    file at a concrete line and a dispatched checklist item, and
    it must not carry score/verdict fields.
    """
    errors: list[dict] = []
    if not isinstance(findings, (list, tuple)):
        _err(errors, "findings", "type", "must be a list")
        return errors
    if len(findings) > MAX_FINDINGS:
        _err(errors, "findings", "too_many",
             f"exceeds {MAX_FINDINGS} findings "
             f"(got {len(findings)})")
    scope_set = set(scope)
    checklist_set = set(checklist_ids)
    for i, item in enumerate(findings[:MAX_FINDINGS]):
        field = f"findings[{i}]"
        if not isinstance(item, Mapping):
            _err(errors, field, "type", "must be an object")
            continue
        for key in item:
            if key in _FORBIDDEN_FINDING_FIELDS:
                _err(errors, f"{field}.{key}", "verdict_field",
                     "advisory findings must not carry a score "
                     "or verdict; the gate owns the verdict")
            elif key not in _FINDING_FIELDS:
                _err(errors, f"{field}.{key}", "unknown_field",
                     "field is not in schema_version 1")
        checklist_id = _check_str(
            errors, f"{field}.checklist_id",
            item.get("checklist_id"), max_chars=MAX_ID_CHARS)
        if checklist_id is not None \
                and checklist_id not in checklist_set:
            _err(errors, f"{field}.checklist_id",
                 "not_dispatched",
                 "checklist_id was not in the dispatched subset")
        if item.get("severity") not in FINDING_SEVERITIES:
            _err(errors, f"{field}.severity", "enum",
                 f"must be one of {FINDING_SEVERITIES}")
        path = _check_relative_path(errors, f"{field}.file",
                                    item.get("file"))
        if path is not None and path not in scope_set:
            _err(errors, f"{field}.file", "out_of_scope",
                 "finding file is outside the dispatched scope")
        line = item.get("line")
        if not _is_int(line) or line < 1:
            _err(errors, f"{field}.line", "range",
                 "must be an int >= 1 (file/line evidence is "
                 "mandatory)")
        _check_str(errors, f"{field}.evidence",
                   item.get("evidence"),
                   max_chars=MAX_EVIDENCE_CHARS)
        if item.get("suggestion") is not None:
            _check_str(errors, f"{field}.suggestion",
                       item["suggestion"],
                       max_chars=MAX_SUGGESTION_CHARS)
    return errors


def validate_findings(findings: Sequence[Mapping[str, Any]], *,
                      scope: Sequence[str],
                      checklist_ids: Sequence[str],
                      ) -> list[dict[str, Any]]:
    """Normalized findings, or ReviewError with all errors."""
    errors = finding_errors(findings, scope=scope,
                            checklist_ids=checklist_ids)
    if errors:
        raise ReviewError(errors)
    out = []
    for item in findings:
        entry = {
            "checklist_id": item["checklist_id"],
            "severity": item["severity"],
            "file": item["file"],
            "line": item["line"],
            "evidence": item["evidence"],
        }
        if item.get("suggestion") is not None:
            entry["suggestion"] = item["suggestion"]
        out.append(entry)
    return out


def review_receipt(dispatch: Mapping[str, Any], *,
                   findings: Sequence[Mapping[str, Any]],
                   execution_status: str = "done",
                   conclusion: str = "",
                   exit_reason: str = "",
                   retryable: bool = False,
                   metering: Mapping[str, Any] | None = None,
                   ) -> dict[str, Any]:
    """Receipt + validated findings for a review dispatch.

    By construction the receipt carries no verdict_refs and no
    failure_class: an advisory review cannot enter the success
    verdict, close a case, or reclassify a failure. Metering
    (wall_clock_s / queue_wait_s / peak_context) rides the
    receipt so the wall-clock increment is measurable.
    """
    envelope = validate_envelope(dispatch["envelope"])
    if envelope["role"] != "review":
        _fail("envelope.role", "enum",
              "review_receipt requires a review dispatch")
    if envelope["write_scope"]:
        _fail("envelope.write_scope", "not_empty",
              "review is read-only; write_scope must be empty")
    checked = validate_findings(
        findings, scope=dispatch["scope"],
        checklist_ids=[item["id"]
                       for item in dispatch["checklist"]])
    counts = {severity: 0 for severity in FINDING_SEVERITIES}
    for finding in checked:
        counts[finding["severity"]] += 1
    if not conclusion:
        conclusion = (
            f"advisory review: {len(checked)} finding(s) "
            f"(major {counts['major']}, minor {counts['minor']}, "
            f"info {counts['info']}); no verdict")
    receipt = make_receipt(
        task_id=envelope["task_id"], attempt=envelope["attempt"],
        execution_status=execution_status, conclusion=conclusion,
        exit_reason=exit_reason, retryable=retryable,
        artifacts=(), verdict_refs=(), failure_class=None,
        # Derived pointer list only (full findings ride beside
        # the receipt); bounded to the receipt open-item caps.
        open_items=[f"{f['file']}:{f['line']} "
                    f"[{f['checklist_id']}]"[:200]
                    for f in checked
                    if f["severity"] == "major"][:8],
        metering=metering)
    return {"receipt": receipt, "findings": checked,
            "advisory": True, "finding_counts": counts}


def wall_clock_increment(metering: Mapping[str, Any], *,
                         baseline_wall_s: float | None = None,
                         ) -> dict[str, Any]:
    """Measurable wall-clock increment of one review step.

    ``baseline_wall_s`` is the declared comparison basis (e.g.
    the same question's gate-chain wall time without review);
    without it only the absolute review wall time is reported --
    an increment ratio is never invented from no baseline.
    """
    wall = metering.get("wall_clock_s", 0)
    if not isinstance(wall, (int, float)) \
            or isinstance(wall, bool) or wall < 0:
        _fail("metering.wall_clock_s", "range",
              "must be a number >= 0")
    out: dict[str, Any] = {
        "review_wall_s": wall,
        "queue_wait_s": metering.get("queue_wait_s", 0),
        "baseline_wall_s": baseline_wall_s,
        "increment_s": wall,
        "increment_ratio": None,
    }
    if baseline_wall_s is not None:
        if not isinstance(baseline_wall_s, (int, float)) \
                or isinstance(baseline_wall_s, bool) \
                or baseline_wall_s <= 0:
            _fail("baseline_wall_s", "range",
                  "must be a positive number when declared")
        out["increment_ratio"] = wall / baseline_wall_s
    return out


def file_review_disagreements(ledger: Any, case_id: str,
                              findings: Sequence[Mapping[str, Any]],
                              *, verdict_ref: str,
                              actor_kind: str = "subagent",
                              actor_id: str = "review-agent",
                              at: str | None = None,
                              ) -> list[dict[str, Any]]:
    """Route major findings into the M1 triage queue.

    Only major findings against a declared gate verdict_ref are
    disagreements; minor/info findings stay advisory evidence.
    The gate verdict stands; triage disposition is human /
    orchestration only (case_ledger enforces it).
    """
    entries = []
    for finding in findings:
        if finding.get("severity") != "major":
            continue
        advisory = (
            f"[{finding['checklist_id']}] "
            f"{finding['file']}:{finding['line']} "
            f"{finding['evidence']}")
        entries.append(ledger.record_advisory_disagreement(
            case_id, advisory[:500], verdict_ref,
            actor_kind=actor_kind, actor_id=actor_id, at=at))
    return entries
