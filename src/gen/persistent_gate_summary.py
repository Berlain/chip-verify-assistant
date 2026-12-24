"""Persistent-session A2a: gate-return summarization + next_actions.

O-2 from the persistent-session plan. A0 decomposition measured
gen_gate results at ~8.2% of non-thinking main-session content
(4 calls, 25,831 chars) -- smaller than polling, so this is the
second single-item constraint, behind its own independent switch
(mode off/observe/enforce), never stacked with A1/A2b in the
ablation arms.

Enforce mode returns a bounded summary instead of the full gate
record: verdict status, failure class, route, allowed globs,
stage name/status list, evidence references, and structured
next_actions the main session may deviate from (deviation is
recorded, plan section 5 adoption rate). Non-truncatable by
plan rule: the first error verbatim, baseline ERROR lines
verbatim, interface diffs carried in the first error, and the
signature. Everything omitted is declared in truncated_fields
and the full record stays retrievable by detail_ref (content
hash) through DetailStore, section by section, with fetches
counted -- the fetch-round increment is part of A2a acceptance
(preregistration: return-token reduction >=50% and fetch
increment <=1 per gate call, convergence not worse).

Observe mode returns the full record unchanged plus the
would-be summary metrics, for metering only; it is not
model-facing (it would grow the return). Off is identity.

Deterministic, zero model cost. Verdict ownership unchanged:
the summary carries the gate's verdict, never re-judges it;
counts_as_pass and signature pass through verbatim.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Mapping

MODES = ("off", "observe", "enforce")
SUMMARY_VERSION = 1

# route -> (action, description). Derived from loop.FAILURE_CLASSES
# routes; unknown routes fall back to a generic repair dispatch so
# a new failure class never yields an empty next_actions.
_ROUTE_ACTIONS = {
    "pass": ("finish_or_register",
             "gate passed; register artifacts or finish the task"),
    "inner": ("dispatch_repairer",
              "dispatch repairer with first_error verbatim and "
              "allowed_globs, then re-run gen_gate"),
    "inner_or_tb_repair": ("dispatch_repairer",
                           "dispatch repairer (or tb_repair if the "
                           "defect is in the TB) with first_error "
                           "verbatim, then re-run gen_gate"),
    "tb_repair": ("dispatch_tb_repair",
                  "dispatch tb_repair with first_error verbatim and "
                  "allowed_globs; do not modify RTL semantics to "
                  "hide TB defects, then re-run gen_gate"),
    "retry_or_stop": ("retry_once_or_stop",
                      "tool fault, not a verdict: retry the gate "
                      "once; if it repeats, stop and report"),
    "runtime": ("stop_and_report",
                "runtime budget/timeout: stop this round and report; "
                "do not treat as a design verdict"),
    "stop_spec": ("stop_escalate_human",
                  "spec defect is terminal: stop and escalate"),
    "stop_safety": ("stop_escalate_human",
                    "safety class is terminal: stop and escalate"),
}


class GateSummaryError(Exception):
    pass


def _check_mode(mode: str) -> str:
    if mode not in MODES:
        raise GateSummaryError(
            f"unknown gate-summary mode {mode!r}, expected {MODES}")
    return mode


def _canonical(record: Mapping[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, sort_keys=True,
                      default=str)


def detail_ref(record: Mapping[str, Any]) -> str:
    digest = hashlib.sha256(_canonical(record).encode()).hexdigest()
    return f"gate_{digest[:16]}"


def _first_bad_stage(record: Mapping[str, Any]) -> Mapping[str, Any] | None:
    for stage in record.get("stages") or []:
        if stage.get("status") in ("fail", "error"):
            return stage
    return None


def _baseline_errors(record: Mapping[str, Any]) -> list[str]:
    """Baseline ERROR lines verbatim, wherever the sim stage put
    them. Non-truncatable (gold_false_positive evidence)."""
    found: list[str] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, Mapping):
            for key, value in obj.items():
                if key == "baseline_errors" and isinstance(
                        value, (list, tuple)):
                    found.extend(str(v) for v in value)
                else:
                    walk(value)
        elif isinstance(obj, (list, tuple)):
            for value in obj:
                walk(value)

    walk(record.get("stages") or [])
    if not found:
        # Fall back to ERROR lines inside stage details.
        for stage in record.get("stages") or []:
            for line in str(stage.get("detail") or "").splitlines():
                if re.search(r"\bERROR\b", line):
                    found.append(line)
    return found


def next_actions(record: Mapping[str, Any]) -> list[dict]:
    status = record.get("status")
    classification = record.get("classification") or {}
    primary = classification.get("primary") or {}
    if status == "pass":
        route = "pass"
    elif status == "static_pass":
        return [{
            "action": "run_verdict_gate",
            "route": "static_pass",
            "description": "static gate only, not a pass: re-run "
                           "gen_gate with verdict_source and "
                           "verdict_tb_id",
            "allowed_globs": [],
            "evidence_id": None,
            "deviation_allowed": True,
        }]
    else:
        route = classification.get("route") or "inner"
    action, description = _ROUTE_ACTIONS.get(
        route, ("dispatch_repairer",
                "dispatch repairer with first_error verbatim, "
                "then re-run gen_gate"))
    evidence = primary.get("evidence") or {}
    return [{
        "action": action,
        "route": route,
        "description": description,
        "allowed_globs": list(classification.get("allowed_globs")
                              or []),
        "evidence_id": evidence.get("evidence_id"),
        "failure_class": primary.get("failure_class"),
        "deviation_allowed": True,
    }]


def summarize_gate(record: Mapping[str, Any]) -> dict:
    """Bounded summary of one gate record. Pure function."""
    if not isinstance(record, Mapping) or "status" not in record:
        raise GateSummaryError("gate record must be a mapping "
                               "with a status")
    classification = record.get("classification") or {}
    primary = classification.get("primary") or {}
    evidence = primary.get("evidence") or {}
    bad = _first_bad_stage(record)
    stages = [{"stage": s.get("stage"), "status": s.get("status")}
              for s in record.get("stages") or []]
    truncated = []
    if any(s.get("detail") for s in record.get("stages") or []):
        truncated.append("stage_details_except_first_error")
    if any(s.get("data") for s in record.get("stages") or []):
        truncated.append("stage_data")
    diags = classification.get("all_diagnostics") or []
    if len(diags) > 1:
        truncated.append("diagnostics_beyond_primary")
    return {
        "summary_version": SUMMARY_VERSION,
        "summarized": True,
        "spec_id": record.get("spec_id"),
        "module": record.get("module"),
        "status": record.get("status"),
        "counts_as_pass": bool(record.get("counts_as_pass")),
        "signature": record.get("signature"),
        "stages": stages,
        "primary": ({
            "failure_class": primary.get("failure_class"),
            "stage": primary.get("stage"),
            "route": classification.get("route"),
            "terminal": bool(classification.get("terminal")),
            "allowed_globs": list(
                classification.get("allowed_globs") or []),
            "evidence_id": evidence.get("evidence_id"),
            "evidence_truncated": bool(evidence.get("truncated")),
        } if primary else None),
        # Non-truncatable fields, verbatim.
        "first_error": (str(bad.get("detail") or "")
                        if bad else None),
        "first_error_stage": bad.get("stage") if bad else None,
        "baseline_errors": _baseline_errors(record),
        "diagnostics_count": len(diags),
        "next_actions": next_actions(record),
        "detail_ref": detail_ref(record),
        "truncated_fields": truncated,
    }


def apply_gate_summary(record: Mapping[str, Any],
                       mode: str = "observe") -> dict:
    """Mode dispatch. Enforce -> summary only. Observe -> full
    record plus would-be metrics (metering, not model-facing).
    Off -> record unchanged."""
    _check_mode(mode)
    if mode == "off":
        return {"mode": mode, "record": dict(record)}
    summary = summarize_gate(record)
    full_chars = len(_canonical(record))
    summary_chars = len(_canonical(summary))
    metrics = {
        "full_chars": full_chars,
        "summary_chars": summary_chars,
        "reduction": (round(1 - summary_chars / full_chars, 4)
                      if full_chars else None),
    }
    if mode == "enforce":
        return {"mode": mode, "summary": summary, **metrics}
    return {"mode": mode, "record": dict(record),
            "would_be_summary": summary, **metrics}


class DetailStore:
    """Full gate records by detail_ref; section fetch counts as
    one fetch round against A2a acceptance."""

    def __init__(self) -> None:
        self._records: dict[str, dict] = {}
        self.fetches = 0
        self.fetch_chars = 0

    def put(self, record: Mapping[str, Any]) -> str:
        ref = detail_ref(record)
        self._records[ref] = dict(record)
        return ref

    def fetch(self, ref: str, section: str | None = None) -> Any:
        record = self._records.get(ref)
        if record is None:
            raise GateSummaryError(f"unknown detail_ref {ref!r}")
        self.fetches += 1
        if section is None:
            out: Any = record
        else:
            stages = [s for s in record.get("stages") or []
                      if s.get("stage") == section]
            if not stages:
                raise GateSummaryError(
                    f"no stage {section!r} in {ref}")
            out = stages[0]
        self.fetch_chars += len(_canonical(out))
        return out


class GateSummaryMeter:
    """Plan section 5 metrics for O-2: return-size reduction,
    fetch rounds per gate call, next_actions adoption rate."""

    def __init__(self, mode: str = "observe") -> None:
        self.mode = _check_mode(mode)
        self.store = DetailStore()
        self.gate_calls = 0
        self.full_chars = 0
        self.returned_chars = 0
        self.actions_offered = 0
        self.actions_adopted = 0
        self.actions_deviated = 0

    def process(self, record: Mapping[str, Any]) -> dict:
        out = apply_gate_summary(record, self.mode)
        self.store.put(record)
        self.gate_calls += 1
        self.full_chars += len(_canonical(record))
        if self.mode == "enforce":
            self.returned_chars += out["summary_chars"]
            self.actions_offered += len(
                out["summary"]["next_actions"])
        else:
            self.returned_chars += len(_canonical(record))
        return out

    def note_next_action(self, adopted: bool) -> None:
        if adopted:
            self.actions_adopted += 1
        else:
            self.actions_deviated += 1

    def summary(self) -> dict:
        decided = self.actions_adopted + self.actions_deviated
        return {
            "mode": self.mode,
            "gate_calls": self.gate_calls,
            "full_chars": self.full_chars,
            "returned_chars": self.returned_chars,
            "reduction": (round(1 - self.returned_chars
                                / self.full_chars, 4)
                          if self.full_chars else None),
            "detail_fetches": self.store.fetches,
            "fetches_per_gate_call": (
                round(self.store.fetches / self.gate_calls, 4)
                if self.gate_calls else None),
            "next_actions_offered": self.actions_offered,
            "next_actions_adoption_rate": (
                round(self.actions_adopted / decided, 4)
                if decided else None),
            "next_actions_deviations": self.actions_deviated,
        }
