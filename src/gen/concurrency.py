"""Multi-agent orchestration M4: concurrency tokens + queue priority.

Deterministic only (pure stdlib, no model calls, no threads), same
discipline as envelope.py (M0) / case_ledger.py (M1) / review.py
(M2) / debug_agent.py (M3): versioned records, structured errors,
unknown-field rejection, caps rejected never silently truncated.
Time is injected (``now`` seconds, any monotonic clock) so lease
expiry and queue-wait metering are testable without sleeping.

Design section 6 + M4 acceptance (section 9) + high-3 absorption:

- tokens are KV-weighted, not agent counts: a task's weight is its
  estimated peak context (default: its budget-tier cap, lookup
  32K / locate 64K / debug 128K from envelope.BUDGET_TIERS);
- effective capacity = declared total KV budget minus reserves for
  the main session, gen_gate/simrun and external team load. 512K
  is the single-request cap, not total KV capacity: the total is a
  declared, to-be-measured input, never assumed here. Discrete
  initial档 (1/2/3 debug-tier units) are offered as presets only;
  which档 the dual-card site sustains is a site measurement, and
  cloud concurrency 4 does not map to local;
- leases carry expiry, renewal and lost-lease reclaim (expire());
- queue priority repair > generate > debug > review. Review is
  advisory and must not block the verdict chain: a queued
  repair/generate/debug task that cannot fit only because of
  running review leases preempts (revokes + requeues) the youngest
  review leases until it fits;
- same case_id tasks never run concurrently (two repair agents
  must not edit the same artifacts); a case-blocked task is
  skipped, not head-of-line blocking other cases;
- queue_wait_s is metered per admission (envelope metering field),
  p95 queue delay / peak admitted weight / expiries / preemptions
  are reported, and rollback_assessment() checks declared
  thresholds (p95 queue, KV eviction/OOM events, wall-clock
  degradation vs a declared baseline) and recommends stepping
  down a档. No baseline -> no fabricated degradation ratio.

observe-only is the default (design section 9): every task is
admitted immediately and the scheduler only records what would
have queued / exceeded capacity. Hard enforcement is opt-in
(mode="enforce").

M4 scope only: no real harness/GPU wiring (who calls enqueue /
release, and the true total-KV number, are site integration and
measurement), no verdict change -- scheduling never produces or
alters a verdict, failure_class or case state. Scripted tests
prove admission/queue/lease discipline only, not dual-card
wall-clock degradation, which needs site measurement.
"""
from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .envelope import BUDGET_TIERS

SCHEMA_VERSION = 1
# Design section 6 queue priority; lower number runs first.
ROLE_PRIORITY = {"repair": 0, "generate": 1, "debug": 2, "review": 3}
ROLES = tuple(ROLE_PRIORITY)
MODES = ("observe_only", "enforce")
# Single-request context cap (local qwen口径); a task weight above
# this is a declaration error, not a queueing problem.
MAX_TASK_WEIGHT_TOKENS = 512 * 1024
MAX_ID_CHARS = 128
DEFAULT_LEASE_TTL_S = 1200.0     # step wall-clock hard kill口径
# Discrete initial档 presets, in debug-tier (128K) units of
# *effective* capacity. Presets only: site capacity must be
# measured (design high-3), these numbers assert nothing.
CAPACITY_PRESETS = {1: 1 * BUDGET_TIERS["debug"],
                    2: 2 * BUDGET_TIERS["debug"],
                    3: 3 * BUDGET_TIERS["debug"]}
RESERVE_KEYS = ("main_session", "gate", "external_team")
EVENT_KINDS = ("kv_eviction", "oom")
# Declared rollback thresholds (defaults; site calibration pending).
DEFAULT_THRESHOLDS = {"p95_queue_wait_s": 600.0,
                      "kv_events": 1,
                      "wall_clock_degradation_ratio": 1.5}


class ConcurrencyError(ValueError):
    """Structured validation failure; .errors mirrors envelope style."""

    def __init__(self, errors: Sequence[Mapping[str, Any]]):
        self.errors = [dict(e) for e in errors]
        super().__init__("; ".join(
            f"{e['field']}: {e['message']}" for e in self.errors))


def _err(errors, field, code, message):
    errors.append({"field": field, "code": code, "message": message})


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) \
        and math.isfinite(value)


