"""Multi-agent orchestration M1: failure case ledger.

Deterministic only (pure stdlib, no model calls), same discipline
as envelope.py (M0): versioned schema validation, structured
errors, unknown-field / absolute-path rejection, field caps
(rejected, never silently truncated).

Design section 7 + M1 acceptance (section 9): a failure case
stays open until one of two closure paths is taken --

- ``resolved_by_gate``: only a deterministic gate / orchestration
  actor, and only with non-empty verdict_refs (gate verdict
  references; the ledger references verdicts, it never mints
  them, so verdict ownership /口径 is unchanged);
- ``waived_by_human``: only a human actor, and only with a
  complete waiver record (approver, reason, scope, and an expiry
  or a re-verification condition).

Model / sub-agent actors may append evidence (attempts, excluded
hypotheses, receipts, advisory disagreements) but can never
close a case, initiate a waiver, or change a verdict-item owner;
those attempts are rejected deterministically (negative tests in
tests/test_gen_case_ledger.py). Owner changes are human-only and
append-only audited. Advisory-vs-verdict disagreements go to a
triage queue with disposition status and an escalation flag;
models cannot dispose of their own disagreements.

Retention rule mechanized (M0 budget measurement conclusion):
per case only the latest receipt is kept, the main-session view
shows only its bounded envelope.receipt_summary projection, and
resolved/waived cases sink out of the active view. The 32K
main-session figure stays measure-only: budget_metering()
reports active-case count and summary-token estimates and never
rejects or truncates on that basis.

Persistence is a single JSON document (schema_version=1) with
full load-time validation, so a restarted process recovers from
the ledger alone, not from conversation memory. The same
failure signature repeating across distinct open cases yields an
orchestration-defect signal (fix the wiring before dispatching
more model repair rounds).
"""
from __future__ import annotations

import copy
import json
import os
import re
from typing import Any, Mapping, Sequence

from .envelope import (estimate_tokens_chars4, receipt_errors,
                       receipt_summary, render_receipt_summary,
                       validate_receipt)
from .loop import FAILURE_CLASSES

SCHEMA_VERSION = 1
CASE_STATUSES = ("open", "resolved_by_gate", "waived_by_human")
ACTOR_KINDS = ("human", "model", "subagent", "deterministic_gate",
               "orchestration")
MODEL_ACTOR_KINDS = ("model", "subagent")
# resolved_by_gate actors: the gate itself, or deterministic
# orchestration code recording a gate verdict. A human closing a
# case without a gate verdict is the waiver path, not this one.
RESOLVE_ACTOR_KINDS = ("deterministic_gate", "orchestration")
TRIAGE_STATUSES = ("pending", "acknowledged", "escalated",
                   "disposed")
TRIAGE_DISPOSITIONS = ("acknowledged", "escalated", "disposed")
AUDIT_ACTIONS = ("case_opened", "attempt_recorded",
                 "evidence_added", "hypothesis_excluded",
                 "receipt_attached", "owner_changed",
                 "resolved_by_gate", "waived_by_human",
                 "advisory_disagreement", "triage_escalated",
                 "triage_disposed")
DEFAULT_VERDICT_OWNER = "deterministic_gate"
# Measure-only main-session target (M0 conclusion): reported by
# budget_metering(), never enforced here.
MAIN_SESSION_TARGET_TOKENS = 32 * 1024
# Bounded active view: at most this many open-case summaries are
# projected into the main session at once; the rest are counted
# as truncated and reachable by case_id reference.
MAX_ACTIVE_SUMMARIES = 50
MAX_VIEW_LIMIT = 200

# Field caps: bounded by construction, oversize is rejected.
MAX_ID_CHARS = 128
MAX_REF_CHARS = 256
MAX_TEXT_CHARS = 200
MAX_DETAIL_CHARS = 700
MAX_REASON_CHARS = 500
MAX_EVIDENCE_REFS = 32
MAX_ATTEMPTED_ACTIONS = 64
MAX_EXCLUDED_HYPOTHESES = 32
MAX_VERDICT_ITEMS = 16
MAX_VERDICT_REFS = 16
MAX_AUDIT_ENTRIES = 10000
MAX_TRIAGE_ENTRIES = 10000
MAX_AT_CHARS = 64

_LOCAL_PATH_RE = re.compile(
    r"(?:^|[\s\"'(=])/(?:home|Users|tmp|var|etc|opt|root)/"
    r"|^[A-Za-z]:[\\/]")


class LedgerError(ValueError):
    """Ledger rejection with structured errors, envelope-style.

    ``errors`` is a list of {"field", "code", "message"} dicts.
    """

    def __init__(self, errors: Sequence[Mapping[str, str]]):
        self.errors = [dict(e) for e in errors]
        super().__init__("; ".join(
            f"{e['field']}: {e['message']}" for e in self.errors))


def _err(errors, field, code, message):
    errors.append({"field": field, "code": code,
                   "message": message})


def _fail(field, code, message):
    raise LedgerError([{"field": field, "code": code,
                        "message": message}])


def _is_int(value):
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
    if _LOCAL_PATH_RE.search(value):
        _err(errors, field, "local_path",
             "must not contain an absolute/local path")
        return None
    return value


def _check_ref(errors, field, value):
    """Evidence/verdict reference: relative only, no local paths."""
    text = _check_str(errors, field, value, max_chars=MAX_REF_CHARS)
    if text is None:
        return None
    parts = text.replace("\\", "/").split("/")
    if text.startswith(("/", "~")) or ".." in parts:
        _err(errors, field, "not_relative",
             "must be a relative reference without '..'")
        return None
    return text


