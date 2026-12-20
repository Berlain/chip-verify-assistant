"""Task-level budget accounting, state and stop enforcement.

Stage 6 recorded round counts, failure signatures and total tokens
observe-only. Debug-loop A5 (docs/debug-loop-design.md section 5) turns
the reference values (debug 20 rounds / locate 10 rounds, same signature
3 rounds in a row, 2M total tokens, 3 consecutive sim timeouts, plus
single-round sim/tool caps) into real stopping: ``evaluate_stop`` is a
deterministic pure function over task state -- never a model judgement --
the harness loop controller executes the stop at a round boundary via
``task_check_stop`` (MCP/CLI), and pack/sim_run refuse new work with
``budget_exhausted`` once a limit is reached. Thresholds are configurable
in configs/budget.toml ``[stop]`` (or ``VERIF_STOP_ENABLED=off`` to fall
back to stage-6 observe-only during site calibration); changing a
threshold never requires a code change.

Resume is deliberately not a model tool (review H4): there is no MCP
``task_resume`` and it is absent from the SKILL tool list. Only the CLI /
out-of-band human path (``TaskStore.resume`` via ``--task-resume``) can
grant extra quota, recording who, how many times and why; a resume never
resets the same-signature count (decision D6), it only raises limits.

Two ledgers (review M1): the stop decision reads the harness total-token
ledger stored in task state (``harness_ledger``, written at round
boundaries by deterministic code / the harness CLI), never the pack
accounting JSONL, which stays audit/calibration input. If rounds exist
but no harness ledger was written, ``task_check_stop`` errors explicitly
instead of substituting the pack ledger.

State lives in data/tasks/<task_id>.json (decision 7: not
version-controlled, see .gitignore), one file per long-running task:
goal, tier, tried/rejected approaches, current failure signature, next
step, per-round usage and verification-memory references. This is the
single-task layer of the three-layer memory split (design 10.4); the
domain layer stays in verification memory behind the MCP tools, and the
model only produces structured deltas -- it never edits the state file
directly. Writes are atomic (temp file + rename); a corrupt state file
is an explicit error, never silently overwritten.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .chunk import estimate_tokens

TASK_SCHEMA = "verif-task/1"
TASK_STATUSES = ("active", "done", "abandoned")
ROUND_RESULTS = ("packed", "pass", "fail", "unknown")
# Reference values (design 10.2 / debug-loop section 5). These are the
# code defaults; configs/budget.toml [stop] overrides them per site.
ROUND_BUDGETS: dict[str, int | None] = {"lookup": None, "locate": 10, "debug": 20}
NO_PROGRESS_ROUNDS = 3
TOKEN_BUDGET = 2_000_000
SIM_CONSECUTIVE_TIMEOUTS = 3
# Single-round reference values set at A5 (design section 5: "reference
# values are set when A5 lands and written into config"). Generous on
# purpose -- calibration before tightening. configs/regress.toml
# [limits] overrides the sim ones when set there.
SIM_RUNS_PER_ROUND = 8
SIM_SECONDS_TOTAL = 1800.0
TOOL_CALLS_PER_ROUND = 64
ENV_TASKS_DIR = "VERIF_TASKS_DIR"

_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_LINE_SUFFIX_RE = re.compile(r":\d+(?:-\d+)?$")
_TIMESTAMP_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[ t]\d{2}:\d{2}(?::\d{2})?\b|\b\d{2}:\d{2}:\d{2}\b")
_HEX_RE = re.compile(r"\b0x[0-9a-f]+\b")
_WS_RE = re.compile(r"\s+")


class TaskError(ValueError):
    """Invalid task id / state / delta; message names the problem."""


class BudgetExhaustedError(TaskError):
    """A single-round sim limit would be exceeded (debug loop H5).

    Carries the usage/limit numbers so callers can return them without
    re-reading state. Raised before anything runs: reserve-then-run,
    never run-then-judge.
    """

    def __init__(self, message: str, info: dict[str, Any]) -> None:
        super().__init__(message)
        self.info = info


def validate_task_id(task_id: Any) -> str:
    tid = str(task_id or "").strip()
    if not _TASK_ID_RE.match(tid) or ".." in tid:
        raise TaskError(
            f"invalid task_id: {task_id!r} (expected 1-64 chars of "
            "letters, digits, '.', '_' or '-', starting alphanumeric)")
    return tid


def default_tasks_dir() -> Path:
    raw = os.environ.get(ENV_TASKS_DIR, "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(__file__).resolve().parents[2] / "data" / "tasks"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm_text(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = _TIMESTAMP_RE.sub(" ", text)
    text = _HEX_RE.sub("0x", text)
    text = re.sub(r"\bline\s*:?\s*\d+\b", " ", text)
    text = re.sub(r":\d+(?:-\d+)?\b", "", text)  # line numbers are volatile
    return _WS_RE.sub(" ", text).strip(" .;,")


def _norm_path(value: Any) -> str:
    path = str(value or "").strip().replace("\\", "/")
    path = _LINE_SUFFIX_RE.sub("", path)
    return _WS_RE.sub(" ", path).strip()


def _norm_class(value: Any) -> str:
    """Failure class from a string, list, or FailureClass-shaped record."""
    if value is None:
        return ""
    if isinstance(value, Mapping):
        classes = value.get("classes") or []
        if classes:
            return ",".join(sorted(_norm_text(c) for c in classes if c))
        return _norm_text(value.get("phase") or value.get("fingerprint") or "")
    if isinstance(value, (list, tuple)):
        return ",".join(sorted(_norm_text(v) for v in value if v))
    return _norm_text(value)


def _parse_json_delta(field: str, text: str) -> Any:
    """Parse a JSON-object/array string delta; bad JSON errors by field.

    Models sometimes send tried/rejected as a JSON-encoded string
    instead of an object (seen in the 2026-12-16 dsh debug loop test).
    Accept and parse it; a string that looks like JSON but does not
    parse is an explicit error naming the field, never stored as text.
    """
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TaskError(
            f"{field} looks like JSON but does not parse: {exc}; send an "
            'object like {"approach": "..."} or plain text') from exc


def _delta_rows(field: str, value: Any) -> list[Any]:
    """Normalise a tried/rejected delta to a list of raw rows.

    Accepts an object, an array of objects/text, a JSON string of
    either, or plain text (one approach). Anything else errors.
    """
    if isinstance(value, Mapping):
        return [value]
    if isinstance(value, (list, tuple)):
        rows: list[Any] = []
        for item in value:
            rows.extend(_delta_rows(field, item))
        return rows
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text[0] in "{[":
            return _delta_rows(field, _parse_json_delta(field, text))
        return [text]
    raise TaskError(
        f"{field} must be an object, an array, a JSON string or plain "
        f"text, got {type(value).__name__}")


def _approach_of(field: str, row: Any) -> tuple[str, Mapping[str, Any]]:
    """(approach text, source mapping) for one tried/rejected row."""
    if isinstance(row, str):
        return row.strip(), {}
    if isinstance(row, Mapping):
        approach = str(row.get("approach") or row.get("summary") or "").strip()
        # Legacy degradation: a JSON string stored as the approach text.
        if approach[:1] in ("{", "["):
            try:
                parsed = json.loads(approach)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, Mapping) and (
                    parsed.get("approach") or parsed.get("summary")):
                merged = {**parsed, **{k: v for k, v in row.items()
                                        if k not in ("approach", "summary")
                                        and v not in ("", None)}}
                return str(parsed.get("approach")
                           or parsed.get("summary")).strip(), merged
        return approach, row
    raise TaskError(
        f"{field} entries must be objects or text, "
        f"got {type(row).__name__}")


def normalize_tried(value: Any, *, round_no: int = 0) -> list[dict[str, Any]]:
    entries = []
    for row in _delta_rows("tried", value):
        approach, src = _approach_of("tried", row)
        if not approach:
            raise TaskError("tried.approach is required")
        entries.append({
            "approach": approach,
            "result": str(src.get("result") or "unknown"),
            "round": int(src.get("round") or round_no),
        })
    return entries


def normalize_rejected(value: Any) -> list[dict[str, Any]]:
    entries = []
    for row in _delta_rows("rejected", value):
        approach, src = _approach_of("rejected", row)
        if not approach:
            raise TaskError("rejected.approach is required")
        entries.append({
            "approach": approach,
            "reason": str(src.get("reason") or "").strip(),
        })
    return entries


def _compat_rows(state: dict[str, Any]) -> None:
    """Convert legacy text-form tried/rejected rows on read.

    State files written before tolerant parsing may hold plain strings
    or JSON strings stored as approach text with an empty reason.
    Reading converts them to structured rows; the next save persists
    the converted form. Unparseable legacy text stays as approach text
    (read path never errors on old files).
    """
    for field, normalize in (("tried", normalize_tried),
                             ("rejected", normalize_rejected)):
        rows = state.get(field) or []
        converted: list[dict[str, Any]] = []
        for row in rows:
            try:
                converted.extend(normalize(row))
            except TaskError:
                converted.append(
                    {"approach": str(row), "result": "unknown", "round": 0}
                    if field == "tried" else
                    {"approach": str(row), "reason": ""})
        state[field] = converted


def failure_signature(
    *,
    tool: str = "",
    failure_class: Any = None,
    key_error: str = "",
    path: str = "",
) -> str:
    """Deterministic failure signature (design 10.2).

    Tool + failure class + first key error/assertion + path. Line
    numbers, timestamps and hex addresses are stripped, so the same
    failure next round produces the same signature; a moved failure
    point produces a different one and resets the no-progress count.
    """
    parts = []
    if _norm_text(tool):
        parts.append(f"tool={_norm_text(tool)}")
    if _norm_class(failure_class):
        parts.append(f"class={_norm_class(failure_class)}")
    if _norm_text(key_error):
        parts.append(f"error={_norm_text(key_error)}")
    if _norm_path(path):
        parts.append(f"path={_norm_path(path)}")
    if not parts:
        raise TaskError(
            "failure signature needs at least one of tool, failure_class, "
            "key_error or path")
    return "|".join(parts)


def signature_from_parsed_log(parsed: Any) -> str:
    """Signature from a parsed log, reusing the existing failure class."""
    from .logs import classify_parsed_log

    klass = classify_parsed_log(parsed)
    key = klass.event_ids[0] if klass.event_ids else klass.fingerprint
    path = ""
    if klass.source_citations:
        path = klass.source_citations[0]
    elif getattr(parsed, "source_path", ""):
        path = parsed.source_path
    return failure_signature(
        tool=getattr(parsed, "tool_name", "") or getattr(parsed, "kind", ""),
        failure_class=klass.to_record(),
        key_error=key,
        path=path,
    )


# --- Stop enforcement (debug-loop A5, design section 5) ---
#
# evaluate_stop is the single deterministic judge. It reads task state
# only; the model never decides whether to stop, and model-reported
# round/token numbers are never the input (rounds and the harness
# ledger are written by deterministic code / the harness loop).

def _positive_or_none(value: Any, field_name: str, *, integer: bool = True):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TaskError(f"{field_name}: expected a positive number or "
                        f"None, got {value!r}")
    if value <= 0:
        raise TaskError(f"{field_name}: must be positive (or None to "
                        f"disable the dimension), got {value!r}")
    return int(value) if integer else float(value)


@dataclass(frozen=True)
class StopLimits:
    """Configurable stop thresholds; None disables one dimension.

    Defaults are the design reference values. ``enabled=False`` is the
    calibration-period switch: accounting and markers continue exactly
    as in stage 6, nothing is refused.
    """

    enabled: bool = True
    lookup_rounds: int | None = None
    locate_rounds: int | None = 10
    debug_rounds: int | None = 20
    no_progress_rounds: int | None = NO_PROGRESS_ROUNDS
    total_tokens: int | None = TOKEN_BUDGET
    # Metering basis for the total_tokens dimension. "total" (default,
    # legacy) compares the harness total including cache read.
    # "non_cache" excludes cache-read tokens when the harness ledger
    # carries the split: cache read was 91-94% of the B3e/L2L3 ledger,
    # so the total mostly rationed cache hits. Opt-in via config;
    # the A5 enabled default and thresholds are unchanged.
    token_basis: str = "total"
    sim_consecutive_timeouts: int | None = SIM_CONSECUTIVE_TIMEOUTS
    sim_runs_per_round: int | None = SIM_RUNS_PER_ROUND
    sim_seconds_total: float | None = SIM_SECONDS_TOTAL
    tool_calls_per_round: int | None = TOOL_CALLS_PER_ROUND

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise TaskError(f"stop.enabled: expected a boolean, "
                            f"got {self.enabled!r}")
        for name in ("lookup_rounds", "locate_rounds", "debug_rounds",
                     "no_progress_rounds", "total_tokens",
                     "sim_consecutive_timeouts", "sim_runs_per_round",
                     "tool_calls_per_round"):
            object.__setattr__(self, name, _positive_or_none(
                getattr(self, name), f"stop.{name}"))
        object.__setattr__(self, "sim_seconds_total", _positive_or_none(
            self.sim_seconds_total, "stop.sim_seconds_total",
            integer=False))
        if self.token_basis not in ("total", "non_cache"):
            raise TaskError(
                f"stop.token_basis: expected 'total' or 'non_cache', "
                f"got {self.token_basis!r}")

    def round_budget(self, tier: str) -> int | None:
        return {"lookup": self.lookup_rounds,
                "locate": self.locate_rounds,
                "debug": self.debug_rounds}.get(tier)

    def to_record(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "round_budgets": {"lookup": self.lookup_rounds,
                              "locate": self.locate_rounds,
                              "debug": self.debug_rounds},
            "no_progress_rounds": self.no_progress_rounds,
            "total_tokens": self.total_tokens,
            "token_basis": self.token_basis,
            "sim_consecutive_timeouts": self.sim_consecutive_timeouts,
            "sim_runs_per_round": self.sim_runs_per_round,
            "sim_seconds_total": self.sim_seconds_total,
            "tool_calls_per_round": self.tool_calls_per_round,
        }


DEFAULT_STOP_LIMITS = StopLimits()


def _grant_totals(state: Mapping[str, Any]) -> dict[str, int]:
    """Summed human resume grants (quota only; counts never reset, D6)."""
    totals = {"rounds": 0, "tokens": 0, "no_progress_rounds": 0,
              "sim_timeouts": 0}
    for row in state.get("resume_grants") or []:
        if not isinstance(row, Mapping):
            continue
        grants = row.get("grants") or {}
        for key in totals:
            totals[key] += int(grants.get(key) or 0)
    return totals


def effective_limits(state: Mapping[str, Any],
                     limits: StopLimits) -> dict[str, Any]:
    """Base limits plus resume grants, as a plain record."""
    grants = _grant_totals(state)
    tier = str(state.get("tier") or "lookup")
    base_rounds = limits.round_budget(tier)

    def plus(base, grant):
        return None if base is None else base + grant

    return {
        "enabled": limits.enabled,
        "tier": tier,
        "rounds": plus(base_rounds, grants["rounds"]),
        "total_tokens": plus(limits.total_tokens, grants["tokens"]),
        "token_basis": limits.token_basis,
        "no_progress_rounds": plus(limits.no_progress_rounds,
                                   grants["no_progress_rounds"]),
        "sim_consecutive_timeouts": plus(
            limits.sim_consecutive_timeouts, grants["sim_timeouts"]),
        "sim_runs_per_round": limits.sim_runs_per_round,
        "sim_seconds_total": limits.sim_seconds_total,
        "tool_calls_per_round": limits.tool_calls_per_round,
        "grants": grants,
        "resume_count": len(state.get("resume_grants") or []),
    }


def _rounds_total_tokens(state: Mapping[str, Any]) -> int:
    return sum(int(row.get("packed_tokens") or 0)
               + int(row.get("output_tokens") or 0)
               for row in state.get("rounds") or [])


def harness_total_tokens(state: Mapping[str, Any]) -> int | None:
    """Harness total-token ledger value (M1), or None if never written.

    The ledger stores a harness-written cumulative total plus the
    rounds-ledger total at write time; later rounds add their delta on
    top, so an explicit harness write (which may include model/tool
    tokens beyond pack rounds) is never overwritten by pack accounting.
    With no rounds yet the total is deterministically 0.
    """
    ledger = state.get("harness_ledger")
    if not isinstance(ledger, Mapping) or "total_tokens" not in ledger:
        return 0 if not (state.get("rounds") or []) else None
    base = int(ledger.get("total_tokens") or 0)
    base_rounds = int(ledger.get("base_rounds_total") or 0)
    return base + max(0, _rounds_total_tokens(state) - base_rounds)


SPLIT_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens",
                "cache_write_tokens")


def harness_usage_split(state: Mapping[str, Any]) -> dict[str, int] | None:
    """Split harness ledger (input/output/cache read/write), or None.

    Present only when the harness wrote the split via
    write_harness_usage; a legacy total-only ledger returns None and
    every consumer falls back to the total. Cache read is always
    reported separately so a total is never mistaken for billable
    work (B3e: 91-94% of the ledger was cache read).
    """
    ledger = state.get("harness_ledger")
    if not isinstance(ledger, Mapping):
        return None
    if not any(name in ledger for name in SPLIT_FIELDS):
        return None
    return {name: int(ledger.get(name) or 0) for name in SPLIT_FIELDS}


def token_basis_value(state: Mapping[str, Any],
                      limits: StopLimits) -> int | None:
    """Tokens counted against the total_tokens limit, per basis.

    "total": the harness total. "non_cache": total minus cache read
    when the split is known (rounds-ledger delta on top of the split
    write is packed+output, already non-cache); without a split it
    falls back to the total rather than guessing a cache share.
    """
    total = harness_total_tokens(state)
    if total is None or limits.token_basis != "non_cache":
        return total
    split = harness_usage_split(state)
    if split is None:
        return total
    return max(0, total - split["cache_read_tokens"])


def _consecutive_same_signature(state: Mapping[str, Any]) -> tuple[int, str]:
    consecutive = 0
    last_signature = ""
    for row in reversed(list(state.get("rounds") or [])):
        sig = str(row.get("signature") or "")
        if not sig or row.get("result") == "pass":
            break
        if not last_signature:
            last_signature = sig
        if sig != last_signature:
            break
        consecutive += 1
    return consecutive, last_signature


def _current_round_no(state: Mapping[str, Any]) -> int:
    """Round that sim/tool counters belong to (pack records it first)."""
    return max(1, len(state.get("rounds") or []))


@dataclass(frozen=True)
class StopDecision:
    """evaluate_stop result: continue, or stop with named dimensions."""

    action: str  # "continue" | "stop"
    enabled: bool
    reasons: tuple[dict[str, Any], ...] = ()
    usage: dict[str, Any] = field(default_factory=dict)
    limits: dict[str, Any] = field(default_factory=dict)
    task_status: str = "active"

    @property
    def stopped(self) -> bool:
        return self.action == "stop"

    def to_record(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "stopped": self.stopped,
            "enabled": self.enabled,
            "observe_only": not self.enabled,
            "task_status": self.task_status,
            "reasons": [dict(r) for r in self.reasons],
            "usage": dict(self.usage),
            "limits": dict(self.limits),
        }


def evaluate_stop(state: Mapping[str, Any],
                  limits: StopLimits = DEFAULT_STOP_LIMITS,
                  *, include_single_round: bool = True) -> StopDecision:
    """Deterministic stop judgement over task state (pure function).

    Task-level dimensions (rounds, harness total tokens, same-signature
    no-progress, consecutive sim timeouts) decide the graceful stop at
    a round boundary. Single-round dimensions (sim runs / sim seconds /
    tool calls in the current round) are included by default and are
    enforced synchronously by reserve_sim / reserve_round before work
    runs (H5); ``check_stop`` passes ``include_single_round=False`` so a
    previous round's sim cap never stops the whole task.

    A limit is reached when usage >= limit: after the 20th debug round
    the next round is refused, not the 21st recorded. With
    ``limits.enabled=False`` reasons are still reported (markers) but
    the action is always continue -- stage-6 behaviour.

    Raises TaskError when stop is enabled, a token limit is set,
    rounds exist and the harness ledger was never written (M1: the
    pack accounting JSONL is not a substitute).
    """
    eff = effective_limits(state, limits)
    rounds = list(state.get("rounds") or [])
    reserved_rounds = int(state.get("reserved_rounds") or 0)
    consecutive, last_signature = _consecutive_same_signature(state)
    sim = state.get("sim") or {}
    round_no = _current_round_no(state)
    sim_row = (sim.get("by_round") or {}).get(str(round_no)) or {}
    tool_row = ((state.get("tool_calls") or {}).get("by_round") or {}
                ).get(str(round_no)) or {}
    harness_total = harness_total_tokens(state)
    split = harness_usage_split(state)
    basis_value = token_basis_value(state, limits)
    usage = {
        "rounds": len(rounds),
        "reserved_rounds": reserved_rounds,
        "rounds_used": len(rounds) + reserved_rounds,
        "harness_total_tokens": harness_total,
        "harness_usage_split": split,
        "cache_read_tokens": (split["cache_read_tokens"]
                              if split else None),
        "cache_read_share": (
            round(split["cache_read_tokens"] / harness_total, 4)
            if split and harness_total else None),
        "token_basis": limits.token_basis,
        "token_basis_value": basis_value,
        "rounds_total_tokens": _rounds_total_tokens(state),
        "consecutive_same_signature": consecutive,
        "last_signature": last_signature,
        "consecutive_sim_timeouts": int(
            sim.get("consecutive_timeouts") or 0),
        "sim_runs": int(sim.get("runs") or 0),
        "sim_seconds": float(sim.get("seconds") or 0),
        "current_round": round_no,
        "sim_runs_this_round": int(sim_row.get("runs") or 0)
        + int(sim.get("reserved_runs") or 0),
        "tool_calls_this_round": int(tool_row.get("calls") or 0),
    }
    status = str(state.get("status") or "active")
    if status != "active":
        return StopDecision("continue", limits.enabled, (), usage, eff,
                            status)
    if (limits.enabled and eff["total_tokens"] is not None
            and harness_total is None):
        raise TaskError(
            "harness total-token ledger missing for task "
            f"{state.get('task_id')!r}: rounds exist but no harness "
            "cumulative total was written to task state, so the stop "
            "decision cannot be made (M1). The pack accounting JSONL "
            "is audit-only and is not a substitute. Write it from the "
            "harness loop with: --task-harness-total <tokens> "
            "--task-id <id> (CLI only), or disable stop enforcement "
            "with VERIF_STOP_ENABLED=off during calibration.")
    reasons: list[dict[str, Any]] = []

    def check(dimension: str, used: float, limit: float | None,
              label: str) -> None:
        if limit is not None and used >= limit:
            reasons.append({
                "dimension": dimension, "used": used, "limit": limit,
                "message": f"{label}: {used} >= limit {limit}",
            })

    check("rounds", usage["rounds_used"], eff["rounds"],
          f"round limit for tier {eff['tier']}")
    if basis_value is not None:
        check("total_tokens", basis_value, eff["total_tokens"],
              f"harness tokens ({limits.token_basis} basis)")
    check("no_progress", consecutive, eff["no_progress_rounds"],
          "consecutive rounds with the same failure signature")
    check("sim_consecutive_timeouts",
          usage["consecutive_sim_timeouts"],
          eff["sim_consecutive_timeouts"],
          "consecutive sim timeouts")
    if include_single_round:
        check("sim_runs_per_round", usage["sim_runs_this_round"],
              eff["sim_runs_per_round"],
              f"sim runs in round {round_no}")
        check("sim_seconds_total",
              float(sim.get("seconds") or 0)
              + float(sim.get("reserved_seconds") or 0),
              eff["sim_seconds_total"], "cumulative sim seconds")
        check("tool_calls_per_round", usage["tool_calls_this_round"],
              eff["tool_calls_per_round"],
              f"tool calls in round {round_no}")
    action = "stop" if (limits.enabled and reasons) else "continue"
    return StopDecision(action, limits.enabled, tuple(reasons), usage,
                        eff, status)


def build_stop_summary(state: Mapping[str, Any],
                       decision: StopDecision) -> dict[str, Any]:
    """Graceful-stop state summary (design section 5).

    Goal, tried/rejected, current signature, resume records (who / how
    many times / why) and a next-step suggestion. ``unresolved`` is
    explicit: a stopped task is not a successful conclusion and must
    never be archived as one.
    """
    usage = decision.usage
    resumes = [{
        "count": row.get("count"), "by": row.get("by"),
        "reason": row.get("reason"), "ts": row.get("ts"),
        "grants": row.get("grants"),
    } for row in state.get("resume_grants") or []
        if isinstance(row, Mapping)]
    current = state.get("current_failure") or {}
    signature = (current.get("signature") if isinstance(current, Mapping)
                 else "") or usage.get("last_signature") or ""
    next_step = str(state.get("next_step") or "").strip()
    if not next_step:
        dims = {r["dimension"] for r in decision.reasons}
        if "no_progress" in dims:
            next_step = ("same failure signature is not moving: change "
                         "the hypothesis or escalate to a human before "
                         "granting more quota")
        elif "sim_consecutive_timeouts" in dims:
            next_step = ("sim keeps timing out: check the testbench / "
                         "timeout cap / tool health before resuming")
        else:
            next_step = ("review tried/rejected and the current "
                         "signature; a human decides whether to grant "
                         "more quota out of band")
    summary = {
        "unresolved": True,
        "task_id": state.get("task_id"),
        "goal": state.get("goal", ""),
        "tier": state.get("tier"),
        "status": state.get("status"),
        "reasons": [dict(r) for r in decision.reasons],
        "usage": dict(usage),
        "limits": dict(decision.limits),
        "tried": list(state.get("tried") or []),
        "rejected": list(state.get("rejected") or []),
        "current_signature": signature,
        "next_step": next_step,
        "resume_count": len(resumes),
        "resume_records": resumes,
    }
    lines = [
        f"STOPPED (unresolved) task {summary['task_id']} "
        f"tier={summary['tier']}: {summary['goal']}",
    ]
    for reason in summary["reasons"]:
        lines.append(f"stop reason [{reason['dimension']}]: "
                     f"{reason['message']}")
    lines.append(
        f"usage: {usage.get('rounds')} rounds, "
        f"{usage.get('harness_total_tokens')} harness tokens, "
        f"same-signature x{usage.get('consecutive_same_signature')}, "
        f"sim timeouts x{usage.get('consecutive_sim_timeouts')}")
    if signature:
        lines.append(f"current signature: {signature}")
    for row in summary["tried"][-5:]:
        if isinstance(row, Mapping):
            lines.append(f"tried (round {row.get('round', '?')}, "
                         f"{row.get('result', '?')}): "
                         f"{row.get('approach')}")
    for row in summary["rejected"]:
        if isinstance(row, Mapping):
            lines.append(f"rejected: {row.get('approach')} -- "
                         f"{row.get('reason')}")
    for row in resumes:
        lines.append(f"resume #{row['count']} by {row['by']}: "
                     f"{row['reason']} (grants {row['grants']})")
    lines.append(f"next step: {next_step}")
    lines.append("resume is a human out-of-band action only; the model "
                 "has no resume tool and must not retry around the stop")
    summary["text"] = "\n".join(lines)
    return summary


def usage_summary(state: Mapping[str, Any],
                  limits: StopLimits = DEFAULT_STOP_LIMITS) -> dict[str, Any]:
    """Round/token accounting with stop markers against effective limits.

    Markers mean the limit is reached (>=): the next round / sim / pack
    is refused when stop enforcement is enabled. ``observe_only`` is
    True only when enforcement is disabled (calibration switch), which
    restores exact stage-6 behaviour.
    """
    rounds = list(state.get("rounds") or [])
    by_tier: dict[str, int] = {}
    packed_total = output_total = 0
    for row in rounds:
        tier = str(row.get("tier") or "unknown")
        by_tier[tier] = by_tier.get(tier, 0) + 1
        packed_total += int(row.get("packed_tokens") or 0)
        output_total += int(row.get("output_tokens") or 0)
    total = packed_total + output_total
    tier = str(state.get("tier") or "lookup")
    eff = effective_limits(state, limits)
    consecutive, last_signature = _consecutive_same_signature(state)
    harness_total = harness_total_tokens(state)
    split = harness_usage_split(state)
    # Marker basis: harness ledger when written (M1), else the rounds
    # ledger so legacy states still show a marker; enforcement itself
    # errors on a missing ledger instead of using this fallback. With
    # token_basis="non_cache" and a split ledger, cache read is
    # excluded from the marker exactly as in evaluate_stop.
    basis_value = token_basis_value(state, limits)
    token_basis = basis_value if basis_value is not None else total
    sim = state.get("sim") or {}
    stop = state.get("stop") or {}
    return {
        "rounds": len(rounds),
        "rounds_by_tier": dict(sorted(by_tier.items())),
        "packed_tokens": packed_total,
        "output_tokens": output_total,
        "total_tokens": total,
        "harness_total_tokens": harness_total,
        "harness_usage_split": split,
        "cache_read_tokens": (split["cache_read_tokens"]
                              if split else None),
        "cache_read_share": (
            round(split["cache_read_tokens"] / harness_total, 4)
            if split and harness_total else None),
        "token_basis": limits.token_basis,
        "token_basis_value": basis_value,
        "round_budget": eff["rounds"],
        "over_round_budget": bool(
            eff["rounds"] is not None and len(rounds) >= eff["rounds"]),
        "token_budget": eff["total_tokens"],
        "over_token_budget": bool(
            eff["total_tokens"] is not None
            and token_basis >= eff["total_tokens"]),
        "last_signature": last_signature,
        "consecutive_same_signature": consecutive,
        "no_progress": bool(
            eff["no_progress_rounds"] is not None
            and consecutive >= eff["no_progress_rounds"]),
        "consecutive_sim_timeouts": int(
            sim.get("consecutive_timeouts") or 0),
        "stop_enabled": limits.enabled,
        "observe_only": not limits.enabled,
        "stopped": bool(stop.get("stopped")) if isinstance(stop, Mapping)
        else False,
        "resume_count": eff["resume_count"],
        "effective_limits": eff,
        # Debug-loop A1/A5: sim counts are a separate ledger from
        # tokens and rounds (M1). sim_run writes only these counters.
        "sim_runs": int(sim.get("runs") or 0),
        "sim_seconds": float(sim.get("seconds") or 0),
    }

def task_summary_text(state: Mapping[str, Any], max_tokens: int,
                      limits: StopLimits = DEFAULT_STOP_LIMITS) -> str:
    """Bounded task-state summary for the instruction bucket.

    Design 10.3: at most ~1/3 of the instruction bucket; when over,
    keep the most recent tried approaches and *all* rejected reasons
    (losing a rejection is what makes a task loop). Stop markers are
    included so the harness/human sees them; with enforcement enabled
    a reached limit means the next round is refused at the boundary.
    """
    if max_tokens < 1:
        raise TaskError("task summary max_tokens must be positive")
    usage = usage_summary(state, limits)
    tried = list(state.get("tried") or [])
    rejected = list(state.get("rejected") or [])

    def render(tried_rows: list, clip: int) -> str:
        def cut(text: Any) -> str:
            s = _WS_RE.sub(" ", str(text or "")).strip()
            return s if len(s) <= clip else s[: max(clip - 1, 1)] + "…"

        lines = [
            f"task {state.get('task_id')} [{state.get('status')}] "
            f"tier={state.get('tier')} round={usage['rounds']}",
            f"goal: {cut(state.get('goal'))}",
        ]
        current = state.get("current_failure") or {}
        if isinstance(current, Mapping) and current.get("signature"):
            lines.append(f"current failure: {cut(current['signature'])}")
            if current.get("citation"):
                lines.append(f"failure citation: {cut(current['citation'])}")
        elif current:
            lines.append(f"current failure: {cut(current)}")
        if state.get("next_step"):
            lines.append(f"next step: {cut(state['next_step'])}")
        for row in tried_rows:
            if isinstance(row, Mapping):
                lines.append(
                    f"tried (round {row.get('round', '?')}, "
                    f"{row.get('result', '?')}): {cut(row.get('approach'))}")
            else:
                lines.append(f"tried: {cut(row)}")
        for row in rejected:
            if isinstance(row, Mapping):
                lines.append(
                    f"rejected: {cut(row.get('approach'))} -- {cut(row.get('reason'))}")
            else:
                lines.append(f"rejected: {cut(row)}")
        flags = [name for name in ("over_round_budget", "over_token_budget",
                                   "no_progress") if usage[name]]
        if usage["stopped"]:
            marker_note = "STOPPED at round boundary (unresolved)"
        elif flags and usage["observe_only"]:
            marker_note = (f"markers: {', '.join(flags)} "
                           "(observe-only, stop enforcement disabled)")
        elif flags:
            marker_note = (f"markers: {', '.join(flags)} "
                           "(limit reached; next round refused)")
        else:
            marker_note = ""
        lines.append(
            f"usage: {usage['rounds']} rounds, {usage['total_tokens']} tokens"
            + (f"; {marker_note}" if marker_note else ""))
        return "\n".join(lines)

    rows = tried[-3:]
    text = render(rows, 240)
    while estimate_tokens(text) > max_tokens and rows:
        rows = rows[1:]
        text = render(rows, 240)
    clip = 240
    while estimate_tokens(text) > max_tokens and clip > 24:
        clip //= 2
        text = render(rows, clip)
    while estimate_tokens(text) > max_tokens and len(text) > 16:
        text = text[: int(len(text) * 0.8)].rstrip() + "…"
    return text


# --- Archive claim check (observe-only, never blocks archiving) ---
#
# The 2026-12-16 dsh debug loop archived a conclusion whose citation
# lines were real but whose claim about them was fabricated. This
# deterministic check cannot prove a claim true; it flags the cheap
# failure modes: citation path/line range absent from the index,
# claim identifiers absent from the cited lines, and absence claims
# ("X is missing") where X is present in the cited lines. Warnings
# only mark claim_unverified; archiving always proceeds.

_CLAIM_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_CLAIM_CITATION_RE = re.compile(
    r"([A-Za-z0-9_][A-Za-z0-9_./-]*\.[A-Za-z]{1,8}):(\d+)(?:-(\d+))?")
_ABSENCE_RE = re.compile(
    r"\b(missing|lacks?|lacking|absent|without|does not have|"
    r"doesn't have|not connected|not present|no connection)\b|缺少|缺失|没有|未连接",
    re.IGNORECASE)
_CLAIM_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "task", "done",
    "rounds", "tokens", "tried", "approach", "result", "conclusion",
    "because", "when", "then", "into", "after", "before", "round",
}


_CLAIM_LITERAL_RE = re.compile(
    r"\d+'[sS]?[bBoOdDhH][0-9a-fA-FxXzZ_?]+|'[^']*'|\"[^\"]*\"")
_CLAIM_MODULE_RE = re.compile(r"\bmodule\s+([A-Za-z_][A-Za-z0-9_]*)")


def _claim_identifiers(text: str,
                       exclude: set[str] | None = None) -> list[str]:
    """Signal-like identifiers in a claim (deterministic, ordered).

    Sized literals (8'hFE) and quoted strings are stripped first and
    ``exclude`` (module names / citation file stems) dropped: both
    were false-warning sources in the 2026-12-16 eval (8/18), since
    cited lines inside a module rarely repeat its name and literal
    fragments are not signals.
    """
    exclude = exclude or set()
    text = _CLAIM_LITERAL_RE.sub(" ", text or "")
    seen: list[str] = []
    for tok in _CLAIM_IDENT_RE.findall(text):
        if tok.lower() in _CLAIM_STOPWORDS or tok in seen \
                or tok in exclude:
            continue
        if "_" in tok or any(c.isupper() for c in tok[1:]) or tok.isupper():
            seen.append(tok)
    if seen:
        return seen
    for tok in _CLAIM_IDENT_RE.findall(text):
        if len(tok) >= 4 and tok.lower() not in _CLAIM_STOPWORDS \
                and tok not in seen and tok not in exclude:
            seen.append(tok)
    return seen


def check_claim(conclusion: str, path: str, start_line: int,
                end_line: int, chunk_store: Any = None) -> dict[str, Any]:
    """Deterministic citation/claim spot check; markers only.

    Checks the archive citation plus any inline ``path:start-end``
    citations in the conclusion against the chunk index. Without an
    index the result is ``unchecked`` with the reason stated.
    """
    citations = [(path, int(start_line), int(end_line))]
    for m in _CLAIM_CITATION_RE.finditer(conclusion or ""):
        cite = (m.group(1), int(m.group(2)),
                int(m.group(3)) if m.group(3) else int(m.group(2)))
        if cite not in citations:
            citations.append(cite)
    base: dict[str, Any] = {
        "checked": False, "ok": None, "status": "unchecked",
        "claim_unverified": True, "warnings": [], "citations": [],
        "identifiers_checked": [], "identifiers_found": [],
        "identifier_overlap": None, "observe_only": True,
    }
    chunks = list(getattr(chunk_store, "chunks", None) or [])
    if chunk_store is None or not chunks:
        base["warnings"] = ["no chunk index available; claim unchecked"]
        return base
    cited_text_parts: list[str] = []
    warnings: list[str] = []
    for cite_path, cite_start, cite_end in citations:
        rows = [c for c in chunks if c.path == cite_path]
        entry: dict[str, Any] = {
            "path": cite_path, "start_line": cite_start,
            "end_line": cite_end, "in_index": bool(rows),
            "line_range_ok": False,
        }
        if not rows:
            warnings.append(f"citation path not in index: {cite_path}")
        else:
            lo = min(c.start_line for c in rows)
            hi = max(c.end_line for c in rows)
            entry["indexed_range"] = [lo, hi]
            entry["line_range_ok"] = cite_start >= 1 and cite_start <= hi \
                and cite_end >= cite_start and cite_end >= lo
            if not entry["line_range_ok"]:
                warnings.append(
                    f"citation line range {cite_path}:{cite_start}-{cite_end} "
                    f"outside indexed range {lo}-{hi}")
            cited_text_parts.extend(
                c.text for c in rows
                if c.start_line <= cite_end and c.end_line >= cite_start)
        base["citations"].append(entry)
    cited_text = "\n".join(cited_text_parts)
    exclude = {Path(c[0]).stem for c in citations}
    exclude.update(_CLAIM_MODULE_RE.findall(cited_text))
    identifiers = _claim_identifiers(conclusion, exclude=exclude)
    found = [i for i in identifiers
             if re.search(rf"\b{re.escape(i)}\b", cited_text)]
    overlap = (len(found) / len(identifiers)) if identifiers else None
    if identifiers and cited_text and overlap is not None and overlap < 0.5:
        warnings.append(
            f"only {len(found)}/{len(identifiers)} claim identifiers appear "
            f"in cited lines (missing: "
            f"{', '.join(i for i in identifiers if i not in found)}); "
            "citation may not support the claim")
    # Absence claim contradicted by the cited lines themselves.
    for m in _ABSENCE_RE.finditer(conclusion or ""):
        window = conclusion[max(0, m.start() - 80): m.end() + 80]
        for ident in identifiers:
            if ident in window and ident in found:
                warnings.append(
                    f"claim asserts absence near '{m.group(0)}' but "
                    f"'{ident}' is present in the cited lines; "
                    "spot-check the claim against the source")
                break
    base.update({
        "checked": True, "ok": not warnings,
        "status": "ok" if not warnings else "warning",
        "claim_unverified": bool(warnings), "warnings": warnings,
        "identifiers_checked": identifiers, "identifiers_found": found,
        "identifier_overlap": overlap,
    })
    return base


class TaskStore:
    """JSON task-state files under one directory (default data/tasks/).

    ``stop_limits`` defaults to the configured thresholds
    (configs/budget.toml ``[stop]`` + ``VERIF_STOP_ENABLED``); tests and
    calibration runs may pass explicit limits. Invalid stop config is
    an explicit error at construction, never silently ignored.
    """

    def __init__(self, directory: Path | str | None = None,
                 stop_limits: StopLimits | None = None) -> None:
        self.dir = Path(directory).expanduser() if directory else default_tasks_dir()
        if stop_limits is None:
            from .budget_config import resolve_stop_limits

            stop_limits = resolve_stop_limits()
        self.stop_limits = stop_limits

    def _path(self, task_id: str) -> Path:
        return self.dir / f"{validate_task_id(task_id)}.json"

    def _refresh_stop(self, state: dict[str, Any]) -> None:
        """Persist the graceful-stop summary when a limit is reached.

        Runs on every save so the boundary state is always on disk:
        stopped tasks carry the summary (goal/tried/rejected/signature/
        resume records/next step, unresolved); a resume grant that
        lifts the limit clears ``stopped`` but keeps the last summary.
        A missing harness ledger (legacy state) does not block saves --
        check_stop/pack/sim surface that error explicitly (M1).
        """
        if not self.stop_limits.enabled:
            return
        try:
            decision = evaluate_stop(state, self.stop_limits,
                                     include_single_round=False)
        except TaskError:
            return
        if decision.stopped:
            summary = build_stop_summary(state, decision)
            state["stop"] = {
                "stopped": True, "stopped_at": _utc_now(),
                "decision": decision.to_record(), "summary": summary,
            }
            state["stop_reason"] = "; ".join(
                r["message"] for r in decision.reasons)
        elif isinstance(state.get("stop"), Mapping) \
                and state["stop"].get("stopped"):
            state["stop"] = {
                **state["stop"], "stopped": False,
                "cleared_at": _utc_now(),
            }
            state["stop_reason"] = ""

    def _save(self, state: dict[str, Any]) -> dict[str, Any]:
        state["updated_at"] = _utc_now()
        self._refresh_stop(state)
        state["usage"] = usage_summary(state, self.stop_limits)
        path = self._path(state["task_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            os.replace(tmp, path)  # atomic on the same filesystem
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return state

    def create(
        self,
        goal: str,
        *,
        tier: str = "lookup",
        task_id: str | None = None,
        next_step: str = "",
        tried: Any = None,
        rejected: Any = None,
    ) -> dict[str, Any]:
        if not (goal or "").strip():
            raise TaskError("task goal is required")
        if tier not in ROUND_BUDGETS:
            raise TaskError(
                f"unknown task tier: {tier!r} (expected one of {sorted(ROUND_BUDGETS)})")
        tid = validate_task_id(task_id) if task_id else (
            "task-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            + "-" + secrets.token_hex(3))
        if self._path(tid).exists():
            raise TaskError(f"task already exists: {tid}")
        now = _utc_now()
        return self._save({
            "schema": TASK_SCHEMA,
            "task_id": tid,
            "goal": goal.strip(),
            "tier": tier,
            "status": "active",
            "created_at": now,
            "updated_at": now,
            "tried": normalize_tried(tried) if tried else [],
            "rejected": normalize_rejected(rejected) if rejected else [],
            "current_failure": None,
            "next_step": (next_step or "").strip(),
            "rounds": [],
            "reserved_rounds": 0,
            # M1 harness ledger: cumulative total written at round
            # boundaries; pack accounting JSONL is never read here.
            "harness_ledger": {"total_tokens": 0, "base_rounds_total": 0,
                               "source": "create", "by": "",
                               "updated_at": now},
            "resume_grants": [],
            "tool_calls": {"by_round": {}},
            "sim": {"runs": 0, "seconds": 0.0, "reserved_runs": 0,
                    "reserved_seconds": 0.0, "by_round": {},
                    "consecutive_timeouts": 0,
                    "last_signature": "", "last_status": ""},
            "memory_refs": [],
            "stop": None,
            "stop_reason": "",
        })

    def get(self, task_id: str) -> dict[str, Any]:
        path = self._path(task_id)
        if not path.is_file():
            raise TaskError(f"task not found: {validate_task_id(task_id)} ({path})")
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise TaskError(
                f"task state file is corrupt, refusing to overwrite: {path}: {exc}"
            ) from exc
        if not isinstance(state, dict) or state.get("task_id") != validate_task_id(task_id):
            raise TaskError(
                f"task state file is corrupt (task_id mismatch), "
                f"refusing to overwrite: {path}")
        _compat_rows(state)
        state["usage"] = usage_summary(state, self.stop_limits)
        return state

    def list(self, status: str | None = None) -> list[dict[str, Any]]:
        if status is not None and status not in TASK_STATUSES:
            raise TaskError(f"status must be one of {TASK_STATUSES}")
        rows = []
        if self.dir.is_dir():
            for path in sorted(self.dir.glob("*.json")):
                state = self.get(path.stem)  # corrupt files error loudly
                if status is None or state.get("status") == status:
                    rows.append({
                        "task_id": state["task_id"],
                        "goal": state.get("goal", ""),
                        "tier": state.get("tier"),
                        "status": state.get("status"),
                        "rounds": state["usage"]["rounds"],
                        "total_tokens": state["usage"]["total_tokens"],
                        "no_progress": state["usage"]["no_progress"],
                        "stopped": state["usage"]["stopped"],
                        "resume_count": state["usage"]["resume_count"],
                        "updated_at": state.get("updated_at", ""),
                    })
        return rows

    @contextlib.contextmanager
    def _locked(self, task_id: str):
        """Exclusive lock around read-modify-write of one task file.

        Judge-and-charge must be one writer (H5): reserve checks the
        single-round limits and records the reservation under this lock,
        so parallel sim_run calls cannot double-spend a round budget.
        """
        self.dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.dir / f"{validate_task_id(task_id)}.lock"
        handle = open(lock_path, "a+", encoding="utf-8")
        try:
            try:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            except (ImportError, OSError):
                pass  # non-POSIX fallback: atomic rename still applies
            yield
        finally:
            handle.close()

    # --- A5 stop enforcement: check / reserve / resume (H4/H5/M1) ---

    def check_stop(self, task_id: str) -> dict[str, Any]:
        """Round-boundary stop judgement for the harness loop controller.

        Deterministic (evaluate_stop); the MCP ``task_check_stop`` tool
        and CLI ``--task-check-stop`` share this implementation. The
        server only judges -- the harness executes the graceful stop.
        A stopped decision persists the stop summary into task state.
        Missing harness ledger raises TaskError (M1).
        """
        with self._locked(task_id):
            state = self.get(task_id)
            decision = evaluate_stop(state, self.stop_limits,
                                     include_single_round=False)
            saved = self._save(state)  # persists stop summary if stopped
            out = {
                "task_id": task_id,
                **decision.to_record(),
                "usage_summary": saved["usage"],
            }
            if decision.stopped:
                out["stop_summary"] = saved["stop"]["summary"]
                out["budget_exhausted"] = True
            return out

    def _count_tool_call(self, state: dict[str, Any], round_no: int,
                         limit: int | None) -> None:
        """Charge one task-scoped tool call (pack/sim_run) to a round.

        Raises BudgetExhaustedError before the call runs when the
        per-round cap is already reached (H5 synchronous refusal).
        Caller holds the task lock and saves state.
        """
        by_round = state.setdefault("tool_calls", {}).setdefault(
            "by_round", {})
        row = by_round.setdefault(str(round_no), {"calls": 0})
        if limit is not None and int(row.get("calls") or 0) >= limit:
            raise BudgetExhaustedError(
                f"budget_exhausted: tool_calls_per_round {limit} "
                f"reached in round {round_no}",
                {"dimension": "tool_calls_per_round",
                 "round": round_no,
                 "tool_calls_this_round": int(row.get("calls") or 0),
                 "tool_calls_per_round": limit})
        row["calls"] = int(row.get("calls") or 0) + 1

    def _raise_if_stopped(self, state: dict[str, Any]) -> None:
        """BudgetExhaustedError with stop summary when a limit is hit."""
        decision = evaluate_stop(state, self.stop_limits,
                                 include_single_round=False)
        if decision.stopped:
            summary = build_stop_summary(state, decision)
            raise BudgetExhaustedError(
                "budget_exhausted: task stopped at round boundary: "
                + "; ".join(r["message"] for r in decision.reasons)
                + "\n" + summary["text"],
                {"dimension": decision.reasons[0]["dimension"],
                 "decision": decision.to_record(),
                 "stop_summary": summary})

    def reserve_round(self, task_id: str) -> dict[str, Any]:
        """Judge + pre-charge one new round under lock (H5 atomicity).

        Called by pack before packing: a stopped task refuses the new
        round with ``budget_exhausted`` (reason + stop summary) instead
        of packing first and judging later. The reservation counts
        toward the round limit until record_round settles it, so
        parallel packs cannot double-spend the last round. Also charges
        the pack itself as one tool call of the new round.
        Returns {"round": n, "state": state}.
        """
        with self._locked(task_id):
            state = self.get(task_id)
            self._raise_if_stopped(state)
            round_no = (len(state.get("rounds") or [])
                        + int(state.get("reserved_rounds") or 0) + 1)
            limit = (self.stop_limits.tool_calls_per_round
                     if self.stop_limits.enabled else None)
            self._count_tool_call(state, round_no, limit)
            state["reserved_rounds"] = int(
                state.get("reserved_rounds") or 0) + 1
            saved = self._save(state)
            return {"round": round_no, "state": saved}

    def release_round(self, task_id: str,
                      reservation: Mapping[str, Any] | None) -> None:
        """Release a round reservation whose pack never recorded."""
        if not reservation:
            return
        with self._locked(task_id):
            state = self.get(task_id)
            state["reserved_rounds"] = max(
                0, int(state.get("reserved_rounds") or 0) - 1)
            self._save(state)

    def write_harness_total(self, task_id: str, total_tokens: int,
                            *, by: str = "harness") -> dict[str, Any]:
        """Write the harness cumulative token total (M1, CLI only).

        The harness loop is the sole writer of the total; this is not
        exposed as an MCP tool, so the model cannot lower its own
        total. The value must cover the deterministic rounds ledger.
        """
        if isinstance(total_tokens, bool) or not isinstance(
                total_tokens, int) or total_tokens < 0:
            raise TaskError(
                f"harness total_tokens must be a non-negative integer, "
                f"got {total_tokens!r}")
        with self._locked(task_id):
            state = self.get(task_id)
            rounds_total = _rounds_total_tokens(state)
            if total_tokens < rounds_total:
                raise TaskError(
                    f"harness total {total_tokens} is below the rounds "
                    f"ledger total {rounds_total}; refusing to lower "
                    "the total below deterministic accounting")
            state["harness_ledger"] = {
                "total_tokens": total_tokens,
                "base_rounds_total": rounds_total,
                "source": "harness_cli", "by": str(by or "harness"),
                "updated_at": _utc_now(),
            }
            return self._save(state)

    def write_harness_usage(self, task_id: str, *,
                            input_tokens: int, output_tokens: int,
                            cache_read_tokens: int = 0,
                            cache_write_tokens: int = 0,
                            by: str = "harness") -> dict[str, Any]:
        """Write the split harness ledger (cache read single-listed).

        Same authority as write_harness_total (harness loop only, not
        an MCP tool); total_tokens is derived as the split sum so the
        two ledgers can never disagree. The non-cache part must cover
        the deterministic rounds ledger.
        """
        values = {"input_tokens": input_tokens,
                  "output_tokens": output_tokens,
                  "cache_read_tokens": cache_read_tokens,
                  "cache_write_tokens": cache_write_tokens}
        for name, value in values.items():
            if isinstance(value, bool) or not isinstance(value, int) \
                    or value < 0:
                raise TaskError(
                    f"harness {name} must be a non-negative integer, "
                    f"got {value!r}")
        with self._locked(task_id):
            state = self.get(task_id)
            rounds_total = _rounds_total_tokens(state)
            non_cache = (input_tokens + output_tokens
                         + cache_write_tokens)
            if non_cache < rounds_total:
                raise TaskError(
                    f"harness non-cache tokens {non_cache} below the "
                    f"rounds ledger total {rounds_total}; refusing to "
                    "lower accounting below deterministic records")
            state["harness_ledger"] = {
                **values,
                "total_tokens": non_cache + cache_read_tokens,
                "base_rounds_total": rounds_total,
                "source": "harness_cli", "by": str(by or "harness"),
                "updated_at": _utc_now(),
            }
            return self._save(state)

    def resume(self, task_id: str, *, by: str, reason: str,
               grant_rounds: int = 0, grant_tokens: int = 0,
               grant_no_progress_rounds: int = 0,
               grant_sim_timeouts: int = 0) -> dict[str, Any]:
        """Human out-of-band resume: grant quota, never reset counts.

        H4/D6: not an MCP tool, absent from the SKILL tool list; only
        the CLI (``--task-resume``) or an equivalent human path calls
        this. Records initiator, count and reason into task state and
        the stop summary. The same-signature count is untouched --
        resuming a no-progress stop requires an explicit
        ``grant_no_progress_rounds`` quota raise, and the next identical
        signature keeps counting from where it stopped.
        """
        by = str(by or "").strip()
        reason = str(reason or "").strip()
        if not by:
            raise TaskError("resume requires --resume-by (initiator)")
        if not reason:
            raise TaskError("resume requires --resume-reason")
        grants = {
            "rounds": grant_rounds, "tokens": grant_tokens,
            "no_progress_rounds": grant_no_progress_rounds,
            "sim_timeouts": grant_sim_timeouts,
        }
        for name, value in grants.items():
            if isinstance(value, bool) or not isinstance(value, int) \
                    or value < 0:
                raise TaskError(
                    f"grant_{name} must be a non-negative integer, "
                    f"got {value!r}")
        if not any(grants.values()):
            raise TaskError(
                "resume requires an explicit quota grant "
                "(--grant-rounds / --grant-tokens / "
                "--grant-no-progress-rounds / --grant-sim-timeouts); "
                "resuming without quota would immediately re-stop")
        with self._locked(task_id):
            state = self.get(task_id)
            grants_list = state.setdefault("resume_grants", [])
            record = {
                "count": len(grants_list) + 1, "by": by,
                "reason": reason, "ts": _utc_now(), "grants": grants,
                "signature_count_at_resume":
                    _consecutive_same_signature(state)[0],
            }
            grants_list.append(record)
            saved = self._save(state)
            decision = evaluate_stop(saved, self.stop_limits,
                                     include_single_round=False)
            return {"task": saved, "resume": record,
                    "decision": decision.to_record()}

    def reserve_sim(
        self,
        task_id: str,
        *,
        reserve_seconds: float,
        sim_runs_per_round: int | None = None,
        sim_seconds_total: float | None = None,
        tool_calls_per_round: int | None = None,
    ) -> dict[str, Any]:
        """Pre-charge one sim run against the limits (H5/A5).

        Writes only sim/tool counters (M1): rounds, tried/rejected and
        token accounting stay with the harness loop. The current round
        is the harness-written round count (at least 1 before the first
        pack). A task-level stop refuses the run first; then the
        single-round caps refuse synchronously. Explicit registry
        limits (configs/regress.toml [limits]) win; unset ones fall
        back to the stop config defaults when enforcement is enabled.
        Raises BudgetExhaustedError before anything runs.
        """
        if sim_runs_per_round is None and self.stop_limits.enabled:
            sim_runs_per_round = self.stop_limits.sim_runs_per_round
        if sim_seconds_total is None and self.stop_limits.enabled:
            sim_seconds_total = self.stop_limits.sim_seconds_total
        if tool_calls_per_round is None and self.stop_limits.enabled:
            tool_calls_per_round = self.stop_limits.tool_calls_per_round
        with self._locked(task_id):
            state = self.get(task_id)
            self._raise_if_stopped(state)
            sim = state.setdefault("sim", {})
            by_round = sim.setdefault("by_round", {})
            round_no = max(1, len(state.get("rounds") or []))
            row = by_round.setdefault(str(round_no),
                                      {"runs": 0, "seconds": 0.0})
            reserved_runs = int(sim.get("reserved_runs") or 0)
            reserved_seconds = float(sim.get("reserved_seconds") or 0)
            info = {
                "round": round_no,
                "sim_runs_this_round": int(row.get("runs") or 0),
                "sim_runs_per_round": sim_runs_per_round,
                "sim_seconds_total_used": float(sim.get("seconds") or 0),
                "sim_seconds_total_limit": sim_seconds_total,
            }
            # The sim_run call itself is a task-scoped tool call of
            # this round; charge it even if a sim cap then refuses.
            try:
                self._count_tool_call(state, round_no,
                                      tool_calls_per_round)
            except BudgetExhaustedError:
                self._save(state)
                raise
            if (sim_runs_per_round is not None
                    and int(row.get("runs") or 0) + reserved_runs
                    >= sim_runs_per_round):
                self._save(state)
                raise BudgetExhaustedError(
                    f"budget_exhausted: sim_runs_per_round "
                    f"{sim_runs_per_round} reached in round {round_no}", info)
            if (sim_seconds_total is not None
                    and float(sim.get("seconds") or 0) + reserved_seconds
                    + reserve_seconds > sim_seconds_total):
                self._save(state)
                raise BudgetExhaustedError(
                    f"budget_exhausted: sim_seconds_total "
                    f"{sim_seconds_total} would be exceeded", info)
            sim["reserved_runs"] = reserved_runs + 1
            sim["reserved_seconds"] = reserved_seconds + reserve_seconds
            self._save(state)
            return {"round": round_no, "reserved_seconds": reserve_seconds}

    def settle_sim(
        self,
        task_id: str,
        reservation: Mapping[str, Any],
        *,
        duration_s: float,
        status: str,
        signature: str = "",
    ) -> dict[str, Any]:
        """Settle a reservation with the actual duration (H5/M1)."""
        with self._locked(task_id):
            state = self.get(task_id)
            sim = state.setdefault("sim", {})
            by_round = sim.setdefault("by_round", {})
            round_no = int(reservation.get("round") or 1)
            row = by_round.setdefault(str(round_no),
                                      {"runs": 0, "seconds": 0.0})
            sim["reserved_runs"] = max(
                0, int(sim.get("reserved_runs") or 0) - 1)
            sim["reserved_seconds"] = max(
                0.0, float(sim.get("reserved_seconds") or 0)
                - float(reservation.get("reserved_seconds") or 0))
            sim["runs"] = int(sim.get("runs") or 0) + 1
            sim["seconds"] = float(sim.get("seconds") or 0) + duration_s
            row["runs"] = int(row.get("runs") or 0) + 1
            row["seconds"] = float(row.get("seconds") or 0) + duration_s
            sim["last_status"] = status
            # A5: consecutive sim timeouts are a task-level stop
            # dimension (one sim_run call counts at most once, H6).
            if status == "timeout":
                sim["consecutive_timeouts"] = int(
                    sim.get("consecutive_timeouts") or 0) + 1
            elif status in ("pass", "fail", "compile_error"):
                # A real verdict breaks the streak; tool_missing /
                # error / budget_exhausted neither extend nor reset it.
                sim["consecutive_timeouts"] = 0
            if signature:
                sim["last_signature"] = signature
            return self._save(state)

    def record_round(
        self,
        task_id: str,
        *,
        tier: str | None = None,
        packed_tokens: int = 0,
        output_tokens: int = 0,
        result: str = "packed",
        signature: str = "",
        entrypoint: str = "",
        reservation: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record one completed round (harness/pack writer, M1).

        Recording itself never refuses: the round already ran, and the
        graceful stop applies at the next boundary (persisted by
        _refresh_stop). Refusal happens before work starts, in
        reserve_round / reserve_sim / check_stop. Settling a
        reservation releases its pre-charged round slot. The harness
        ledger delta updates from the rounds ledger; an explicit
        harness-written total keeps its offset (see
        harness_total_tokens).
        """
        with self._locked(task_id):
            state = self.get(task_id)
            if result not in ROUND_RESULTS:
                raise TaskError(f"result must be one of {ROUND_RESULTS}")
            row = {
                "round": len(state["rounds"]) + 1,
                "ts": _utc_now(),
                "tier": tier or state.get("tier") or "lookup",
                "packed_tokens": int(packed_tokens or 0),
                "output_tokens": int(output_tokens or 0),
                "result": result,
                "signature": signature or "",
                "entrypoint": entrypoint or "",
            }
            state["rounds"].append(row)
            if reservation:
                state["reserved_rounds"] = max(
                    0, int(state.get("reserved_rounds") or 0) - 1)
            if tier:
                state["tier"] = tier
            if not isinstance(state.get("harness_ledger"), Mapping):
                state["harness_ledger"] = {
                    "total_tokens": _rounds_total_tokens(state),
                    "base_rounds_total": _rounds_total_tokens(state),
                    "source": "record_round", "by": entrypoint or "",
                    "updated_at": _utc_now(),
                }
            return self._save(state)
    def update(self, task_id: str, **delta: Any) -> dict[str, Any]:
        with self._locked(task_id):
            return self._update_locked(task_id, **delta)

    def _update_locked(self, task_id: str, **delta: Any) -> dict[str, Any]:
        """Apply a structured delta (the model never edits the file).

        Recognised keys: status, tier, next_step, stop_reason,
        tried (approach text or {approach, result}), rejected
        ({approach, reason} or text), memory_refs (ids to append),
        and a round outcome: result plus signature fields
        (signature, or tool/failure_class/key_error/path) and
        output_tokens, which annotate the latest round (or create one
        when the task has none yet).
        """
        state = self.get(task_id)
        unknown = set(delta) - {
            "status", "tier", "next_step", "stop_reason", "tried",
            "rejected", "memory_refs", "result", "signature", "tool",
            "failure_class", "key_error", "path", "citation",
            "output_tokens", "current_failure",
        }
        if unknown:
            raise TaskError(f"unknown task update field(s): {sorted(unknown)}")
        if delta.get("status") is not None:
            if delta["status"] not in TASK_STATUSES:
                raise TaskError(f"status must be one of {TASK_STATUSES}")
            state["status"] = delta["status"]
        if delta.get("tier") is not None:
            if delta["tier"] not in ROUND_BUDGETS:
                raise TaskError(
                    f"unknown task tier: {delta['tier']!r} "
                    f"(expected one of {sorted(ROUND_BUDGETS)})")
            state["tier"] = delta["tier"]
        if delta.get("next_step") is not None:
            state["next_step"] = str(delta["next_step"]).strip()
        if delta.get("stop_reason") is not None:
            state["stop_reason"] = str(delta["stop_reason"]).strip()
        if delta.get("tried"):
            # Object, array, JSON string or plain text (tolerant:
            # models sometimes JSON-encode the delta; bad JSON errors).
            state["tried"].extend(normalize_tried(
                delta["tried"], round_no=len(state["rounds"])))
        if delta.get("rejected"):
            state["rejected"].extend(normalize_rejected(delta["rejected"]))
        if delta.get("memory_refs"):
            refs = delta["memory_refs"]
            if isinstance(refs, str):
                refs = [refs]
            for ref in refs:
                if str(ref) not in state["memory_refs"]:
                    state["memory_refs"].append(str(ref))
        signature = str(delta.get("signature") or "")
        if not signature and any(delta.get(k) for k in
                                 ("tool", "failure_class", "key_error", "path")):
            signature = failure_signature(
                tool=delta.get("tool") or "",
                failure_class=delta.get("failure_class"),
                key_error=delta.get("key_error") or "",
                path=delta.get("path") or "",
            )
        if delta.get("result") is not None or signature:
            result = delta.get("result") or ("fail" if signature else "unknown")
            if result not in ROUND_RESULTS:
                raise TaskError(f"result must be one of {ROUND_RESULTS}")
            if not state["rounds"]:
                state["rounds"].append({
                    "round": 1, "ts": _utc_now(), "tier": state.get("tier"),
                    "packed_tokens": 0, "output_tokens": 0,
                    "result": result, "signature": signature, "entrypoint": "",
                })
            else:
                latest = state["rounds"][-1]
                latest["result"] = result
                if signature:
                    latest["signature"] = signature
            if delta.get("output_tokens") is not None:
                state["rounds"][-1]["output_tokens"] = int(delta["output_tokens"])
            if result == "fail" and signature:
                state["current_failure"] = {
                    "signature": signature,
                    "citation": str(delta.get("citation") or delta.get("path") or ""),
                    "round": state["rounds"][-1]["round"],
                }
            elif result == "pass":
                state["current_failure"] = None
        elif delta.get("current_failure") is not None:
            state["current_failure"] = delta["current_failure"]
        return self._save(state)

    def archive(
        self,
        task_id: str,
        memory_store: Any,
        *,
        path: str,
        start_line: int,
        end_line: int,
        conclusion: str = "",
        title: str = "",
        chunk_store: Any = None,
    ) -> dict[str, Any]:
        """Archive a finished task's summary into verification memory.

        The conclusion carries a citation like every memory item; the
        state file itself stays (cleanable, not version-controlled).
        """
        state = self.get(task_id)
        if state.get("status") != "done":
            raise TaskError(
                f"task {task_id} is {state.get('status')}; only done tasks "
                "archive into verification memory")
        usage = usage_summary(state, self.stop_limits)
        text = (conclusion or "").strip() or (
            f"Task {task_id} done: {state.get('goal')} "
            f"({usage['rounds']} rounds, {usage['total_tokens']} tokens, "
            f"rounds by tier {usage['rounds_by_tier']}). "
            + ("; ".join(
                f"tried: {r.get('approach') if isinstance(r, Mapping) else r}"
                for r in state.get("tried") or []) or "no approaches recorded")
        )
        # Deterministic claim spot check (markers only, never blocks):
        # citation existence does not prove the claim; warnings mark
        # the archived conclusion claim_unverified for human review.
        claim_check = check_claim(text, path, int(start_line),
                                  int(end_line), chunk_store)
        item = memory_store.write(
            "conclusion", text, path, int(start_line), int(end_line),
            title=title or f"Task archive: {state.get('goal', '')}"[:120],
            tags=["task-archive", task_id],
            extras={"task_id": task_id, "usage": usage,
                    "claim_check": claim_check,
                    "claim_unverified": claim_check["claim_unverified"]},
        )
        if item.item_id not in state["memory_refs"]:
            state["memory_refs"].append(item.item_id)
        state["claim_check"] = claim_check
        saved = self._save(state)
        return {"task": saved, "memory_item": item.to_record(),
                "claim_check": claim_check}