def capacity_errors(total_kv_tokens, reserves) -> list[dict]:
    """Validate a declared capacity; returns structured errors."""
    errors: list[dict] = []
    if not _is_number(total_kv_tokens) or total_kv_tokens <= 0:
        _err(errors, "total_kv_tokens", "range",
             "must be a positive number (declared total KV budget "
             "in tokens; 512K single-request cap is not capacity)")
    if reserves is None:
        reserves = {}
    if not isinstance(reserves, Mapping):
        _err(errors, "reserves", "type", "must be a mapping")
        return errors
    for key in reserves:
        if key not in RESERVE_KEYS:
            _err(errors, f"reserves.{key}", "unknown_field",
                 f"must be one of {RESERVE_KEYS}")
    reserve_total = 0
    for key in RESERVE_KEYS:
        value = reserves.get(key, 0)
        if not _is_number(value) or value < 0:
            _err(errors, f"reserves.{key}", "range",
                 "must be a non-negative number")
        else:
            reserve_total += value
    if not errors and reserve_total >= total_kv_tokens:
        _err(errors, "reserves", "range",
             "reserves must leave positive effective capacity")
    return errors


def task_weight(tier: str = "debug",
                est_peak_context=None) -> int:
    """KV weight of a task: declared estimate or tier cap."""
    if tier not in BUDGET_TIERS:
        raise ConcurrencyError([{
            "field": "tier", "code": "enum",
            "message": f"must be one of {tuple(BUDGET_TIERS)}"}])
    if est_peak_context is None:
        return BUDGET_TIERS[tier]
    if not _is_number(est_peak_context) or est_peak_context <= 0 \
            or est_peak_context > MAX_TASK_WEIGHT_TOKENS:
        raise ConcurrencyError([{
            "field": "est_peak_context", "code": "range",
            "message": f"must be in (0, {MAX_TASK_WEIGHT_TOKENS}]"}])
    return int(est_peak_context)


def _p95(values: Sequence[float]):
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return ordered[rank - 1]


