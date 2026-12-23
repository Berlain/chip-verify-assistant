"""Multi-agent orchestration M0: task envelope + receipt evidence.

Deterministic only (pure stdlib, no model calls): versioned schema
validation for the dispatch envelope (design section 4.1) and the
receipt evidence (section 4.3), attempt idempotency keys, the
data_class dispatch guard (high-6 minimal landing), a thin repair
dispatch layer over loop.tb_repair_prompt / evidence packages, and
the bounded main-session summary projection.

M0 scope only: no case ledger (M1), no review/debug agents (M2/M3),
no concurrency tokens (M4). Verdict ownership and the failure-class
enum are unchanged: receipts only reference verdicts, and
failure_class must come from loop.FAILURE_CLASSES.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable, Mapping, Sequence

from .loop import FAILURE_CLASSES, tb_repair_prompt

SCHEMA_VERSION = 1
ROLES = ("generate", "repair", "review", "debug")
DATA_CLASSES = ("local_only", "public_corpus")
EXECUTOR_CLASSES = ("local", "cloud")
EXECUTION_STATUSES = ("done", "blocked", "failed", "timeout",
                      "killed", "cancelled")
# Budget tiers reuse the existing分档 (lookup/locate/debug).
BUDGET_TIERS = {"lookup": 32 * 1024, "locate": 64 * 1024,
                "debug": 128 * 1024}
DETERMINISTIC_SAME_SIGNATURE = ("orchestration_defect",)

# Field caps: a receipt is bounded by construction, so the main
# session accumulation per task is bounded too (see budget
# measurement). Caps are schema rules, not truncation: oversize
# records are rejected, never silently cut.
MAX_ID_CHARS = 128
MAX_GOAL_CHARS = 500
MAX_CONCLUSION_CHARS = 500
MAX_EXIT_REASON_CHARS = 300
MAX_WRITE_SCOPE = 16
MAX_REFS = 32
MAX_ARTIFACTS = 16
MAX_VERDICT_REFS = 16
MAX_OPEN_ITEMS = 8
MAX_OPEN_ITEM_CHARS = 200

# Main-session summary projection caps (tighter than the receipt
# itself): only this projection may accumulate in the main session.
SUMMARY_CONCLUSION_CHARS = 160
SUMMARY_OPEN_ITEMS = 2
SUMMARY_OPEN_ITEM_CHARS = 60
SUMMARY_ARTIFACT_PATHS = 3
SUMMARY_PATH_CHARS = 64

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class EnvelopeError(ValueError):
    """Schema / dispatch rejection with structured errors.

    ``errors`` is a list of {"field", "code", "message"} dicts so
    callers (MCP entry, harness) can surface every problem at once
    instead of failing on the first one.
    """

    def __init__(self, errors: Sequence[Mapping[str, str]]):
        self.errors = [dict(e) for e in errors]
        super().__init__("; ".join(
            f"{e['field']}: {e['message']}" for e in self.errors))


def _err(errors: list, field: str, code: str, message: str) -> None:
    errors.append({"field": field, "code": code, "message": message})


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (isinstance(value, (int, float))
            and not isinstance(value, bool))


def _check_str(errors, field, value, *, max_chars, required=True):
    if value is None:
        if required:
            _err(errors, field, "missing", "required string is missing")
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


def _check_str_list(errors, field, value, *, max_items,
                    max_chars=MAX_ID_CHARS, relative=False):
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
        if relative:
            checked = _check_relative_path(errors, f"{field}[{i}]", item)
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


def _check_artifact_ref(errors, field, item):
    """artifact_refs entry: path string or {path, sha256?, version?}."""
    if isinstance(item, str):
        path = _check_relative_path(errors, field, item)
        return {"path": path} if path else None
    if not isinstance(item, Mapping):
        _err(errors, field, "type", "must be a path or an object")
        return None
    _check_unknown(errors, field, item, {"path", "sha256", "version"})
    path = _check_relative_path(errors, f"{field}.path",
                                item.get("path"))
    if path is None:
        return None
    out: dict[str, Any] = {"path": path}
    digest = item.get("sha256")
    if digest is not None:
        if not isinstance(digest, str) or not _SHA256_RE.match(digest):
            _err(errors, f"{field}.sha256", "format",
                 "must be a 64-char hex sha256")
        else:
            out["sha256"] = digest.lower()
    version = item.get("version")
    if version is not None:
        checked = _check_str(errors, f"{field}.version", version,
                             max_chars=MAX_ID_CHARS)
        if checked is not None:
            out["version"] = checked
    return out


_ENVELOPE_FIELDS = {
    "schema_version", "task_id", "attempt", "idempotency_key",
    "parent_task_id", "lease_id", "role", "case_id", "data_class",
    "goal", "write_scope", "inputs", "budget", "stop",
}
_INPUT_FIELDS = {"spec_refs", "artifact_refs", "evidence_ref"}
_BUDGET_FIELDS = {"tier", "wall_clock_s", "max_rounds"}
_STOP_FIELDS = {"same_signature", "deterministic_same_signature"}


def envelope_errors(envelope: Any, *,
                    executor_class: str = "local") -> list[dict]:
    """All schema/dispatch errors for an envelope ([] == valid).

    ``executor_class`` declares where the task would run. High-6
    minimal landing: a non-public_corpus envelope dispatched to a
    cloud executor is rejected here, at dispatch time, by
    deterministic code -- not by convention.
    """
    errors: list[dict] = []
    if executor_class not in EXECUTOR_CLASSES:
        _err(errors, "executor_class", "enum",
             f"must be one of {EXECUTOR_CLASSES}")
    if not isinstance(envelope, Mapping):
        _err(errors, "envelope", "type", "must be an object")
        return errors
    _check_unknown(errors, "", envelope, _ENVELOPE_FIELDS)
    if envelope.get("schema_version") != SCHEMA_VERSION:
        _err(errors, "schema_version", "version",
             f"must be {SCHEMA_VERSION}")
    _check_str(errors, "task_id", envelope.get("task_id"),
               max_chars=MAX_ID_CHARS)
    attempt = envelope.get("attempt")
    if not _is_int(attempt) or attempt < 1:
        _err(errors, "attempt", "range", "must be an int >= 1")
    _check_str(errors, "idempotency_key",
               envelope.get("idempotency_key"), max_chars=MAX_ID_CHARS)
    for opt in ("parent_task_id", "lease_id", "case_id"):
        if envelope.get(opt) is not None:
            _check_str(errors, opt, envelope.get(opt),
                       max_chars=MAX_ID_CHARS)
    if envelope.get("role") not in ROLES:
        _err(errors, "role", "enum", f"must be one of {ROLES}")
    data_class = envelope.get("data_class", "local_only")
    if data_class not in DATA_CLASSES:
        _err(errors, "data_class", "enum",
             f"must be one of {DATA_CLASSES}")
    elif executor_class == "cloud" and data_class != "public_corpus":
        _err(errors, "data_class", "data_class_cloud_forbidden",
             "non-public_corpus task must not dispatch to a cloud "
             "executor")
    _check_str(errors, "goal", envelope.get("goal"),
               max_chars=MAX_GOAL_CHARS)
    _check_str_list(errors, "write_scope", envelope.get("write_scope"),
                    max_items=MAX_WRITE_SCOPE, max_chars=256,
                    relative=True)
    inputs = envelope.get("inputs") or {}
    if not isinstance(inputs, Mapping):
        _err(errors, "inputs", "type", "must be an object")
    else:
        _check_unknown(errors, "inputs", inputs, _INPUT_FIELDS)
        _check_str_list(errors, "inputs.spec_refs",
                        inputs.get("spec_refs"), max_items=MAX_REFS,
                        max_chars=256)
        refs = inputs.get("artifact_refs") or []
        if not isinstance(refs, (list, tuple)):
            _err(errors, "inputs.artifact_refs", "type",
                 "must be a list")
        else:
            if len(refs) > MAX_REFS:
                _err(errors, "inputs.artifact_refs", "too_many",
                     f"exceeds {MAX_REFS} items (got {len(refs)})")
            for i, item in enumerate(refs[:MAX_REFS]):
                _check_artifact_ref(errors,
                                    f"inputs.artifact_refs[{i}]", item)
        if inputs.get("evidence_ref") is not None:
            _check_str(errors, "inputs.evidence_ref",
                       inputs.get("evidence_ref"),
                       max_chars=MAX_ID_CHARS)
    budget = envelope.get("budget") or {}
    if not isinstance(budget, Mapping):
        _err(errors, "budget", "type", "must be an object")
    else:
        _check_unknown(errors, "budget", budget, _BUDGET_FIELDS)
        if budget.get("tier", "debug") not in BUDGET_TIERS:
            _err(errors, "budget.tier", "enum",
                 f"must be one of {tuple(BUDGET_TIERS)}")
        wall = budget.get("wall_clock_s", 1200)
        if not _is_number(wall) or wall <= 0:
            _err(errors, "budget.wall_clock_s", "range",
                 "must be a positive number")
        rounds = budget.get("max_rounds", 3)
        if not _is_int(rounds) or rounds < 1:
            _err(errors, "budget.max_rounds", "range",
                 "must be an int >= 1")
    stop = envelope.get("stop") or {}
    if not isinstance(stop, Mapping):
        _err(errors, "stop", "type", "must be an object")
    else:
        _check_unknown(errors, "stop", stop, _STOP_FIELDS)
        same = stop.get("same_signature", 2)
        if not _is_int(same) or same < 1:
            _err(errors, "stop.same_signature", "range",
                 "must be an int >= 1")
        det = stop.get("deterministic_same_signature",
                       "orchestration_defect")
        if det not in DETERMINISTIC_SAME_SIGNATURE:
            _err(errors, "stop.deterministic_same_signature", "enum",
                 f"must be one of {DETERMINISTIC_SAME_SIGNATURE}")
    return errors


def validate_envelope(envelope: Mapping[str, Any], *,
                      executor_class: str = "local") -> dict[str, Any]:
    """Normalized envelope copy, or EnvelopeError with all errors.

    Normalization fills declared defaults (data_class=local_only,
    budget/stop defaults, empty ref lists) so downstream code never
    guesses; it never truncates or rewrites provided values.
    """
    errors = envelope_errors(envelope, executor_class=executor_class)
    if errors:
        raise EnvelopeError(errors)
    inputs = envelope.get("inputs") or {}
    budget = envelope.get("budget") or {}
    stop = envelope.get("stop") or {}
    refs = []
    for item in inputs.get("artifact_refs") or []:
        sink: list[dict] = []
        checked = _check_artifact_ref(sink, "inputs.artifact_refs",
                                      item)
        if checked is not None:
            refs.append(checked)
    return {
        "schema_version": SCHEMA_VERSION,
        "task_id": envelope["task_id"],
        "attempt": envelope["attempt"],
        "idempotency_key": envelope["idempotency_key"],
        "parent_task_id": envelope.get("parent_task_id"),
        "lease_id": envelope.get("lease_id"),
        "role": envelope["role"],
        "case_id": envelope.get("case_id"),
        "data_class": envelope.get("data_class", "local_only"),
        "goal": envelope["goal"],
        "write_scope": list(envelope.get("write_scope") or []),
        "inputs": {
            "spec_refs": list(inputs.get("spec_refs") or []),
            "artifact_refs": refs,
            "evidence_ref": inputs.get("evidence_ref"),
        },
        "budget": {
            "tier": budget.get("tier", "debug"),
            "wall_clock_s": budget.get("wall_clock_s", 1200),
            "max_rounds": budget.get("max_rounds", 3),
        },
        "stop": {
            "same_signature": stop.get("same_signature", 2),
            "deterministic_same_signature": stop.get(
                "deterministic_same_signature",
                "orchestration_defect"),
        },
    }


def make_envelope(*, task_id: str, role: str, goal: str,
                  attempt: int = 1,
                  idempotency_key: str | None = None,
                  parent_task_id: str | None = None,
                  lease_id: str | None = None,
                  case_id: str | None = None,
                  data_class: str = "local_only",
                  write_scope: Sequence[str] = (),
                  spec_refs: Sequence[str] = (),
                  artifact_refs: Sequence[Any] = (),
                  evidence_ref: str | None = None,
                  tier: str = "debug", wall_clock_s: float = 1200,
                  max_rounds: int = 3, same_signature: int = 2,
                  executor_class: str = "local") -> dict[str, Any]:
    """Build + validate an envelope; idempotency_key defaults to a
    deterministic digest of task_id+attempt+role+goal."""
    if idempotency_key is None:
        digest = hashlib.sha256(
            f"{task_id}|{attempt}|{role}|{goal}".encode()
        ).hexdigest()[:16]
        idempotency_key = f"idem_{digest}"
    return validate_envelope({
        "schema_version": SCHEMA_VERSION, "task_id": task_id,
        "attempt": attempt, "idempotency_key": idempotency_key,
        "parent_task_id": parent_task_id, "lease_id": lease_id,
        "role": role, "case_id": case_id, "data_class": data_class,
        "goal": goal, "write_scope": list(write_scope),
        "inputs": {"spec_refs": list(spec_refs),
                   "artifact_refs": list(artifact_refs),
                   "evidence_ref": evidence_ref},
        "budget": {"tier": tier, "wall_clock_s": wall_clock_s,
                   "max_rounds": max_rounds},
        "stop": {"same_signature": same_signature,
                 "deterministic_same_signature":
                     "orchestration_defect"},
    }, executor_class=executor_class)


_RECEIPT_FIELDS = {
    "schema_version", "task_id", "attempt", "execution_status",
    "exit_reason", "retryable", "conclusion", "artifacts",
    "verdict_refs", "failure_class", "open_items", "metering",
}
_ARTIFACT_FIELDS = {"path", "sha256", "authoritative", "conflict"}
_METERING_FIELDS = {"wall_clock_s", "queue_wait_s", "gate_wait_s",
                    "peak_context", "compactions", "evidence_share"}


def receipt_errors(receipt: Any) -> list[dict]:
    """All schema errors for a receipt ([] == valid)."""
    errors: list[dict] = []
    if not isinstance(receipt, Mapping):
        _err(errors, "receipt", "type", "must be an object")
        return errors
    _check_unknown(errors, "", receipt, _RECEIPT_FIELDS)
    if receipt.get("schema_version") != SCHEMA_VERSION:
        _err(errors, "schema_version", "version",
             f"must be {SCHEMA_VERSION}")
    _check_str(errors, "task_id", receipt.get("task_id"),
               max_chars=MAX_ID_CHARS)
    attempt = receipt.get("attempt")
    if not _is_int(attempt) or attempt < 1:
        _err(errors, "attempt", "range", "must be an int >= 1")
    status = receipt.get("execution_status")
    if status not in EXECUTION_STATUSES:
        _err(errors, "execution_status", "enum",
             f"must be one of {EXECUTION_STATUSES}")
    exit_reason = receipt.get("exit_reason", "")
    _check_str(errors, "exit_reason", exit_reason,
               max_chars=MAX_EXIT_REASON_CHARS, required=False)
    if status in EXECUTION_STATUSES and status != "done" \
            and not str(exit_reason or "").strip():
        _err(errors, "exit_reason", "missing",
             "non-done execution must declare an exit_reason")
    if not isinstance(receipt.get("retryable", False), bool):
        _err(errors, "retryable", "type", "must be a boolean")
    _check_str(errors, "conclusion", receipt.get("conclusion"),
               max_chars=MAX_CONCLUSION_CHARS)
    artifacts = receipt.get("artifacts") or []
    if not isinstance(artifacts, (list, tuple)):
        _err(errors, "artifacts", "type", "must be a list")
    else:
        if len(artifacts) > MAX_ARTIFACTS:
            _err(errors, "artifacts", "too_many",
                 f"exceeds {MAX_ARTIFACTS} items (got {len(artifacts)})")
        for i, item in enumerate(artifacts[:MAX_ARTIFACTS]):
            field = f"artifacts[{i}]"
            if not isinstance(item, Mapping):
                _err(errors, field, "type",
                     "must be an object with path + sha256")
                continue
            _check_unknown(errors, field, item, _ARTIFACT_FIELDS)
            _check_relative_path(errors, f"{field}.path",
                                 item.get("path"))
            digest = item.get("sha256")
            if not isinstance(digest, str) \
                    or not _SHA256_RE.match(digest):
                _err(errors, f"{field}.sha256", "format",
                     "must be a 64-char hex sha256")
            if "authoritative" in item and not isinstance(
                    item["authoritative"], bool):
                _err(errors, f"{field}.authoritative", "type",
                     "must be a boolean")
            if item.get("conflict") is not None:
                _check_str(errors, f"{field}.conflict",
                           item["conflict"],
                           max_chars=MAX_OPEN_ITEM_CHARS)
    _check_str_list(errors, "verdict_refs",
                    receipt.get("verdict_refs"),
                    max_items=MAX_VERDICT_REFS)
    failure_class = receipt.get("failure_class")
    if failure_class is not None \
            and failure_class not in FAILURE_CLASSES:
        _err(errors, "failure_class", "enum",
             "must be None or a canonical failure class "
             "(loop.FAILURE_CLASSES)")
    _check_str_list(errors, "open_items", receipt.get("open_items"),
                    max_items=MAX_OPEN_ITEMS,
                    max_chars=MAX_OPEN_ITEM_CHARS)
    metering = receipt.get("metering") or {}
    if not isinstance(metering, Mapping):
        _err(errors, "metering", "type", "must be an object")
    else:
        _check_unknown(errors, "metering", metering, _METERING_FIELDS)
        for name in ("wall_clock_s", "queue_wait_s", "gate_wait_s"):
            value = metering.get(name, 0)
            if not _is_number(value) or value < 0:
                _err(errors, f"metering.{name}", "range",
                     "must be a number >= 0")
        for name in ("peak_context", "compactions"):
            value = metering.get(name, 0)
            if not _is_int(value) or value < 0:
                _err(errors, f"metering.{name}", "range",
                     "must be an int >= 0")
        share = metering.get("evidence_share")
        if share is not None and (not _is_number(share)
                                  or not 0 <= share <= 1):
            _err(errors, "metering.evidence_share", "range",
                 "must be None or within [0, 1]")
    return errors


def validate_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Normalized receipt copy, or EnvelopeError with all errors."""
    errors = receipt_errors(receipt)
    if errors:
        raise EnvelopeError(errors)
    metering = receipt.get("metering") or {}
    artifacts = []
    for item in receipt.get("artifacts") or []:
        entry = {"path": item["path"],
                 "sha256": item["sha256"].lower()}
        if "authoritative" in item:
            entry["authoritative"] = item["authoritative"]
        if item.get("conflict") is not None:
            entry["conflict"] = item["conflict"]
        artifacts.append(entry)
    return {
        "schema_version": SCHEMA_VERSION,
        "task_id": receipt["task_id"],
        "attempt": receipt["attempt"],
        "execution_status": receipt["execution_status"],
        "exit_reason": receipt.get("exit_reason", ""),
        "retryable": receipt.get("retryable", False),
        "conclusion": receipt["conclusion"],
        "artifacts": artifacts,
        "verdict_refs": list(receipt.get("verdict_refs") or []),
        "failure_class": receipt.get("failure_class"),
        "open_items": list(receipt.get("open_items") or []),
        "metering": {
            "wall_clock_s": metering.get("wall_clock_s", 0),
            "queue_wait_s": metering.get("queue_wait_s", 0),
            "gate_wait_s": metering.get("gate_wait_s", 0),
            "peak_context": metering.get("peak_context", 0),
            "compactions": metering.get("compactions", 0),
            "evidence_share": metering.get("evidence_share"),
        },
    }