def _check_str_list(errors, field, value, *, max_items,
                    max_chars=MAX_TEXT_CHARS, ref=False):
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        _err(errors, field, "type", "must be a list of strings")
        return []
    if len(value) > max_items:
        _err(errors, field, "too_many",
             f"exceeds {max_items} items (got {len(value)})")
    out = []
    for i, item in enumerate(value[:max_items]):
        if ref:
            checked = _check_ref(errors, f"{field}[{i}]", item)
        else:
            checked = _check_str(errors, f"{field}[{i}]", item,
                                 max_chars=max_chars)
        if checked is not None:
            out.append(checked)
    return out


def _check_unknown(errors, field, record, allowed):
    for key in record:
        if key not in allowed:
            _err(errors, f"{field}.{key}" if field else str(key),
                 "unknown_field", "field is not in schema_version 1")


def _check_actor(errors, actor_kind, actor_id):
    if actor_kind not in ACTOR_KINDS:
        _err(errors, "actor_kind", "enum",
             f"must be one of {ACTOR_KINDS}")
    _check_str(errors, "actor_id", actor_id, max_chars=MAX_ID_CHARS)


def _require_actor(actor_kind, actor_id):
    errors: list[dict] = []
    _check_actor(errors, actor_kind, actor_id)
    if errors:
        raise LedgerError(errors)


def _forbid_model_actor(actor_kind, action):
    if actor_kind in MODEL_ACTOR_KINDS:
        _fail("actor_kind", "actor_forbidden",
              f"{actor_kind} actor must not {action}; verdict "
              "ownership stays with the deterministic gate / human")


def _check_at(errors, field, value):
    if value is not None:
        _check_str(errors, field, value, max_chars=MAX_AT_CHARS)


# --- record validation (shared by construction and load) -------
_CASE_FIELDS = {
    "case_id", "failure_class", "signature", "evidence_refs",
    "attempted_actions", "excluded_hypotheses", "verdict_items",
    "status", "resolution", "waiver", "latest_receipt", "audit",
}
_VERDICT_ITEM_FIELDS = {"item", "owner"}
_RESOLUTION_FIELDS = {"verdict_refs", "actor_kind", "actor_id", "at"}
_WAIVER_FIELDS = {"approver", "reason", "scope", "expires_at",
                  "reverify_condition", "evidence_refs", "at"}
_AUDIT_FIELDS = {"seq", "action", "actor_kind", "actor_id",
                 "detail", "at"}
_TRIAGE_FIELDS = {
    "triage_id", "case_id", "advisory", "verdict_ref",
    "source_actor_kind", "source_actor_id", "status", "escalated",
    "disposition", "disposed_by_kind", "disposed_by_id", "at",
}
_LEDGER_FIELDS = {"schema_version", "cases", "triage",
                  "triage_seq"}


def _waiver_errors(waiver, field="waiver"):
    errors: list[dict] = []
    if not isinstance(waiver, Mapping):
        _err(errors, field, "type", "must be an object")
        return errors
    _check_unknown(errors, field, waiver, _WAIVER_FIELDS)
    _check_str(errors, f"{field}.approver", waiver.get("approver"),
               max_chars=MAX_ID_CHARS)
    _check_str(errors, f"{field}.reason", waiver.get("reason"),
               max_chars=MAX_REASON_CHARS)
    _check_str(errors, f"{field}.scope", waiver.get("scope"),
               max_chars=MAX_REASON_CHARS)
    expires = waiver.get("expires_at")
    reverify = waiver.get("reverify_condition")
    if expires is not None:
        _check_str(errors, f"{field}.expires_at", expires,
                   max_chars=MAX_AT_CHARS)
    if reverify is not None:
        _check_str(errors, f"{field}.reverify_condition", reverify,
                   max_chars=MAX_REASON_CHARS)
    if not (isinstance(expires, str) and expires.strip()) and not (
            isinstance(reverify, str) and reverify.strip()):
        _err(errors, field, "missing",
             "waiver must carry expires_at or reverify_condition")
    _check_str_list(errors, f"{field}.evidence_refs",
                    waiver.get("evidence_refs"),
                    max_items=MAX_EVIDENCE_REFS, ref=True)
    _check_at(errors, f"{field}.at", waiver.get("at"))
    return errors


def _normalize_waiver(waiver):
    return {
        "approver": waiver["approver"],
        "reason": waiver["reason"],
        "scope": waiver["scope"],
        "expires_at": waiver.get("expires_at"),
        "reverify_condition": waiver.get("reverify_condition"),
        "evidence_refs": list(waiver.get("evidence_refs") or []),
        "at": waiver.get("at"),
    }


