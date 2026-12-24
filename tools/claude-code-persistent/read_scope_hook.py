#!/usr/bin/env python3
"""A2b PreToolUse hook: main-session read-scope enforcement.

Applies gen.persistent_read_scope policy to Read tool calls.
Whether the hook input distinguishes main-session from subagent
calls is a probe question: every invocation is logged (keys,
tool_input, any agent fields) to PERSISTENT_HOOK_LOG, and the
probe report reads that log instead of assuming. If subagent
reads are denied too, that is the same collateral A1 found for
disallowedTools and must be declared, not hidden.

Deny uses the standard PreToolUse hookSpecificOutput shape;
the A2b probe verifies empirically that the read is blocked.
Any internal failure allows the read (fail-open for wiring,
logged) -- a broken hook must not wedge the session, and the
audit counts in run_persistent still record the attempt.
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
    tool_input = payload.get("tool_input") or {}
    entry = {
        "keys": sorted(payload.keys()),
        "tool_name": payload.get("tool_name"),
        "tool_input": tool_input,
        "agent_id": payload.get("agent_id"),
        "agent_type": payload.get("agent_type"),
        "session_id": payload.get("session_id"),
        "transcript_path": payload.get("transcript_path"),
    }
    decision = None
    try:
        sys.path.insert(0, str(SNAPSHOT_SRC))
        from gen.persistent_read_scope import classify_read
        # Subagent calls, if identifiable, are unrestricted.
        if payload.get("agent_id") or payload.get("agent_type"):
            decision = {"allowed": True, "kind": "subagent"}
        else:
            d = classify_read(
                str(tool_input.get("file_path") or ""),
                limit=tool_input.get("limit"),
                offset=tool_input.get("offset"))
            decision = {"allowed": d["policy_allowed"],
                        "kind": d["kind"], "reason": d["reason"]}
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
                "A2b read scope: " + decision["reason"]),
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