def make_receipt(*, task_id: str, attempt: int,
                 execution_status: str, conclusion: str,
                 exit_reason: str = "", retryable: bool = False,
                 artifacts: Sequence[Mapping[str, Any]] = (),
                 verdict_refs: Sequence[str] = (),
                 failure_class: str | None = None,
                 open_items: Sequence[str] = (),
                 metering: Mapping[str, Any] | None = None,
                 ) -> dict[str, Any]:
    """Build + validate a receipt."""
    return validate_receipt({
        "schema_version": SCHEMA_VERSION, "task_id": task_id,
        "attempt": attempt, "execution_status": execution_status,
        "exit_reason": exit_reason, "retryable": retryable,
        "conclusion": conclusion, "artifacts": list(artifacts),
        "verdict_refs": list(verdict_refs),
        "failure_class": failure_class,
        "open_items": list(open_items),
        "metering": dict(metering or {}),
    })


# --- attempt idempotency (pure functions; ledger itself is M1)
def attempt_key(task_id: str, attempt: int) -> tuple[str, int]:
    """Idempotent落账 key: one receipt per task_id+attempt, ever.
    A retry is a new attempt, never an overwrite."""
    return (task_id, attempt)


def receipt_key(receipt: Mapping[str, Any]) -> tuple[str, int]:
    return attempt_key(receipt["task_id"], receipt["attempt"])