def case_errors(case, field="case"):
    """All schema/consistency errors for one case record."""
    errors: list[dict] = []
    if not isinstance(case, Mapping):
        _err(errors, field, "type", "must be an object")
        return errors
    _check_unknown(errors, field, case, _CASE_FIELDS)
    _check_str(errors, f"{field}.case_id", case.get("case_id"),
               max_chars=MAX_ID_CHARS)
    if case.get("failure_class") not in FAILURE_CLASSES:
        _err(errors, f"{field}.failure_class", "enum",
             "must be a canonical failure class "
             "(loop.FAILURE_CLASSES)")
    if case.get("signature") is not None:
        _check_str(errors, f"{field}.signature",
                   case["signature"], max_chars=MAX_REF_CHARS)
    _check_str_list(errors, f"{field}.evidence_refs",
                    case.get("evidence_refs"),
                    max_items=MAX_EVIDENCE_REFS, ref=True)
    _check_str_list(errors, f"{field}.attempted_actions",
                    case.get("attempted_actions"),
                    max_items=MAX_ATTEMPTED_ACTIONS)
    _check_str_list(errors, f"{field}.excluded_hypotheses",
                    case.get("excluded_hypotheses"),
                    max_items=MAX_EXCLUDED_HYPOTHESES)
    items = case.get("verdict_items")
    if not isinstance(items, (list, tuple)) or not items:
        _err(errors, f"{field}.verdict_items", "missing",
             "at least one verdict item with a registered owner "
             "is required")
    else:
        if len(items) > MAX_VERDICT_ITEMS:
            _err(errors, f"{field}.verdict_items", "too_many",
                 f"exceeds {MAX_VERDICT_ITEMS} items")
        seen = set()
        for i, entry in enumerate(items[:MAX_VERDICT_ITEMS]):
            efield = f"{field}.verdict_items[{i}]"
            if not isinstance(entry, Mapping):
                _err(errors, efield, "type", "must be an object")
                continue
            _check_unknown(errors, efield, entry,
                           _VERDICT_ITEM_FIELDS)
            item = _check_str(errors, f"{efield}.item",
                              entry.get("item"),
                              max_chars=MAX_ID_CHARS)
            _check_str(errors, f"{efield}.owner",
                       entry.get("owner"), max_chars=MAX_ID_CHARS)
            if item is not None:
                if item in seen:
                    _err(errors, efield, "duplicate",
                         f"verdict item {item!r} registered twice")
                seen.add(item)
    status = case.get("status")
    if status not in CASE_STATUSES:
        _err(errors, f"{field}.status", "enum",
             f"must be one of {CASE_STATUSES}")
    resolution = case.get("resolution")
    waiver = case.get("waiver")
    if status == "open":
        if resolution is not None:
            _err(errors, f"{field}.resolution", "inconsistent",
                 "open case must not carry a resolution")
        if waiver is not None:
            _err(errors, f"{field}.waiver", "inconsistent",
                 "open case must not carry a waiver")
    elif status == "resolved_by_gate":
        if waiver is not None:
            _err(errors, f"{field}.waiver", "inconsistent",
                 "resolved_by_gate case must not carry a waiver")
        if not isinstance(resolution, Mapping):
            _err(errors, f"{field}.resolution", "missing",
                 "resolved_by_gate requires a resolution with "
                 "gate verdict_refs")
        else:
            rfield = f"{field}.resolution"
            _check_unknown(errors, rfield, resolution,
                           _RESOLUTION_FIELDS)
            refs = _check_str_list(
                errors, f"{rfield}.verdict_refs",
                resolution.get("verdict_refs"),
                max_items=MAX_VERDICT_REFS, ref=True)
            if not refs:
                _err(errors, f"{rfield}.verdict_refs", "missing",
                     "resolved_by_gate requires non-empty "
                     "verdict_refs")
            if resolution.get("actor_kind") \
                    not in RESOLVE_ACTOR_KINDS:
                _err(errors, f"{rfield}.actor_kind",
                     "actor_forbidden",
                     "resolved_by_gate actor must be one of "
                     f"{RESOLVE_ACTOR_KINDS}")
            _check_str(errors, f"{rfield}.actor_id",
                       resolution.get("actor_id"),
                       max_chars=MAX_ID_CHARS)
            _check_at(errors, f"{rfield}.at", resolution.get("at"))
    elif status == "waived_by_human":
        if resolution is not None:
            _err(errors, f"{field}.resolution", "inconsistent",
                 "waived_by_human case must not carry a gate "
                 "resolution")
        if waiver is None:
            _err(errors, f"{field}.waiver", "missing",
                 "waived_by_human requires a waiver record")
        else:
            errors.extend(_waiver_errors(waiver,
                                         f"{field}.waiver"))
    receipt = case.get("latest_receipt")
    if receipt is not None:
        for e in receipt_errors(receipt):
            _err(errors, f"{field}.latest_receipt.{e['field']}",
                 e["code"], e["message"])
    audit = case.get("audit")
    if not isinstance(audit, (list, tuple)) or not audit:
        _err(errors, f"{field}.audit", "missing",
             "append-only audit log must not be empty")
    else:
        if len(audit) > MAX_AUDIT_ENTRIES:
            _err(errors, f"{field}.audit", "too_many",
                 f"exceeds {MAX_AUDIT_ENTRIES} entries")
        prev_seq = 0
        for i, entry in enumerate(audit[:MAX_AUDIT_ENTRIES]):
            afield = f"{field}.audit[{i}]"
            if not isinstance(entry, Mapping):
                _err(errors, afield, "type", "must be an object")
                continue
            _check_unknown(errors, afield, entry, _AUDIT_FIELDS)
            seq = entry.get("seq")
            if not _is_int(seq) or seq != prev_seq + 1:
                _err(errors, f"{afield}.seq", "sequence",
                     "audit seq must increase by 1 from 1 "
                     "(append-only, no gaps or rewrites)")
            else:
                prev_seq = seq
            if entry.get("action") not in AUDIT_ACTIONS:
                _err(errors, f"{afield}.action", "enum",
                     f"must be one of {AUDIT_ACTIONS}")
            if entry.get("actor_kind") not in ACTOR_KINDS:
                _err(errors, f"{afield}.actor_kind", "enum",
                     f"must be one of {ACTOR_KINDS}")
            _check_str(errors, f"{afield}.actor_id",
                       entry.get("actor_id"),
                       max_chars=MAX_ID_CHARS)
            _check_str(errors, f"{afield}.detail",
                       entry.get("detail", ""),
                       max_chars=MAX_DETAIL_CHARS, required=False)
            _check_at(errors, f"{afield}.at", entry.get("at"))
    return errors