class TokenScheduler:
    """KV-weighted token scheduler with priority queue and leases."""

    def __init__(self, total_kv_tokens, reserves=None,
                 mode: str = "observe_only",
                 lease_ttl_s: float = DEFAULT_LEASE_TTL_S,
                 thresholds=None):
        errors = capacity_errors(total_kv_tokens, reserves)
        if mode not in MODES:
            _err(errors, "mode", "enum", f"must be one of {MODES}")
        if not _is_number(lease_ttl_s) or lease_ttl_s <= 0:
            _err(errors, "lease_ttl_s", "range", "must be positive")
        merged = dict(DEFAULT_THRESHOLDS)
        if thresholds is not None:
            if not isinstance(thresholds, Mapping):
                _err(errors, "thresholds", "type", "must be a mapping")
            else:
                for key, value in thresholds.items():
                    if key not in DEFAULT_THRESHOLDS:
                        _err(errors, f"thresholds.{key}",
                             "unknown_field",
                             f"must be one of "
                             f"{tuple(DEFAULT_THRESHOLDS)}")
                    elif not _is_number(value) or value < 0:
                        _err(errors, f"thresholds.{key}", "range",
                             "must be a non-negative number")
                    else:
                        merged[key] = value
        if errors:
            raise ConcurrencyError(errors)
        self.total_kv_tokens = int(total_kv_tokens)
        self.reserves = {k: int((reserves or {}).get(k, 0))
                         for k in RESERVE_KEYS}
        self.mode = mode
        self.lease_ttl_s = float(lease_ttl_s)
        self.thresholds = merged
        self._seq = 0
        self._lease_seq = 0
        self._queue: list[dict] = []      # waiting task records
        self._running: dict[str, dict] = {}   # lease_id -> record
        self._finished: list[dict] = []   # released/expired/cancelled
        self._events: list[dict] = []
        self._peak_admitted_weight = 0
        self._preemptions = 0
        self._expiries = 0

    # -- capacity -------------------------------------------------
    def effective_capacity(self) -> int:
        return self.total_kv_tokens - sum(self.reserves.values())

    def admitted_weight(self) -> int:
        return sum(r["weight"] for r in self._running.values())

    # -- admission ------------------------------------------------
    def enqueue(self, task_id, role, now, attempt: int = 1,
                case_id=None, tier: str = "debug",
                est_peak_context=None) -> dict:
        """Queue a task and admit whatever now fits, by priority.

        Returns the task record: status running (with lease_id and
        queue_wait_s) or queued. Duplicate task_id+attempt among
        queued/running is rejected (idempotency, design high-4).
        """
        errors: list[dict] = []
        if not isinstance(task_id, str) or not task_id \
                or len(task_id) > MAX_ID_CHARS:
            _err(errors, "task_id", "type",
                 f"must be a non-empty string <= {MAX_ID_CHARS} chars")
        if role not in ROLE_PRIORITY:
            _err(errors, "role", "enum", f"must be one of {ROLES}")
        if not isinstance(attempt, int) or isinstance(attempt, bool) \
                or attempt < 1:
            _err(errors, "attempt", "range", "must be an integer >= 1")
        if case_id is not None and (not isinstance(case_id, str)
                                    or not case_id
                                    or len(case_id) > MAX_ID_CHARS):
            _err(errors, "case_id", "type",
                 f"must be null or a non-empty string "
                 f"<= {MAX_ID_CHARS} chars")
        if not _is_number(now):
            _err(errors, "now", "type", "must be a finite number")
        if errors:
            raise ConcurrencyError(errors)
        weight = task_weight(tier, est_peak_context)
        if self.mode == "enforce" and weight > self.effective_capacity():
            # Would queue forever: declaration/capacity error, fail
            # loudly instead of deadlocking the queue.
            raise ConcurrencyError([{
                "field": "est_peak_context", "code": "range",
                "message": f"weight {weight} exceeds effective "
                           f"capacity {self.effective_capacity()}; "
                           "it could never be admitted"}])
        for record in list(self._queue) + list(self._running.values()):
            if record["task_id"] == task_id \
                    and record["attempt"] == attempt:
                raise ConcurrencyError([{
                    "field": "task_id", "code": "duplicate",
                    "message": f"{task_id}+attempt {attempt} already "
                               f"{record['status']}"}])
        self._seq += 1
        record = {
            "schema_version": SCHEMA_VERSION,
            "task_id": task_id, "attempt": attempt, "role": role,
            "case_id": case_id, "tier": tier, "weight": weight,
            "status": "queued", "seq": self._seq,
            "enqueued_at": float(now), "admitted_at": None,
            "queue_wait_s": None, "lease_id": None,
            "lease_expires_at": None, "preemptions": 0,
            "would_have_queued": False,
        }
        self._queue.append(record)
        self._schedule(float(now))
        return dict(record)

    def _case_running(self, case_id) -> bool:
        return case_id is not None and any(
            r["case_id"] == case_id for r in self._running.values())

    def _fits(self, record) -> bool:
        return self.admitted_weight() + record["weight"] \
            <= self.effective_capacity()

    def _admit(self, record, now):
        self._queue.remove(record)
        self._lease_seq += 1
        record["status"] = "running"
        record["admitted_at"] = now
        record["queue_wait_s"] = now - record["enqueued_at"]
        record["lease_id"] = f"lease-{self._lease_seq}"
        record["lease_expires_at"] = now + self.lease_ttl_s
        self._running[record["lease_id"]] = record
        self._peak_admitted_weight = max(
            self._peak_admitted_weight, self.admitted_weight())

    def _schedule(self, now):
        if self.mode == "observe_only":
            for record in list(self._queue):
                record["would_have_queued"] = \
                    self._case_running(record["case_id"]) \
                    or not self._fits(record)
                self._admit(record, now)
            return
        while True:
            eligible = [r for r in self._queue
                        if not self._case_running(r["case_id"])]
            if not eligible:
                return
            eligible.sort(key=lambda r: (ROLE_PRIORITY[r["role"]],
                                         r["seq"]))
            admitted = False
            for record in eligible:
                if self._fits(record):
                    self._admit(record, now)
                    admitted = True
                    break
                if record["role"] != "review" \
                        and self._preempt_reviews_for(record, now):
                    self._admit(record, now)
                    admitted = True
                    break
            if not admitted:
                return

    def _preempt_reviews_for(self, record, now) -> bool:
        """Revoke youngest review leases until record fits.

        Only if revoking reviews alone makes it fit; partial
        preemption that still cannot admit is not done.
        """
        reviews = sorted(
            (r for r in self._running.values() if r["role"] == "review"),
            key=lambda r: r["seq"], reverse=True)
        freed = 0
        victims = []
        for review in reviews:
            if self.admitted_weight() - freed + record["weight"] \
                    <= self.effective_capacity():
                break
            victims.append(review)
            freed += review["weight"]
        if self.admitted_weight() - freed + record["weight"] \
                > self.effective_capacity():
            return False
        for review in victims:
            del self._running[review["lease_id"]]
            review["status"] = "queued"
            review["lease_id"] = None
            review["lease_expires_at"] = None
            review["admitted_at"] = None
            review["queue_wait_s"] = None
            # Queue wait restarts from preemption; preemption count
            # and total wait stay visible in metrics.
            review["enqueued_at"] = now
            review["preemptions"] += 1
            self._preemptions += 1
            self._queue.append(review)
        return True

    # -- lease lifecycle ------------------------------------------
    def renew(self, lease_id, now) -> dict:
        record = self._running.get(lease_id)
        if record is None:
            raise ConcurrencyError([{
                "field": "lease_id", "code": "unknown",
                "message": f"no running lease {lease_id!r}"}])
        record["lease_expires_at"] = float(now) + self.lease_ttl_s
        return dict(record)

    def release(self, lease_id, now, wall_clock_s=None,
                actual_peak_context=None) -> dict:
        """Finish a running task, free its weight, admit queued."""
        record = self._running.pop(lease_id, None)
        if record is None:
            raise ConcurrencyError([{
                "field": "lease_id", "code": "unknown",
                "message": f"no running lease {lease_id!r}"}])
        record["status"] = "released"
        record["released_at"] = float(now)
        record["hold_s"] = float(now) - record["admitted_at"]
        if wall_clock_s is not None:
            if not _is_number(wall_clock_s) or wall_clock_s < 0:
                raise ConcurrencyError([{
                    "field": "wall_clock_s", "code": "range",
                    "message": "must be a non-negative number"}])
            record["wall_clock_s"] = float(wall_clock_s)
        if actual_peak_context is not None:
            if not _is_number(actual_peak_context) \
                    or actual_peak_context < 0:
                raise ConcurrencyError([{
                    "field": "actual_peak_context", "code": "range",
                    "message": "must be a non-negative number"}])
            record["actual_peak_context"] = int(actual_peak_context)
            # Estimate discipline signal: actual over the admitted
            # weight means the KV accounting under-reserved.
            record["weight_overrun"] = \
                int(actual_peak_context) > record["weight"]
        self._finished.append(record)
        self._schedule(float(now))
        return dict(record)

    def expire(self, now) -> list[dict]:
        """Reclaim lost leases (no renewal before expiry)."""
        expired = [r for r in self._running.values()
                   if r["lease_expires_at"] <= float(now)]
        for record in expired:
            del self._running[record["lease_id"]]
            record["status"] = "expired"
            record["released_at"] = float(now)
            self._expiries += 1
            self._finished.append(record)
        if expired:
            self._schedule(float(now))
        return [dict(r) for r in expired]

    def cancel(self, task_id, now, attempt: int = 1) -> dict:
        for record in list(self._queue):
            if record["task_id"] == task_id \
                    and record["attempt"] == attempt:
                self._queue.remove(record)
                record["status"] = "cancelled"
                record["released_at"] = float(now)
                self._finished.append(record)
                return dict(record)
        for lease_id, record in list(self._running.items()):
            if record["task_id"] == task_id \
                    and record["attempt"] == attempt:
                return self.release(lease_id, now)
        raise ConcurrencyError([{
            "field": "task_id", "code": "unknown",
            "message": f"no queued/running {task_id}+attempt {attempt}"}])

    # -- metering / rollback --------------------------------------
    def record_event(self, kind, now) -> dict:
        if kind not in EVENT_KINDS:
            raise ConcurrencyError([{
                "field": "kind", "code": "enum",
                "message": f"must be one of {EVENT_KINDS}"}])
        event = {"kind": kind, "at": float(now)}
        self._events.append(event)
        return dict(event)

    def metrics(self, now=None) -> dict:
        waits = [r["queue_wait_s"] for r in
                 list(self._running.values()) + self._finished
                 if r.get("queue_wait_s") is not None]
        by_role: dict[str, dict] = {}
        for role in ROLES:
            role_waits = [r["queue_wait_s"] for r in
                          list(self._running.values()) + self._finished
                          if r["role"] == role
                          and r.get("queue_wait_s") is not None]
            by_role[role] = {"admitted": len(role_waits),
                             "p95_queue_wait_s": _p95(role_waits)}
        queued = sorted(self._queue,
                        key=lambda r: (ROLE_PRIORITY[r["role"]],
                                       r["seq"]))
        return {
            "mode": self.mode,
            "effective_capacity": self.effective_capacity(),
            "admitted_weight": self.admitted_weight(),
            "peak_admitted_weight": self._peak_admitted_weight,
            "running": len(self._running),
            "queued": len(self._queue),
            "queued_task_ids": [r["task_id"] for r in queued],
            "p95_queue_wait_s": _p95(waits),
            "by_role": by_role,
            "preemptions": self._preemptions,
            "expiries": self._expiries,
            "kv_events": len(self._events),
            "weight_overruns": sum(
                1 for r in self._finished if r.get("weight_overrun")),
            "would_have_queued": sum(
                1 for r in list(self._running.values())
                + self._finished if r.get("would_have_queued")),
        }

    def rollback_assessment(self, baseline_wall_clock_s=None) -> dict:
        """Check declared thresholds; recommend stepping down a档.

        Degradation is only computed against a declared baseline
        (median released wall_clock_s / baseline); without one the
        ratio is None, never fabricated.
        """
        m = self.metrics()
        breaches = []
        if m["p95_queue_wait_s"] is not None and \
                m["p95_queue_wait_s"] > self.thresholds["p95_queue_wait_s"]:
            breaches.append("p95_queue_wait_s")
        if m["kv_events"] >= self.thresholds["kv_events"] \
                and self.thresholds["kv_events"] > 0:
            breaches.append("kv_events")
        ratio = None
        walls = sorted(r["wall_clock_s"] for r in self._finished
                       if r.get("wall_clock_s") is not None)
        if walls and baseline_wall_clock_s:
            median = walls[len(walls) // 2] if len(walls) % 2 \
                else (walls[len(walls) // 2 - 1]
                      + walls[len(walls) // 2]) / 2
            ratio = median / baseline_wall_clock_s
            if ratio > self.thresholds["wall_clock_degradation_ratio"]:
                breaches.append("wall_clock_degradation_ratio")
        return {"rollback_recommended": bool(breaches),
                "breaches": breaches,
                "p95_queue_wait_s": m["p95_queue_wait_s"],
                "kv_events": m["kv_events"],
                "wall_clock_degradation_ratio": ratio,
                "thresholds": dict(self.thresholds)}

    # -- checkpoint ------------------------------------------------
    def snapshot(self) -> dict:
        """JSON-able checkpoint; restore() requeues in-flight work.

        Restart口径 (design section 6): in-flight tasks are rerun,
        not silently resumed -- restored running records return to
        the queue with their preemption count, leases do not
        survive a restart.
        """
        return {"schema_version": SCHEMA_VERSION,
                "total_kv_tokens": self.total_kv_tokens,
                "reserves": dict(self.reserves), "mode": self.mode,
                "lease_ttl_s": self.lease_ttl_s,
                "thresholds": dict(self.thresholds),
                "seq": self._seq, "lease_seq": self._lease_seq,
                "queue": [dict(r) for r in self._queue],
                "running": [dict(r) for r in self._running.values()],
                "events": [dict(e) for e in self._events]}

    @classmethod
    def restore(cls, snapshot: Mapping[str, Any],
                now) -> "TokenScheduler":
        if snapshot.get("schema_version") != SCHEMA_VERSION:
            raise ConcurrencyError([{
                "field": "schema_version", "code": "version",
                "message": f"must be {SCHEMA_VERSION}"}])
        sched = cls(snapshot["total_kv_tokens"],
                    reserves=snapshot.get("reserves"),
                    mode=snapshot.get("mode", "observe_only"),
                    lease_ttl_s=snapshot.get(
                        "lease_ttl_s", DEFAULT_LEASE_TTL_S),
                    thresholds=snapshot.get("thresholds"))
        sched._seq = int(snapshot.get("seq", 0))
        sched._lease_seq = int(snapshot.get("lease_seq", 0))
        sched._events = [dict(e) for e in snapshot.get("events", [])]
        for record in snapshot.get("queue", []):
            sched._queue.append(dict(record))
        for record in snapshot.get("running", []):
            record = dict(record)
            record["status"] = "queued"
            record["lease_id"] = None
            record["lease_expires_at"] = None
            record["admitted_at"] = None
            record["queue_wait_s"] = None
            record["enqueued_at"] = float(now)
            sched._queue.append(record)
        sched._schedule(float(now))
        return sched