def find_duplicate_receipt(
        receipts: Iterable[Mapping[str, Any]],
        candidate: Mapping[str, Any]) -> dict[str, Any] | None:
    """Existing receipt with the candidate's task_id+attempt."""
    key = receipt_key(candidate)
    for existing in receipts:
        if receipt_key(existing) == key:
            return dict(existing)
    return None


def is_duplicate_receipt(
        existing_keys: Iterable[tuple[str, int]],
        candidate: Mapping[str, Any]) -> bool:
    return receipt_key(candidate) in set(existing_keys)


def dedupe_receipts(
        receipts: Iterable[Mapping[str, Any]],
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(kept, duplicates): first receipt per task_id+attempt wins,
    later duplicates are returned for audit, never merged."""
    kept: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for receipt in receipts:
        key = receipt_key(receipt)
        if key in seen:
            duplicates.append(dict(receipt))
        else:
            seen.add(key)
            kept.append(dict(receipt))
    return kept, duplicates


def find_idempotency_conflict(
        envelopes: Iterable[Mapping[str, Any]],
        candidate: Mapping[str, Any]) -> dict[str, Any] | None:
    """Same idempotency_key reused for a different task/attempt:
    a dispatch bug, distinct from a same-attempt retry."""
    for existing in envelopes:
        if existing.get("idempotency_key") \
                == candidate.get("idempotency_key") and (
                    existing.get("task_id"), existing.get("attempt")) \
                != (candidate.get("task_id"),
                    candidate.get("attempt")):
            return dict(existing)
    return None


# --- repair round thin layer (prompt/verdict口径 unchanged)
def repair_dispatch(failure_class: str,
                    evidence: Mapping[str, Any] | None = None,
                    *, task_id: str, attempt: int = 1,
                    case_id: str | None = None,
                    parent_task_id: str | None = None,
                    lease_id: str | None = None,
                    data_class: str = "local_only",
                    spec_refs: Sequence[str] = (),
                    artifact_refs: Sequence[Any] = (),
                    detail: str = "",
                    executor_class: str = "local",
                    ) -> dict[str, Any]:
    """Envelope + prompt for one repair round.

    The prompt is loop.tb_repair_prompt verbatim (label-routed,
    unchanged); the envelope carries only references -- the
    evidence package id, spec/artifact refs, and the write_scope
    globs already declared for this failure class in
    loop.FAILURE_CLASSES. Terminal classes (safety/spec) are not
    model-repairable and are rejected deterministically.
    """
    if failure_class not in FAILURE_CLASSES:
        raise EnvelopeError([{
            "field": "failure_class", "code": "enum",
            "message": f"unknown failure class {failure_class!r}"}])
    _parent, _route, globs, terminal = FAILURE_CLASSES[failure_class]
    if terminal:
        raise EnvelopeError([{
            "field": "failure_class", "code": "terminal",
            "message": f"{failure_class} is terminal; no repair "
                       "dispatch"}])
    evidence = evidence or {}
    envelope = make_envelope(
        task_id=task_id, role="repair",
        goal=f"repair {failure_class} within declared write_scope",
        attempt=attempt, parent_task_id=parent_task_id,
        lease_id=lease_id, case_id=case_id, data_class=data_class,
        write_scope=list(globs), spec_refs=spec_refs,
        artifact_refs=artifact_refs,
        evidence_ref=evidence.get("evidence_id"),
        executor_class=executor_class)
    return {"envelope": envelope,
            "prompt": tb_repair_prompt(failure_class, evidence,
                                       detail=detail)}


def repair_receipt(envelope: Mapping[str, Any], *,
                   execution_status: str, conclusion: str,
                   exit_reason: str = "", retryable: bool = False,
                   artifacts: Sequence[Mapping[str, Any]] = (),
                   verdict_refs: Sequence[str] = (),
                   failure_class: str | None = None,
                   open_items: Sequence[str] = (),
                   metering: Mapping[str, Any] | None = None,
                   ) -> dict[str, Any]:
    """Receipt for a repair envelope: task_id/attempt are taken
    from the envelope so a receipt can never drift from its
    dispatch. failure_class is whatever the gate classified after
    the round (None = no failure class), never model-asserted
    verdict text."""
    checked = validate_envelope(envelope)
    return make_receipt(
        task_id=checked["task_id"], attempt=checked["attempt"],
        execution_status=execution_status, conclusion=conclusion,
        exit_reason=exit_reason, retryable=retryable,
        artifacts=artifacts, verdict_refs=verdict_refs,
        failure_class=failure_class, open_items=open_items,
        metering=metering)


# --- main-session summary projection + token estimate
def receipt_summary(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Bounded projection the main session may accumulate.

    Everything beyond the caps is reachable only by reference
    (task_id+attempt -> full receipt in the ledger, M1), never by
    inlining process detail into the main session.
    """
    checked = validate_receipt(receipt)
    metering = checked["metering"]
    return {
        "task_id": checked["task_id"],
        "attempt": checked["attempt"],
        "status": checked["execution_status"],
        "failure_class": checked["failure_class"],
        "conclusion": checked["conclusion"]
                      [:SUMMARY_CONCLUSION_CHARS],
        "open_items": [item[:SUMMARY_OPEN_ITEM_CHARS]
                       for item in
                       checked["open_items"][:SUMMARY_OPEN_ITEMS]],
        "open_count": len(checked["open_items"]),
        "artifacts": [a["path"][:SUMMARY_PATH_CHARS]
                      for a in checked["artifacts"]
                      [:SUMMARY_ARTIFACT_PATHS]],
        "artifact_count": len(checked["artifacts"]),
        "verdict_refs": checked["verdict_refs"][:2],
        "verdict_count": len(checked["verdict_refs"]),
        "wall_clock_s": metering["wall_clock_s"],
        "peak_context": metering["peak_context"],
        "compactions": metering["compactions"],
    }


def render_receipt_summary(receipt: Mapping[str, Any]) -> str:
    """Compact JSON line: the unit of main-session accumulation."""
    return json.dumps(receipt_summary(receipt), ensure_ascii=False,
                      separators=(",", ":"), sort_keys=True)


def estimate_tokens_chars4(text: str) -> int:
    """Chars/4 token approximation (declared口径, not a tokenizer).

    Matches the existing gen.strategy evidence estimate
    (len(summary)//4); used only for budget magnitude, never for
    billing or gate decisions.
    """
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)
