#!/usr/bin/env python3
"""A1 PreToolUse hook: main-session no-polling enforcement.

Replaces --disallowedTools Glob/ListAgents, which stripped the
tools from subagents too (A1 probe 2026-12-24: subagent surface
Edit/Grep/Read/Write, no Glob). The A2b probe proved the hook
payload carries agent_id/agent_type for subagent calls and
neither for main-session calls, so this hook denies Glob /
ListAgents for the main session only and restores subagent
Glob. Policy lives in gen.persistent_wait.classify_polling_call
(repo side, unit-tested); this file is only the harness shim.

Every invocation is logged to PERSISTENT_HOOK_LOG; the probe
report reads that log instead of assuming. Internal failure
allows the call (fail-open for wiring, logged) -- a broken
hook must not wedge the session, and the transcript audit in
run_persistent still counts main polling attempts.
"""
import json
import os
import sys
from pathlib import Path

SNAPSHOT_SRC = Path(os.environ.get(
    "PERSISTENT_REPO_SRC",
    Path(__file__).resolve().parents[2] / "src"))


def main():
    raw = sys.stdin.read()
    log_path = os.environ.get("PERSISTENT_HOOK_LOG", "")
    try:
        payload = json.loads(raw or "{}")
    except Exception:
        payload = {"_unparseable": raw[:500]}
    entry = {
        "keys": sorted(payload.keys()),
        "tool_name": payload.get("tool_name"),
        "tool_input": payload.get("tool_input") or {},
        "agent_id": payload.get("agent_id"),
        "agent_type": payload.get("agent_type"),
        "session_id": payload.get("session_id"),
        "transcript_path": payload.get("transcript_path"),
    }
    try:
        sys.path.insert(0, str(SNAPSHOT_SRC))
        from gen.persistent_wait import classify_polling_call
        decision = classify_polling_call(
            str(payload.get("tool_name") or ""),
            agent_id=payload.get("agent_id"),
            agent_type=payload.get("agent_type"),
            mode="enforce")
    except Exception as exc:  # fail open, logged
        decision = {"allowed": True, "kind": "hook_error",
                    "reason": f"{type(exc).__name__}: {exc}"}
    entry["decision"] = decision
    if log_path:
        with open(log_path, "a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if not decision["allowed"]:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "A1 no-polling: " + decision["reason"]),
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
