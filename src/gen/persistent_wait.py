"""Persistent-session A1: wait primitive + no-polling tool surface.

A0 gate proved synchronous dispatch is not expressible in the
Claude Code Agent tool contract (no run_in_background property,
additionalProperties=false), so O-1 takes the fallback form from
the plan: structured completion events are the only wake-up, and
polling tools are removed from the main-session tool surface.
No synchronous blocking is promised.

Pieces, each behind one independent switch (mode off/observe/
enforce; observe is the default posture per plan section 3,
enforce is opt-in):

- Tool-surface policy: filter_main_tools() drops polling tools
  (Glob/ListAgents by default, the two measured in A0) from the
  main-session surface in enforce mode, only reports them in
  observe mode, and never touches subagent surfaces (subagents
  legitimately enumerate files; the ban is on the main session
  polling while a dispatch is outstanding). Where the harness
  cannot scope tool removal per actor (Claude Code
  --disallowedTools strips subagents too, A1 probe 2026-12-24),
  enforce via a PreToolUse hook instead: classify_polling_call()
  denies polling tools only when the hook payload carries no
  agent_id/agent_type (main session) and allows identified
  subagent calls, restoring subagent Glob.
- Completion-event registry: the orchestration layer registers
  each dispatch and issues a signed structured event binding
  event_id + task_id + subagent_id + session_id. Only a
  structured event with a valid channel signature wakes a wait;
  forged text (assistant text, tool_result payloads, unsigned
  user strings), replayed event_ids, unknown tasks and binding
  mismatches are rejected and counted. This closes the A0
  residual where the user-string channel itself was trusted --
  for dispatch paths the orchestration layer owns. Inside a
  harness whose notifications arrive as user strings (Claude
  Code task-notification), the harness must parse the structured
  task-id/status fields and dedupe by task-id; channel
  authentication there remains a harness property, not claimed
  here.
- Wait accounting: every registered dispatch ends in exactly
  one denominator outcome (completed / timeout / cancelled /
  still_pending at report time); wait compliance = waits ended
  by a valid structured event / total dispatches (plan section
  5). Polling calls observed while a dispatch is outstanding
  are counted per dispatch, never silently dropped.

Deterministic, zero model cost. Verdict ownership unchanged:
a completion event says a subagent finished, never that the
work passed; gates still decide.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Iterable, Mapping

POLLING_TOOLS = ("Glob", "ListAgents")
MODES = ("off", "observe", "enforce")
OUTCOMES = ("completed", "timeout", "cancelled", "still_pending")


class WaitError(Exception):
    pass


def _check_mode(mode: str) -> str:
    if mode not in MODES:
        raise WaitError(f"unknown wait mode {mode!r}, expected {MODES}")
    return mode


def filter_main_tools(tools: Iterable[str], mode: str = "observe",
                      polling_tools: Iterable[str] = POLLING_TOOLS
                      ) -> dict:
    """Apply the no-polling surface policy to a main-session
    tool list. Returns kept tools plus what was (or would be)
    removed, so observe mode still produces the audit record."""
    _check_mode(mode)
    polling = set(polling_tools)
    tools = list(tools)
    present = [t for t in tools if t in polling]
    if mode == "enforce":
        kept = [t for t in tools if t not in polling]
        removed = present
    else:
        kept = tools
        removed = []
    return {"mode": mode, "kept": kept, "removed": removed,
            "polling_present": present,
            "would_remove": present if mode == "observe" else []}


def classify_polling_call(tool_name: str, agent_id=None,
                          agent_type=None, mode: str = "enforce",
                          polling_tools: Iterable[str] = POLLING_TOOLS
                          ) -> dict:
    """Actor-scoped no-polling decision for a PreToolUse hook.

    The hook payload identifies subagent calls by agent_id /
    agent_type (verified in the A2b probe, 2026-12-24); main
    -session calls carry neither. Enforce denies polling tools
    for the main session only; subagents keep Glob/ListAgents.
    Observe/off never deny but still classify, so the audit
    record is identical across modes."""
    _check_mode(mode)
    is_subagent = bool(agent_id or agent_type)
    is_polling = tool_name in set(polling_tools)
    if is_polling and not is_subagent and mode == "enforce":
        return {"allowed": False, "kind": "main_polling",
                "reason": (f"{tool_name} is a main-session polling "
                           "tool; wait for the structured "
                           "task-notification instead")}
    kind = ("subagent" if is_subagent else
            "main_polling" if is_polling else "other")
    return {"allowed": True, "kind": kind,
            "reason": "allowed"}


class CompletionRegistry:
    """Signed structured completion events for one experiment
    namespace. The signing key lives in the orchestration layer
    and is never exposed as a model tool (same rule as actor
    binding issue())."""

    def __init__(self, namespace: str, mode: str = "observe",
                 key: bytes | None = None):
        if not namespace:
            raise WaitError("namespace required")
        self.namespace = namespace
        self.mode = _check_mode(mode)
        self._key = key or secrets.token_bytes(32)
        self._dispatches: dict[str, dict] = {}
        self._seen_event_ids: set[str] = set()
        self.rejected: list[dict] = []
        self.polling_while_pending = 0

    # -- dispatch registration (orchestration layer only) ----
    def register_dispatch(self, task_id: str, subagent_id: str,
                          session_id: str) -> dict:
        if not task_id or not subagent_id or not session_id:
            raise WaitError("task_id/subagent_id/session_id required")
        if task_id in self._dispatches:
            raise WaitError(f"duplicate task_id {task_id!r}")
        event_id = secrets.token_hex(16)
        record = {"task_id": task_id, "subagent_id": subagent_id,
                  "session_id": session_id, "event_id": event_id,
                  "outcome": "still_pending",
                  "registered_at": time.time(),
                  "polling_calls": 0}
        self._dispatches[task_id] = record
        return {"event_id": event_id, "task_id": task_id,
                "subagent_id": subagent_id, "session_id": session_id}

    def _sign(self, event: Mapping[str, Any]) -> str:
        payload = json.dumps(
            {k: event.get(k) for k in
             ("namespace", "event_id", "task_id", "subagent_id",
              "session_id", "status")},
            sort_keys=True).encode()
        return hmac.new(self._key, payload,
                        hashlib.sha256).hexdigest()

    def issue_completion(self, task_id: str,
                         status: str = "completed") -> dict:
        """Orchestration layer mints the signed event when the
        subagent actually finishes. Models never call this."""
        record = self._dispatches.get(task_id)
        if record is None:
            raise WaitError(f"unknown task_id {task_id!r}")
        event = {"namespace": self.namespace,
                 "event_id": record["event_id"], "task_id": task_id,
                 "subagent_id": record["subagent_id"],
                 "session_id": record["session_id"],
                 "status": status}
        event["signature"] = self._sign(event)
        return event

    # -- wake-up path -----------------------------------------
    def accept_event(self, event: Any) -> dict:
        """Accept only a signed structured event bound to a
        pending dispatch. Anything else -- forged text, unsigned
        dicts, replays, mismatched bindings -- is rejected and
        recorded; in enforce mode it also raises."""
        reason = self._rejection_reason(event)
        if reason is not None:
            self.rejected.append({"reason": reason,
                                  "event": _bounded(event)})
            if self.mode == "enforce":
                raise WaitError(f"completion event rejected: {reason}")
            return {"accepted": False, "reason": reason}
        record = self._dispatches[event["task_id"]]
        record["outcome"] = ("completed"
                             if event.get("status") == "completed"
                             else "cancelled")
        record["ended_at"] = time.time()
        self._seen_event_ids.add(event["event_id"])
        return {"accepted": True, "task_id": event["task_id"],
                "outcome": record["outcome"]}

    def _rejection_reason(self, event: Any) -> str | None:
        if not isinstance(event, Mapping):
            return "not_structured_event"
        if event.get("namespace") != self.namespace:
            return "namespace_mismatch"
        record = self._dispatches.get(event.get("task_id") or "")
        if record is None:
            return "unknown_task"
        if event.get("event_id") in self._seen_event_ids:
            return "replayed_event"
        if event.get("event_id") != record["event_id"]:
            return "event_id_mismatch"
        if event.get("subagent_id") != record["subagent_id"]:
            return "subagent_mismatch"
        if event.get("session_id") != record["session_id"]:
            return "session_mismatch"
        if record["outcome"] != "still_pending":
            return "dispatch_already_closed"
        signature = event.get("signature") or ""
        if not hmac.compare_digest(signature, self._sign(event)):
            return "bad_signature"
        return None

    def close_dispatch(self, task_id: str, outcome: str) -> None:
        """Timeout/cancel path: the dispatch stays in the
        denominator with its outcome named, never disappears."""
        if outcome not in ("timeout", "cancelled"):
            raise WaitError(f"close outcome must be timeout/cancelled,"
                            f" got {outcome!r}")
        record = self._dispatches.get(task_id)
        if record is None:
            raise WaitError(f"unknown task_id {task_id!r}")
        if record["outcome"] != "still_pending":
            raise WaitError(f"dispatch {task_id!r} already closed")
        record["outcome"] = outcome
        record["ended_at"] = time.time()

    def note_polling_call(self, tool: str) -> bool:
        """Count a main-session polling call against every
        outstanding dispatch. Returns True if it violated the
        no-polling rule (a dispatch was pending)."""
        pending = [r for r in self._dispatches.values()
                   if r["outcome"] == "still_pending"]
        if tool in POLLING_TOOLS and pending:
            self.polling_while_pending += 1
            for record in pending:
                record["polling_calls"] += 1
            return True
        return False

    def summary(self) -> dict:
        total = len(self._dispatches)
        by_outcome = {o: 0 for o in OUTCOMES}
        for record in self._dispatches.values():
            by_outcome[record["outcome"]] += 1
        return {
            "namespace": self.namespace, "mode": self.mode,
            "dispatches": total,
            "outcomes": by_outcome,
            "wait_compliance": (
                round(by_outcome["completed"] / total, 4)
                if total else None),
            "timeout_rate": (
                round(by_outcome["timeout"] / total, 4)
                if total else None),
            "polling_while_pending": self.polling_while_pending,
            "polling_per_dispatch": (
                round(self.polling_while_pending / total, 4)
                if total else None),
            "rejected_events": len(self.rejected),
            "rejection_reasons": sorted(
                {r["reason"] for r in self.rejected}),
        }


def _bounded(event: Any) -> Any:
    text = event if isinstance(event, str) else json.dumps(
        event, ensure_ascii=False, default=str)
    return text[:500]