def _triage_errors(entry, field, case_ids):
    errors: list[dict] = []
    if not isinstance(entry, Mapping):
        _err(errors, field, "type", "must be an object")
        return errors
    _check_unknown(errors, field, entry, _TRIAGE_FIELDS)
    _check_str(errors, f"{field}.triage_id",
               entry.get("triage_id"), max_chars=MAX_ID_CHARS)
    case_id = _check_str(errors, f"{field}.case_id",
                         entry.get("case_id"),
                         max_chars=MAX_ID_CHARS)
    if case_id is not None and case_id not in case_ids:
        _err(errors, f"{field}.case_id", "unknown_case",
             "triage entry references a case not in the ledger")
    _check_str(errors, f"{field}.advisory", entry.get("advisory"),
               max_chars=MAX_REASON_CHARS)
    _check_ref(errors, f"{field}.verdict_ref",
               entry.get("verdict_ref"))
    if entry.get("source_actor_kind") not in ACTOR_KINDS:
        _err(errors, f"{field}.source_actor_kind", "enum",
             f"must be one of {ACTOR_KINDS}")
    _check_str(errors, f"{field}.source_actor_id",
               entry.get("source_actor_id"), max_chars=MAX_ID_CHARS)
    status = entry.get("status")
    if status not in TRIAGE_STATUSES:
        _err(errors, f"{field}.status", "enum",
             f"must be one of {TRIAGE_STATUSES}")
    if not isinstance(entry.get("escalated"), bool):
        _err(errors, f"{field}.escalated", "type",
             "must be a boolean")
    disposition = entry.get("disposition")
    if status == "pending":
        if disposition is not None:
            _err(errors, f"{field}.disposition", "inconsistent",
                 "pending triage must not carry a disposition")
    elif status in TRIAGE_STATUSES:
        _check_str(errors, f"{field}.disposition", disposition,
                   max_chars=MAX_REASON_CHARS)
        if entry.get("disposed_by_kind") in MODEL_ACTOR_KINDS:
            _err(errors, f"{field}.disposed_by_kind",
                 "actor_forbidden",
                 "model/subagent must not dispose of a triage "
                 "entry")
        elif entry.get("disposed_by_kind") not in ACTOR_KINDS:
            _err(errors, f"{field}.disposed_by_kind", "enum",
                 f"must be one of {ACTOR_KINDS}")
        _check_str(errors, f"{field}.disposed_by_id",
                   entry.get("disposed_by_id"),
                   max_chars=MAX_ID_CHARS)
    _check_at(errors, f"{field}.at", entry.get("at"))
    return errors


def ledger_errors(data):
    """All schema/consistency errors for a ledger document."""
    errors: list[dict] = []
    if not isinstance(data, Mapping):
        _err(errors, "ledger", "type", "must be an object")
        return errors
    _check_unknown(errors, "", data, _LEDGER_FIELDS)
    if data.get("schema_version") != SCHEMA_VERSION:
        _err(errors, "schema_version", "version",
             f"must be {SCHEMA_VERSION}")
    cases = data.get("cases")
    case_ids = set()
    if not isinstance(cases, (list, tuple)):
        _err(errors, "cases", "type", "must be a list")
        cases = []
    for i, case in enumerate(cases):
        errors.extend(case_errors(case, f"cases[{i}]"))
        if isinstance(case, Mapping) \
                and isinstance(case.get("case_id"), str):
            if case["case_id"] in case_ids:
                _err(errors, f"cases[{i}].case_id", "duplicate",
                     f"case_id {case['case_id']!r} appears twice")
            case_ids.add(case["case_id"])
    triage = data.get("triage")
    if not isinstance(triage, (list, tuple)):
        _err(errors, "triage", "type", "must be a list")
        triage = []
    if len(triage) > MAX_TRIAGE_ENTRIES:
        _err(errors, "triage", "too_many",
             f"exceeds {MAX_TRIAGE_ENTRIES} entries")
    triage_ids = set()
    for i, entry in enumerate(triage[:MAX_TRIAGE_ENTRIES]):
        errors.extend(_triage_errors(entry, f"triage[{i}]",
                                     case_ids))
        if isinstance(entry, Mapping) \
                and isinstance(entry.get("triage_id"), str):
            if entry["triage_id"] in triage_ids:
                _err(errors, f"triage[{i}].triage_id", "duplicate",
                     "triage_id appears twice")
            triage_ids.add(entry["triage_id"])
    seq = data.get("triage_seq", 0)
    if not _is_int(seq) or seq < len(triage):
        _err(errors, "triage_seq", "range",
             "must be an int >= number of triage entries")
    return errors


