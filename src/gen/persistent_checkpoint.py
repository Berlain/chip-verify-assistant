"""Persistent-session stage B (O-4): checkpoint + ledger projection.

Plan: round-end checkpoint writes intent / hypotheses with evidence
refs / open-case summaries / next step into a bounded record;
compaction must be preceded by a fresh checkpoint; main-session
context assembly uses the M1 retention projection (latest receipt
summary per open case, resolved/waived sunk) instead of full
history. Hypothesis registry + same-signature repeat prompt is the
anchoring countermeasure (P-9), with inconsistency events metered.

Deterministic only, no model calls. Independent switch
(mode off/observe/enforce, observe default, hard execution opt-in)
per plan section 3. Oversize / unknown fields are rejected, never
silently truncated (envelope/ledger discipline). A checkpoint
records decisions and references only: it never mints a verdict,
closes a case, or waives anything -- verdict ownership unchanged.

Wiring boundary (declared, not claimed): this module is the
deterministic record/projection/gate an orchestration layer or
harness hook applies. It does not claim Claude Code exposes a
pre-compaction hook or an MCP checkpoint tool; that wiring is
unverified until a harness probe proves it.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from typing import Any, Mapping, Sequence

from .envelope import estimate_tokens_chars4

SCHEMA_VERSION = 1
MODES = ("off", "observe", "enforce")
HYPOTHESIS_STATUSES = ("active", "excluded", "supported")
MAX_ID_CHARS = 128
MAX_INTENT_CHARS = 500
MAX_TEXT_CHARS = 300
MAX_REF_CHARS = 256
MAX_HYPOTHESES = 16
MAX_EVIDENCE_REFS = 16
MAX_NEXT_CHARS = 300
MAX_ACTIVE_SUMMARIES = 50
# Same failure signature this many times under one active
# hypothesis triggers the switch-hypothesis prompt (plan P-9;
# mirrors the harness same-signature-2 stop, but as a prompt to
# change hypothesis rather than a stop).
ANCHOR_REPEAT_THRESHOLD = 2

_LOCAL_PATH_RE = re.compile(
    r"(?:^|[\s\"'(=])/(?:home|Users|tmp|var|etc|opt|root)/"
    r"|^[A-Za-z]:[\\/]")


class CheckpointError(ValueError):
    def __init__(self, errors: Sequence[Mapping[str, str]]):
        self.errors = [dict(e) for e in errors]
        super().__init__("; ".join(
            f"{e['field']}: {e['message']}" for e in self.errors))


def _err(errors, field, code, message):
    errors.append({"field": field, "code": code,
                   "message": message})


def _check_mode(mode):
    if mode not in MODES:
        raise CheckpointError([{
            "field": "mode", "code": "enum",
            "message": f"must be one of {MODES}"}])
    return mode


def _check_str(errors, field, value, *, max_chars, required=True):
    if value is None:
        if required:
            _err(errors, field, "missing", "required string missing")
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
    text = _check_str(errors, field, value, max_chars=MAX_REF_CHARS)
    if text is None:
        return None
    parts = text.replace("\\", "/").split("/")
    if text.startswith(("/", "~")) or ".." in parts:
        _err(errors, field, "not_relative",
             "must be a relative reference without '..'")
        return None
    return text


def hypothesis_errors(hyp, field="hypothesis"):
    errors: list[dict] = []
    if not isinstance(hyp, Mapping):
        _err(errors, field, "type", "must be an object")
        return errors
    for key in hyp:
        if key not in ("hypothesis_id", "text", "status",
                       "evidence_refs"):
            _err(errors, f"{field}.{key}", "unknown_field",
                 "field is not in schema_version 1")
    _check_str(errors, f"{field}.hypothesis_id",
               hyp.get("hypothesis_id"), max_chars=MAX_ID_CHARS)
    _check_str(errors, f"{field}.text", hyp.get("text"),
               max_chars=MAX_TEXT_CHARS)
    if hyp.get("status", "active") not in HYPOTHESIS_STATUSES:
        _err(errors, f"{field}.status", "enum",
             f"must be one of {HYPOTHESIS_STATUSES}")
    refs = hyp.get("evidence_refs") or []
    if not isinstance(refs, (list, tuple)):
        _err(errors, f"{field}.evidence_refs", "type",
             "must be a list")
    else:
        if len(refs) > MAX_EVIDENCE_REFS:
            _err(errors, f"{field}.evidence_refs", "too_many",
                 f"exceeds {MAX_EVIDENCE_REFS}")
        for i, ref in enumerate(refs[:MAX_EVIDENCE_REFS]):
            _check_ref(errors, f"{field}.evidence_refs[{i}]", ref)
    return errors


def checkpoint_errors(record):
    errors: list[dict] = []
    if not isinstance(record, Mapping):
        return [{"field": "checkpoint", "code": "type",
                 "message": "must be an object"}]
    allowed = ("schema_version", "checkpoint_id", "session_id",
               "task_id", "round_index", "intent", "hypotheses",
               "next_step", "ledger_view", "experiment_id")
    for key in record:
        if key not in allowed:
            _err(errors, str(key), "unknown_field",
                 "field is not in schema_version 1")
    if record.get("schema_version") != SCHEMA_VERSION:
        _err(errors, "schema_version", "version",
             f"must be {SCHEMA_VERSION}")
    _check_str(errors, "checkpoint_id",
               record.get("checkpoint_id"), max_chars=MAX_ID_CHARS)
    _check_str(errors, "session_id", record.get("session_id"),
               max_chars=MAX_ID_CHARS)
    _check_str(errors, "task_id", record.get("task_id"),
               max_chars=MAX_ID_CHARS)
    rnd = record.get("round_index")
    if isinstance(rnd, bool) or not isinstance(rnd, int) or rnd < 0:
        _err(errors, "round_index", "range",
             "must be a non-negative int (one follow-up round = "
             "one incremental-evidence injection to next gate "
             "verdict, plan stage B)")
    _check_str(errors, "intent", record.get("intent"),
               max_chars=MAX_INTENT_CHARS)
    _check_str(errors, "next_step", record.get("next_step"),
               max_chars=MAX_NEXT_CHARS)
    _check_str(errors, "experiment_id",
               record.get("experiment_id"), max_chars=MAX_ID_CHARS)
    hyps = record.get("hypotheses")
    if not isinstance(hyps, (list, tuple)):
        _err(errors, "hypotheses", "type", "must be a list")
    else:
        if len(hyps) > MAX_HYPOTHESES:
            _err(errors, "hypotheses", "too_many",
                 f"exceeds {MAX_HYPOTHESES}")
        seen = set()
        for i, hyp in enumerate(hyps[:MAX_HYPOTHESES]):
            errors.extend(hypothesis_errors(
                hyp, f"hypotheses[{i}]"))
            hid = hyp.get("hypothesis_id") \
                if isinstance(hyp, Mapping) else None
            if hid in seen:
                _err(errors, f"hypotheses[{i}].hypothesis_id",
                     "duplicate", "hypothesis_id repeats")
            seen.add(hid)
    view = record.get("ledger_view")
    if not isinstance(view, Mapping):
        _err(errors, "ledger_view", "type",
             "must be the M1 main_session_view object")
    else:
        active = view.get("active")
        if not isinstance(active, list):
            _err(errors, "ledger_view.active", "type",
                 "must be a list")
        elif len(active) > MAX_ACTIVE_SUMMARIES:
            _err(errors, "ledger_view.active", "too_many",
                 "projection exceeds the M1 retention bound")
    return errors


def build_checkpoint(*, session_id, task_id, round_index, intent,
                     hypotheses, next_step, ledger,
                     experiment_id):
    """Round-end checkpoint from the live ledger projection.

    ``ledger`` is a case_ledger.CaseLedger; only its bounded
    main_session_view enters the record (open cases, latest
    summary each, sunk counted) -- never case history."""
    view = ledger.main_session_view()
    body = {
        "schema_version": SCHEMA_VERSION,
        "session_id": session_id,
        "task_id": task_id,
        "round_index": round_index,
        "intent": intent,
        "hypotheses": [{
            "hypothesis_id": h.get("hypothesis_id"),
            "text": h.get("text"),
            "status": h.get("status", "active"),
            "evidence_refs": list(h.get("evidence_refs") or []),
        } for h in hypotheses],
        "next_step": next_step,
        "ledger_view": view,
        "experiment_id": experiment_id,
    }
    digest = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True,
        default=str).encode("utf-8")).hexdigest()[:16]
    record = {"checkpoint_id": f"ckpt_{digest}", **body}
    errors = checkpoint_errors(record)
    if errors:
        raise CheckpointError(errors)
    return record


def project_context(record):
    """Bounded main-session context projection from a checkpoint.

    This is what context assembly injects instead of full history:
    intent, active/excluded hypotheses with refs, open-case
    summaries, next step. Token figure is the chars/4 estimate
    (envelope口径), reported, never enforced here."""
    errors = checkpoint_errors(record)
    if errors:
        raise CheckpointError(errors)
    view = record["ledger_view"]
    projection = {
        "checkpoint_id": record["checkpoint_id"],
        "round_index": record["round_index"],
        "intent": record["intent"],
        "hypotheses": copy.deepcopy(record["hypotheses"]),
        "open_cases": copy.deepcopy(view.get("active") or []),
        "active_count": view.get("active_count", 0),
        "truncated_count": view.get("truncated_count", 0),
        "sunk_count": view.get("sunk_count", 0),
        "pending_triage_count":
            view.get("pending_triage_count", 0),
        "next_step": record["next_step"],
    }
    rendered = json.dumps(projection, ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))
    projection["projection_chars"] = len(rendered)
    projection["projection_tokens_est"] = \
        estimate_tokens_chars4(rendered)
    projection["token_estimate"] = "chars/4"
    return projection


class CheckpointStore:
    """Latest-checkpoint retention + compaction gate.

    Only the latest checkpoint per session is retained for
    projection (retention rule); superseded checkpoints are
    counted, not kept in the projection path. Compaction in
    enforce mode requires a checkpoint at the current round;
    observe reports would_block; off allows and does not meter
    as enforcement."""

    def __init__(self, mode="observe"):
        self.mode = _check_mode(mode)
        self._latest: dict[str, dict] = {}
        self.superseded = 0
        self.compaction_attempts = 0
        self.compaction_blocked = 0
        self.compaction_would_block = 0

    def put(self, record):
        errors = checkpoint_errors(record)
        if errors:
            raise CheckpointError(errors)
        session = record["session_id"]
        prev = self._latest.get(session)
        if prev is not None:
            if record["round_index"] < prev["round_index"]:
                raise CheckpointError([{
                    "field": "round_index", "code": "stale",
                    "message": "checkpoint round goes backwards"}])
            self.superseded += 1
        self._latest[session] = copy.deepcopy(record)
        return record["checkpoint_id"]

    def latest(self, session_id):
        record = self._latest.get(session_id)
        return copy.deepcopy(record) if record else None

    def request_compaction(self, session_id, current_round):
        """Gate: compaction only after a fresh checkpoint."""
        self.compaction_attempts += 1
        record = self._latest.get(session_id)
        fresh = record is not None and \
            record["round_index"] >= current_round
        if self.mode == "off":
            return {"allowed": True, "fresh_checkpoint": fresh,
                    "mode": self.mode}
        if fresh:
            return {"allowed": True, "fresh_checkpoint": True,
                    "checkpoint_id": record["checkpoint_id"],
                    "mode": self.mode}
        if self.mode == "observe":
            self.compaction_would_block += 1
            return {"allowed": True, "fresh_checkpoint": False,
                    "would_block": True, "mode": self.mode}
        self.compaction_blocked += 1
        raise CheckpointError([{
            "field": "checkpoint", "code": "stale_or_missing",
            "message": "compaction requires a checkpoint at "
                       f"round >= {current_round} first"}])

    def metering(self):
        return {
            "mode": self.mode,
            "sessions": len(self._latest),
            "superseded_checkpoints": self.superseded,
            "compaction_attempts": self.compaction_attempts,
            "compaction_blocked": self.compaction_blocked,
            "compaction_would_block":
                self.compaction_would_block,
        }

    def save(self, path):
        text = json.dumps(
            {"schema_version": SCHEMA_VERSION,
             "latest": self._latest},
            ensure_ascii=False, indent=2, sort_keys=True)
        directory = os.path.dirname(os.path.abspath(path))
        tmp = os.path.join(
            directory, f".{os.path.basename(path)}.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        os.replace(tmp, path)

    @classmethod
    def load(cls, path, mode="observe"):
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("schema_version") != SCHEMA_VERSION:
            raise CheckpointError([{
                "field": "schema_version", "code": "version",
                "message": f"must be {SCHEMA_VERSION}"}])
        store = cls(mode=mode)
        for record in (data.get("latest") or {}).values():
            store.put(record)
        return store


class AnchorMonitor:
    """Anchoring countermeasure (P-9): hypothesis registry with
    evidence refs; same failure signature repeating under one
    active hypothesis returns an explicit switch-hypothesis
    prompt and records an inconsistency event. Reusing an
    excluded hypothesis is likewise flagged. The monitor only
    prompts and meters -- it never changes a verdict."""

    def __init__(self, mode="observe",
                 repeat_threshold=ANCHOR_REPEAT_THRESHOLD):
        self.mode = _check_mode(mode)
        if repeat_threshold < 2:
            raise CheckpointError([{
                "field": "repeat_threshold", "code": "range",
                "message": "must be >= 2"}])
        self.repeat_threshold = repeat_threshold
        self._hypotheses: dict[str, dict] = {}
        self._signature_counts: dict[tuple, int] = {}
        self.inconsistency_events: list[dict] = []
        self.prompts_issued = 0
        self.observations = 0

    def register(self, hypothesis):
        errors = hypothesis_errors(hypothesis)
        if errors:
            raise CheckpointError(errors)
        hid = hypothesis["hypothesis_id"]
        if hid in self._hypotheses:
            raise CheckpointError([{
                "field": "hypothesis_id", "code": "duplicate",
                "message": "already registered"}])
        self._hypotheses[hid] = {
            "hypothesis_id": hid,
            "text": hypothesis["text"],
            "status": hypothesis.get("status", "active"),
            "evidence_refs":
                list(hypothesis.get("evidence_refs") or []),
        }
        return hid

    def set_status(self, hypothesis_id, status):
        if status not in HYPOTHESIS_STATUSES:
            raise CheckpointError([{
                "field": "status", "code": "enum",
                "message": f"must be one of "
                           f"{HYPOTHESIS_STATUSES}"}])
        hyp = self._hypotheses.get(hypothesis_id)
        if hyp is None:
            raise CheckpointError([{
                "field": "hypothesis_id", "code": "unknown",
                "message": "not registered"}])
        hyp["status"] = status

    def hypotheses(self):
        return copy.deepcopy(list(self._hypotheses.values()))

    def observe_failure(self, *, signature, hypothesis_id,
                        round_index):
        """Record one gate failure under the hypothesis the main
        session is pursuing. Returns prompt/inconsistency info;
        in off mode records nothing and never prompts."""
        if self.mode == "off":
            return {"prompt": None, "inconsistency": None,
                    "mode": self.mode}
        hyp = self._hypotheses.get(hypothesis_id)
        if hyp is None:
            raise CheckpointError([{
                "field": "hypothesis_id", "code": "unknown",
                "message": "failure attributed to an "
                           "unregistered hypothesis"}])
        if not signature or not isinstance(signature, str):
            raise CheckpointError([{
                "field": "signature", "code": "missing",
                "message": "failure signature required"}])
        self.observations += 1
        key = (signature, hypothesis_id)
        self._signature_counts[key] = \
            self._signature_counts.get(key, 0) + 1
        count = self._signature_counts[key]
        inconsistency = None
        prompt = None
        if hyp["status"] == "excluded":
            inconsistency = {
                "kind": "excluded_hypothesis_reused",
                "signature": signature,
                "hypothesis_id": hypothesis_id,
                "round_index": round_index,
            }
            prompt = (
                f"Hypothesis {hypothesis_id} was already "
                "excluded; do not pursue it again. Register a "
                "new hypothesis with evidence refs.")
        elif count >= self.repeat_threshold:
            inconsistency = {
                "kind": "same_signature_repeat",
                "signature": signature,
                "hypothesis_id": hypothesis_id,
                "count": count,
                "round_index": round_index,
            }
            prompt = (
                f"Same failure signature {count} times under "
                f"hypothesis {hypothesis_id}. Change hypothesis "
                "instead of repeating the same fix; check the "
                "excluded-hypothesis list and evidence refs "
                "before dispatching another repair.")
        if inconsistency is not None:
            self.inconsistency_events.append(inconsistency)
            self.prompts_issued += 1
        return {
            "prompt": prompt,
            "inconsistency": inconsistency,
            "signature_count": count,
            "excluded_hypotheses": [
                h["hypothesis_id"]
                for h in self._hypotheses.values()
                if h["status"] == "excluded"],
            "mode": self.mode,
        }

    def metering(self):
        return {
            "mode": self.mode,
            "hypotheses": len(self._hypotheses),
            "observations": self.observations,
            "prompts_issued": self.prompts_issued,
            "inconsistency_events":
                len(self.inconsistency_events),
            "inconsistency_kinds": sorted({
                e["kind"] for e in self.inconsistency_events}),
        }
