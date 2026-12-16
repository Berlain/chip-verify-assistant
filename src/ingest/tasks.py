"""Task-level budget accounting and state (stage 6, design section 10).

Observe-only, by confirmed decision 6: round counts, failure signatures
and total tokens are recorded and flagged against the proposed reference
values (debug 20 rounds / locate 10 rounds, same signature 3 rounds in a
row, 2M total tokens), but nothing here stops, blocks or throttles a
task. Thresholds are calibration input for after the observation period,
not enforcement.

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

import json
import os
import re
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from .chunk import estimate_tokens

TASK_SCHEMA = "verif-task/1"
TASK_STATUSES = ("active", "done", "abandoned")
ROUND_RESULTS = ("packed", "pass", "fail", "unknown")
# Proposed reference values (design 10.2). Accounting markers only.
ROUND_BUDGETS: dict[str, int | None] = {"lookup": None, "locate": 10, "debug": 20}
NO_PROGRESS_ROUNDS = 3
TOKEN_BUDGET = 2_000_000
ENV_TASKS_DIR = "VERIF_TASKS_DIR"

_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_LINE_SUFFIX_RE = re.compile(r":\d+(?:-\d+)?$")
_TIMESTAMP_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[ t]\d{2}:\d{2}(?::\d{2})?\b|\b\d{2}:\d{2}:\d{2}\b")
_HEX_RE = re.compile(r"\b0x[0-9a-f]+\b")
_WS_RE = re.compile(r"\s+")


class TaskError(ValueError):
    """Invalid task id / state / delta; message names the problem."""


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


def usage_summary(state: Mapping[str, Any]) -> dict[str, Any]:
    """Round/token accounting with observe-only threshold markers."""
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
    round_budget = ROUND_BUDGETS.get(tier)
    # Consecutive identical failure signatures at the tail. A pass or a
    # changed signature resets the count (normal debugging progress).
    consecutive = 0
    last_signature = ""
    for row in reversed(rounds):
        sig = str(row.get("signature") or "")
        if not sig or row.get("result") == "pass":
            break
        if not last_signature:
            last_signature = sig
        if sig != last_signature:
            break
        consecutive += 1
    return {
        "rounds": len(rounds),
        "rounds_by_tier": dict(sorted(by_tier.items())),
        "packed_tokens": packed_total,
        "output_tokens": output_total,
        "total_tokens": total,
        "round_budget": round_budget,
        "over_round_budget": bool(round_budget and len(rounds) > round_budget),
        "token_budget": TOKEN_BUDGET,
        "over_token_budget": total > TOKEN_BUDGET,
        "last_signature": last_signature,
        "consecutive_same_signature": consecutive,
        "no_progress": consecutive >= NO_PROGRESS_ROUNDS,
        "observe_only": True,
    }


def task_summary_text(state: Mapping[str, Any], max_tokens: int) -> str:
    """Bounded task-state summary for the instruction bucket.

    Design 10.3: at most ~1/3 of the instruction bucket; when over,
    keep the most recent tried approaches and *all* rejected reasons
    (losing a rejection is what makes a task loop). Observe-only
    threshold markers are included so the harness/human sees them;
    they never stop anything.
    """
    if max_tokens < 1:
        raise TaskError("task summary max_tokens must be positive")
    usage = usage_summary(state)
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
        lines.append(
            f"usage: {usage['rounds']} rounds, {usage['total_tokens']} tokens"
            + (f"; markers: {', '.join(flags)} (observe-only, not stopped)"
               if flags else ""))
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


class TaskStore:
    """JSON task-state files under one directory (default data/tasks/)."""

    def __init__(self, directory: Path | str | None = None) -> None:
        self.dir = Path(directory).expanduser() if directory else default_tasks_dir()

    def _path(self, task_id: str) -> Path:
        return self.dir / f"{validate_task_id(task_id)}.json"

    def _save(self, state: dict[str, Any]) -> dict[str, Any]:
        state["updated_at"] = _utc_now()
        state["usage"] = usage_summary(state)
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
            "tried": [],
            "rejected": [],
            "current_failure": None,
            "next_step": (next_step or "").strip(),
            "rounds": [],
            "memory_refs": [],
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
        state["usage"] = usage_summary(state)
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
                        "updated_at": state.get("updated_at", ""),
                    })
        return rows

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
    ) -> dict[str, Any]:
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
        if tier:
            state["tier"] = tier
        return self._save(state)

    def update(self, task_id: str, **delta: Any) -> dict[str, Any]:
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
            row = delta["tried"]
            if isinstance(row, Mapping):
                entry = {"approach": str(row.get("approach") or "").strip(),
                         "result": str(row.get("result") or "unknown"),
                         "round": len(state["rounds"])}
            else:
                entry = {"approach": str(row).strip(), "result": "unknown",
                         "round": len(state["rounds"])}
            if not entry["approach"]:
                raise TaskError("tried.approach is required")
            state["tried"].append(entry)
        if delta.get("rejected"):
            row = delta["rejected"]
            if isinstance(row, Mapping):
                entry = {"approach": str(row.get("approach") or "").strip(),
                         "reason": str(row.get("reason") or "").strip()}
            else:
                entry = {"approach": str(row).strip(), "reason": ""}
            if not entry["approach"]:
                raise TaskError("rejected.approach is required")
            state["rejected"].append(entry)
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
        usage = usage_summary(state)
        text = (conclusion or "").strip() or (
            f"Task {task_id} done: {state.get('goal')} "
            f"({usage['rounds']} rounds, {usage['total_tokens']} tokens, "
            f"rounds by tier {usage['rounds_by_tier']}). "
            + ("; ".join(
                f"tried: {r.get('approach') if isinstance(r, Mapping) else r}"
                for r in state.get("tried") or []) or "no approaches recorded")
        )
        item = memory_store.write(
            "conclusion", text, path, int(start_line), int(end_line),
            title=title or f"Task archive: {state.get('goal', '')}"[:120],
            tags=["task-archive", task_id],
            extras={"task_id": task_id, "usage": usage},
        )
        if item.item_id not in state["memory_refs"]:
            state["memory_refs"].append(item.item_id)
        saved = self._save(state)
        return {"task": saved, "memory_item": item.to_record()}