class CaseLedger:
    """In-memory ledger; save()/load() for restart recovery.

    Every mutating method validates first and appends an audit
    entry; a rejected operation changes nothing. Returned records
    are deep copies -- callers cannot rewrite history by mutating
    what they were handed.
    """

    def __init__(self):
        self._cases: dict[str, dict[str, Any]] = {}
        self._triage: list[dict[str, Any]] = []
        self._triage_seq = 0

    # -- internals ------------------------------------------------
    def _get(self, case_id):
        case = self._cases.get(case_id)
        if case is None:
            _fail("case_id", "unknown_case",
                  f"no case {case_id!r} in the ledger")
        return case

    def _get_open(self, case_id):
        case = self._get(case_id)
        if case["status"] != "open":
            _fail("status", "not_open",
                  f"case {case_id!r} is {case['status']}; closed "
                  "cases are immutable in the ledger")
        self._require_audit_room(case)
        return case

    @staticmethod
    def _require_audit_room(case):
        # Checked before any mutation so a rejected operation
        # never leaves partial state behind.
        if len(case["audit"]) >= MAX_AUDIT_ENTRIES:
            _fail("audit", "too_many",
                  f"audit log exceeds {MAX_AUDIT_ENTRIES} entries")

    @staticmethod
    def _audit(case, action, actor_kind, actor_id, detail, at):
        if len(case["audit"]) >= MAX_AUDIT_ENTRIES:
            _fail("audit", "too_many",
                  f"audit log exceeds {MAX_AUDIT_ENTRIES} entries")
        if len(detail) > MAX_DETAIL_CHARS:
            _fail("audit.detail", "too_long",
                  f"exceeds {MAX_DETAIL_CHARS} chars")
        case["audit"].append({
            "seq": len(case["audit"]) + 1,
            "action": action,
            "actor_kind": actor_kind,
            "actor_id": actor_id,
            "detail": detail,
            "at": at,
        })

    @staticmethod
    def _validate_or_raise(case):
        errors = case_errors(case)
        if errors:
            raise LedgerError(errors)

    # -- case lifecycle -------------------------------------------
    def open_case(self, case_id, failure_class, *,
                  evidence_refs=(), signature=None,
                  verdict_items=None,
                  actor_kind="orchestration",
                  actor_id="orchestration", at=None):
        """Register a failure case as open.

        ``verdict_items`` entries are item names (owner defaults
        to the deterministic gate) or {"item", "owner"} dicts;
        registering a non-default owner at open time is a human
        act, same as changing one later.
        """
        _require_actor(actor_kind, actor_id)
        _forbid_model_actor(actor_kind, "open a ledger case")
        if case_id in self._cases:
            _fail("case_id", "duplicate",
                  f"case {case_id!r} already in the ledger; a "
                  "retry updates the case, never reopens a copy")
        items = []
        for entry in verdict_items or ["verdict"]:
            if isinstance(entry, str):
                items.append({"item": entry,
                              "owner": DEFAULT_VERDICT_OWNER})
            elif isinstance(entry, Mapping):
                owner = entry.get("owner", DEFAULT_VERDICT_OWNER)
                if owner != DEFAULT_VERDICT_OWNER \
                        and actor_kind != "human":
                    _fail("verdict_items.owner", "actor_forbidden",
                          "registering a non-default verdict "
                          "owner requires a human actor")
                items.append({"item": entry.get("item"),
                              "owner": owner})
            else:
                _fail("verdict_items", "type",
                      "entries must be names or {item, owner}")
        case = {
            "case_id": case_id,
            "failure_class": failure_class,
            "signature": signature,
            "evidence_refs": list(evidence_refs or []),
            "attempted_actions": [],
            "excluded_hypotheses": [],
            "verdict_items": items,
            "status": "open",
            "resolution": None,
            "waiver": None,
            "latest_receipt": None,
            "audit": [],
        }
        self._audit(case, "case_opened", actor_kind, actor_id,
                    f"opened {failure_class}", at)
        self._validate_or_raise(case)
        self._cases[case_id] = case
        return copy.deepcopy(case)

    def get_case(self, case_id):
        return copy.deepcopy(self._get(case_id))

    def list_cases(self, status=None):
        if status is not None and status not in CASE_STATUSES:
            _fail("status", "enum", f"must be one of "
                                    f"{CASE_STATUSES}")
        return [copy.deepcopy(c) for c in self._cases.values()
                if status is None or c["status"] == status]

    # -- evidence appends (model actors allowed: evidence, not
    #    verdict) --------------------------------------------------
    def _append_text(self, case_id, field_name, value, action,
                     actor_kind, actor_id, at, max_items):
        _require_actor(actor_kind, actor_id)
        case = self._get_open(case_id)
        errors: list[dict] = []
        _check_str(errors, field_name, value,
                   max_chars=MAX_TEXT_CHARS)
        _check_at(errors, "at", at)
        if errors:
            raise LedgerError(errors)
        if len(case[field_name]) >= max_items:
            _fail(field_name, "too_many",
                  f"exceeds {max_items} entries; summarize by "
                  "reference instead of growing the case")
        case[field_name].append(value)
        self._audit(case, action, actor_kind, actor_id, value, at)
        return copy.deepcopy(case)

    def record_attempt(self, case_id, action_text, *,
                       actor_kind, actor_id, at=None):
        return self._append_text(
            case_id, "attempted_actions", action_text,
            "attempt_recorded", actor_kind, actor_id, at,
            MAX_ATTEMPTED_ACTIONS)

    def exclude_hypothesis(self, case_id, hypothesis, *,
                           actor_kind, actor_id, at=None):
        return self._append_text(
            case_id, "excluded_hypotheses", hypothesis,
            "hypothesis_excluded", actor_kind, actor_id, at,
            MAX_EXCLUDED_HYPOTHESES)

    def add_evidence(self, case_id, evidence_ref, *,
                     actor_kind, actor_id, at=None):
        _require_actor(actor_kind, actor_id)
        case = self._get_open(case_id)
        errors: list[dict] = []
        _check_ref(errors, "evidence_ref", evidence_ref)
        _check_at(errors, "at", at)
        if errors:
            raise LedgerError(errors)
        if evidence_ref in case["evidence_refs"]:
            return copy.deepcopy(case)  # idempotent re-reference
        if len(case["evidence_refs"]) >= MAX_EVIDENCE_REFS:
            _fail("evidence_refs", "too_many",
                  f"exceeds {MAX_EVIDENCE_REFS} refs")
        case["evidence_refs"].append(evidence_ref)
        self._audit(case, "evidence_added", actor_kind, actor_id,
                    evidence_ref, at)
        return copy.deepcopy(case)

    def attach_receipt(self, case_id, receipt, *,
                       actor_kind, actor_id, at=None):
        """Keep only the latest receipt per case (retention rule).

        Attaching a receipt never closes the case, whatever its
        verdict_refs say; closure is the explicit dual path.
        """
        _require_actor(actor_kind, actor_id)
        case = self._get_open(case_id)
        errors: list[dict] = []
        _check_at(errors, "at", at)
        if errors:
            raise LedgerError(errors)
        checked = validate_receipt(receipt)  # EnvelopeError
        case["latest_receipt"] = checked
        self._audit(case, "receipt_attached", actor_kind, actor_id,
                    f"{checked['task_id']} attempt "
                    f"{checked['attempt']} "
                    f"{checked['execution_status']}", at)
        return copy.deepcopy(case)

    # -- owner / closure: the guarded paths -----------------------
    def change_owner(self, case_id, item, new_owner, *,
                     actor_kind, actor_id, reason="", at=None):
        """Human-only verdict-owner change/register, audited."""
        _require_actor(actor_kind, actor_id)
        _forbid_model_actor(actor_kind, "change a verdict owner")
        if actor_kind != "human":
            _fail("actor_kind", "actor_forbidden",
                  "verdict owner changes require a human actor")
        case = self._get_open(case_id)
        errors: list[dict] = []
        _check_str(errors, "item", item, max_chars=MAX_ID_CHARS)
        _check_str(errors, "new_owner", new_owner,
                   max_chars=MAX_ID_CHARS)
        _check_str(errors, "reason", reason,
                   max_chars=MAX_TEXT_CHARS, required=False)
        _check_at(errors, "at", at)
        if errors:
            raise LedgerError(errors)
        for entry in case["verdict_items"]:
            if entry["item"] == item:
                old = entry["owner"]
                entry["owner"] = new_owner
                detail = f"{item}: {old} -> {new_owner}"
                break
        else:
            if len(case["verdict_items"]) >= MAX_VERDICT_ITEMS:
                _fail("verdict_items", "too_many",
                      f"exceeds {MAX_VERDICT_ITEMS} items")
            case["verdict_items"].append(
                {"item": item, "owner": new_owner})
            detail = f"{item}: registered owner {new_owner}"
        if reason:
            detail = f"{detail} ({reason})"
        self._audit(case, "owner_changed", actor_kind, actor_id,
                    detail, at)
        self._validate_or_raise(case)
        return copy.deepcopy(case)

    def resolve_by_gate(self, case_id, verdict_refs, *,
                        actor_kind, actor_id, at=None):
        """Close via gate verdict references. Model/sub-agent (and
        human-without-gate) actors are rejected; verdict_refs
        must be non-empty."""
        _require_actor(actor_kind, actor_id)
        _forbid_model_actor(actor_kind, "close a case")
        if actor_kind not in RESOLVE_ACTOR_KINDS:
            _fail("actor_kind", "actor_forbidden",
                  "resolved_by_gate requires a deterministic "
                  "gate / orchestration actor recording a gate "
                  "verdict; a human closure without one is the "
                  "waiver path")
        case = self._get_open(case_id)
        errors: list[dict] = []
        refs = _check_str_list(errors, "verdict_refs",
                               verdict_refs,
                               max_items=MAX_VERDICT_REFS, ref=True)
        if not refs:
            _err(errors, "verdict_refs", "missing",
                 "resolved_by_gate requires non-empty "
                 "verdict_refs (gate verdict references)")
        _check_at(errors, "at", at)
        if errors:
            raise LedgerError(errors)
        case["status"] = "resolved_by_gate"
        case["resolution"] = {
            "verdict_refs": refs,
            "actor_kind": actor_kind,
            "actor_id": actor_id,
            "at": at,
        }
        self._audit(case, "resolved_by_gate", actor_kind,
                    actor_id,
                    f"verdict_refs={len(refs)} first={refs[0]}", at)
        self._validate_or_raise(case)
        return copy.deepcopy(case)

    def waive_by_human(self, case_id, waiver, *,
                       actor_kind, actor_id, at=None):
        """Close via human waiver. Only a human actor, only with
        a complete waiver record whose approver is that human."""
        _require_actor(actor_kind, actor_id)
        _forbid_model_actor(actor_kind, "initiate a waiver")
        if actor_kind != "human":
            _fail("actor_kind", "actor_forbidden",
                  "waived_by_human requires a human actor")
        case = self._get_open(case_id)
        errors = _waiver_errors(waiver)
        _check_at(errors, "at", at)
        if isinstance(waiver, Mapping) \
                and waiver.get("approver") not in (None, actor_id):
            _err(errors, "waiver.approver", "actor_mismatch",
                 "waiver approver must be the acting human")
        if errors:
            raise LedgerError(errors)
        record = _normalize_waiver(waiver)
        if record["at"] is None:
            record["at"] = at
        case["status"] = "waived_by_human"
        case["waiver"] = record
        self._audit(case, "waived_by_human", actor_kind, actor_id,
                    f"scope={record['scope']}", at)
        self._validate_or_raise(case)
        return copy.deepcopy(case)

    # -- advisory triage queue ------------------------------------
    def record_advisory_disagreement(self, case_id, advisory,
                                     verdict_ref, *,
                                     actor_kind, actor_id,
                                     at=None):
        """Advisory conclusion conflicts with the gate verdict:
        queue it for triage. The verdict stands; this records the
        disagreement as a discipline signal, it does not reopen
        or override anything."""
        _require_actor(actor_kind, actor_id)
        case = self._get(case_id)
        errors: list[dict] = []
        _check_str(errors, "advisory", advisory,
                   max_chars=MAX_REASON_CHARS)
        _check_ref(errors, "verdict_ref", verdict_ref)
        _check_at(errors, "at", at)
        if errors:
            raise LedgerError(errors)
        self._require_audit_room(case)
        if len(self._triage) >= MAX_TRIAGE_ENTRIES:
            _fail("triage", "too_many",
                  f"exceeds {MAX_TRIAGE_ENTRIES} entries")
        self._triage_seq += 1
        entry = {
            "triage_id": f"triage_{self._triage_seq:04d}",
            "case_id": case_id,
            "advisory": advisory,
            "verdict_ref": verdict_ref,
            "source_actor_kind": actor_kind,
            "source_actor_id": actor_id,
            "status": "pending",
            "escalated": False,
            "disposition": None,
            "disposed_by_kind": None,
            "disposed_by_id": None,
            "at": at,
        }
        self._triage.append(entry)
        self._audit(case, "advisory_disagreement", actor_kind,
                    actor_id,
                    f"{entry['triage_id']} vs {verdict_ref}", at)
        return copy.deepcopy(entry)

    def list_triage(self, status=None):
        if status is not None and status not in TRIAGE_STATUSES:
            _fail("status", "enum",
                  f"must be one of {TRIAGE_STATUSES}")
        return [copy.deepcopy(e) for e in self._triage
                if status is None or e["status"] == status]

    def _get_triage(self, triage_id):
        for entry in self._triage:
            if entry["triage_id"] == triage_id:
                return entry
        _fail("triage_id", "unknown_triage",
              f"no triage entry {triage_id!r}")

    def escalate_triage(self, triage_id, *, actor_kind, actor_id,
                        reason="", at=None):
        _require_actor(actor_kind, actor_id)
        _forbid_model_actor(actor_kind, "escalate a triage entry")
        if actor_kind not in ("human", "orchestration"):
            _fail("actor_kind", "actor_forbidden",
                  "triage escalation requires human/orchestration")
        entry = self._get_triage(triage_id)
        if entry["status"] == "disposed":
            _fail("status", "disposed",
                  "disposed triage entry cannot be escalated")
        self._require_audit_room(self._get(entry["case_id"]))
        entry["escalated"] = True
        if entry["status"] == "pending":
            entry["status"] = "escalated"
            entry["disposition"] = reason or "escalated"
            entry["disposed_by_kind"] = actor_kind
            entry["disposed_by_id"] = actor_id
        case = self._get(entry["case_id"])
        self._audit(case, "triage_escalated", actor_kind,
                    actor_id, triage_id, at)
        return copy.deepcopy(entry)

    def dispose_triage(self, triage_id, disposition, *,
                       actor_kind, actor_id, status="disposed",
                       at=None):
        """Record a triage disposition (acknowledged / escalated /
        disposed). Models cannot clear their own disagreements."""
        _require_actor(actor_kind, actor_id)
        _forbid_model_actor(actor_kind, "dispose of a triage entry")
        if actor_kind not in ("human", "orchestration"):
            _fail("actor_kind", "actor_forbidden",
                  "triage disposition requires "
                  "human/orchestration")
        if status not in TRIAGE_DISPOSITIONS:
            _fail("status", "enum",
                  f"must be one of {TRIAGE_DISPOSITIONS}")
        errors: list[dict] = []
        _check_str(errors, "disposition", disposition,
                   max_chars=MAX_REASON_CHARS)
        _check_at(errors, "at", at)
        if errors:
            raise LedgerError(errors)
        entry = self._get_triage(triage_id)
        if entry["status"] == "disposed":
            _fail("status", "disposed",
                  "triage entry already disposed; dispositions "
                  "are append-only history, record a new "
                  "disagreement instead")
        self._require_audit_room(self._get(entry["case_id"]))
        entry["status"] = status
        entry["disposition"] = disposition
        entry["disposed_by_kind"] = actor_kind
        entry["disposed_by_id"] = actor_id
        if status == "escalated":
            entry["escalated"] = True
        case = self._get(entry["case_id"])
        self._audit(case, "triage_disposed", actor_kind, actor_id,
                    f"{triage_id} {status}", at)
        return copy.deepcopy(entry)

    # -- retention: main-session view + budget metering ----------
    @staticmethod
    def _case_summary(case):
        """Bounded per-case projection for the main session: the
        latest receipt's envelope summary (or a minimal case line
        before any receipt), never the process history."""
        receipt = case["latest_receipt"]
        if receipt is not None:
            summary = receipt_summary(receipt)
            tokens = estimate_tokens_chars4(
                render_receipt_summary(receipt))
        else:
            summary = None
            line = json.dumps(
                {"case_id": case["case_id"],
                 "failure_class": case["failure_class"],
                 "status": case["status"]},
                ensure_ascii=False, separators=(",", ":"),
                sort_keys=True)
            tokens = estimate_tokens_chars4(line)
        return {
            "case_id": case["case_id"],
            "failure_class": case["failure_class"],
            "signature": case["signature"],
            "status": case["status"],
            "verdict_owners": {
                e["item"]: e["owner"]
                for e in case["verdict_items"]},
            "evidence_count": len(case["evidence_refs"]),
            "attempted_count": len(case["attempted_actions"]),
            "excluded_count": len(case["excluded_hypotheses"]),
            "latest_summary": summary,
            "summary_tokens": tokens,
        }

    def main_session_view(self, limit=MAX_ACTIVE_SUMMARIES):
        """Active (open) cases only, one latest summary each,
        bounded list; resolved/waived cases have sunk out and are
        only counted. Detail stays reachable by case_id."""
        if not _is_int(limit) or not 1 <= limit <= MAX_VIEW_LIMIT:
            _fail("limit", "range",
                  f"must be an int within [1, {MAX_VIEW_LIMIT}]")
        active = [c for c in self._cases.values()
                  if c["status"] == "open"]
        sunk = len(self._cases) - len(active)
        shown = active[:limit]
        return {
            "active": [self._case_summary(c) for c in shown],
            "active_count": len(active),
            "shown_count": len(shown),
            "truncated_count": len(active) - len(shown),
            "sunk_count": sunk,
            "pending_triage_count": sum(
                1 for e in self._triage
                if e["status"] == "pending"),
            "escalated_triage_count": sum(
                1 for e in self._triage if e["escalated"]
                and e["status"] != "disposed"),
        }

    def budget_metering(self):
        """Measure-only main-session budget figures (chars/4
        estimate, envelope口径). Never rejects, never truncates:
        exceeding the 32K target is a reported signal, and the
        retention rule -- not a cap -- is the mechanism."""
        active = [c for c in self._cases.values()
                  if c["status"] == "open"]
        per_case = [self._case_summary(c)["summary_tokens"]
                    for c in active]
        total = sum(per_case)
        return {
            "active_cases": len(active),
            "sunk_cases": len(self._cases) - len(active),
            "total_cases": len(self._cases),
            "summary_tokens_total": total,
            "summary_tokens_max": max(per_case, default=0),
            "summary_tokens_mean": (
                round(total / len(per_case), 1) if per_case else 0),
            "target_tokens": MAIN_SESSION_TARGET_TOKENS,
            "over_target": total > MAIN_SESSION_TARGET_TOKENS,
            "enforcement": "measure_only",
            "token_estimate": "chars/4",
        }

    # -- orchestration-defect signal ------------------------------
    def orchestration_defect_signals(self, min_cases=2,
                                     include_closed=False):
        """Same signature across distinct cases: deterministic
        wiring defect signal -- fix the orchestration before
        dispatching more model repair. Open cases by default."""
        if not _is_int(min_cases) or min_cases < 2:
            _fail("min_cases", "range", "must be an int >= 2")
        by_signature: dict[str, list[dict]] = {}
        for case in self._cases.values():
            if case["signature"] is None:
                continue
            if not include_closed and case["status"] != "open":
                continue
            by_signature.setdefault(case["signature"],
                                    []).append(case)
        signals = []
        for signature in sorted(by_signature):
            cases = by_signature[signature]
            if len(cases) >= min_cases:
                signals.append({
                    "signal": "orchestration_defect",
                    "signature": signature,
                    "case_ids": [c["case_id"] for c in cases],
                    "failure_classes": sorted(
                        {c["failure_class"] for c in cases}),
                    "count": len(cases),
                })
        return signals

    # -- persistence ----------------------------------------------
    def to_dict(self):
        return {
            "schema_version": SCHEMA_VERSION,
            "cases": [copy.deepcopy(c)
                      for c in self._cases.values()],
            "triage": copy.deepcopy(self._triage),
            "triage_seq": self._triage_seq,
        }

    @classmethod
    def from_dict(cls, data):
        """Validated reconstruction (restart recovery path)."""
        errors = ledger_errors(data)
        if errors:
            raise LedgerError(errors)
        ledger = cls()
        for case in data["cases"]:
            record = copy.deepcopy(case)
            # Normalize through the same constructors' shapes so
            # a hand-written-but-valid document cannot smuggle
            # non-canonical sub-records into later saves.
            if record["latest_receipt"] is not None:
                record["latest_receipt"] = validate_receipt(
                    record["latest_receipt"])
            if record["waiver"] is not None:
                record["waiver"] = _normalize_waiver(
                    record["waiver"])
            ledger._cases[record["case_id"]] = record
        ledger._triage = copy.deepcopy(list(data["triage"]))
        ledger._triage_seq = data.get("triage_seq",
                                      len(ledger._triage))
        return ledger

    def save(self, path):
        """Atomic JSON write (tmp file + replace in same dir)."""
        text = json.dumps(self.to_dict(), ensure_ascii=False,
                          indent=2, sort_keys=True)
        directory = os.path.dirname(os.path.abspath(path))
        tmp_path = os.path.join(
            directory, f".{os.path.basename(path)}.tmp")
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        os.replace(tmp_path, path)

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as fh:
            try:
                data = json.load(fh)
            except json.JSONDecodeError as exc:
                raise LedgerError([{
                    "field": "ledger", "code": "json",
                    "message": f"invalid JSON: {exc.msg}"}]) from exc
        return cls.from_dict(data)
