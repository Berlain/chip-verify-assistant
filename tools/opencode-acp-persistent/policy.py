"""Permission and tool-policy handling for incoming ACP client requests.

Default is observe: record the request and allow it (repo posture:
constraints default off / observe-only). read_only is an explicit
opt-in that allows read/search/think and rejects writes, deletes,
moves, shell execute, and terminal/fs writes.
"""
from __future__ import annotations

from typing import Any, Mapping

POLICIES = ("observe", "read_only")
READ_KINDS = frozenset({"read", "search", "think"})
WRITE_KINDS = frozenset({"edit", "delete", "move", "execute", "fetch"})

FS_READ_METHODS = frozenset({"fs/read_text_file"})
FS_WRITE_METHODS = frozenset({"fs/write_text_file"})
TERMINAL_METHODS = frozenset({
    "terminal/create",
    "terminal/output",
    "terminal/wait_for_exit",
    "terminal/kill",
    "terminal/release",
})


class PolicyError(ValueError):
    """Unknown policy name."""


def normalize_policy(name: str | None) -> str:
    policy = (name or "observe").strip() or "observe"
    if policy not in POLICIES:
        raise PolicyError(
            f"unknown policy {policy!r}; expected one of {', '.join(POLICIES)}"
        )
    return policy


def tool_kind(tool_call: Mapping[str, Any] | None) -> str:
    if not tool_call:
        return "other"
    kind = tool_call.get("kind") or tool_call.get("toolKind") or ""
    if kind:
        return str(kind)
    title = str(tool_call.get("title") or tool_call.get("name") or "").lower()
    if any(token in title for token in ("read", "grep", "glob", "search", "list")):
        return "read"
    if any(token in title for token in ("write", "edit", "patch", "delete")):
        return "edit"
    if any(token in title for token in ("bash", "shell", "terminal", "exec")):
        return "execute"
    return "other"


def _pick_option(options: list[Mapping[str, Any]], allow: bool) -> dict[str, Any]:
    preferred = ("allow_once", "allow_always") if allow else (
        "reject_once", "reject_always")
    for kind in preferred:
        for option in options:
            if option.get("kind") == kind and option.get("optionId"):
                return {"outcome": "selected", "optionId": option["optionId"]}
    if options and options[0].get("optionId") and allow:
        return {"outcome": "selected", "optionId": options[0]["optionId"]}
    return {"outcome": "cancelled"}


def decide_permission(policy: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """Return an ACP permission outcome plus an audit record."""
    policy = normalize_policy(policy)
    tool_call = params.get("toolCall") or {}
    kind = tool_kind(tool_call if isinstance(tool_call, Mapping) else {})
    options = list(params.get("options") or [])
    if policy == "observe":
        allow = True
        reason = "observe-only: recorded and allowed"
    elif kind in READ_KINDS:
        allow = True
        reason = f"read_only: allowed kind {kind}"
    else:
        allow = False
        reason = f"read_only: rejected kind {kind}"
    outcome = _pick_option(options, allow)
    return {
        "allow": allow,
        "kind": kind,
        "reason": reason,
        "policy": policy,
        "outcome": outcome,
        "would_block": (not allow) or (policy == "observe" and kind not in READ_KINDS
                                       and kind != "other"),
    }


def decide_client_request(policy: str, method: str,
                          params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Decide how to answer an agent-to-client request."""
    policy = normalize_policy(policy)
    params = params or {}
    if method == "session/request_permission":
        decision = decide_permission(policy, params)
        return {
            "action": "result",
            "result": {"outcome": decision["outcome"]},
            "audit": decision,
        }
    if method in FS_READ_METHODS:
        allow = True
        reason = f"{policy}: fs read allowed"
    elif method in FS_WRITE_METHODS or method in TERMINAL_METHODS:
        allow = policy == "observe"
        reason = (
            f"{policy}: recorded and allowed" if allow
            else f"read_only: rejected {method}"
        )
    elif method == "elicitation/create":
        allow = policy == "observe"
        reason = (
            "observe-only: elicitation cancelled after record"
            if policy == "observe"
            else "read_only: elicitation cancelled"
        )
        # Neither policy invents a user answer; cancel the form.
        return {
            "action": "result",
            "result": {"action": "cancel"},
            "audit": {
                "allow": False,
                "reason": reason,
                "policy": policy,
                "method": method,
                "would_block": True,
            },
        }
    else:
        return {
            "action": "error",
            "error": {"code": -32601, "message": f"Method not found: {method}"},
            "audit": {
                "allow": False,
                "reason": f"unsupported client method {method}",
                "policy": policy,
                "method": method,
                "would_block": True,
            },
        }

    if method in FS_READ_METHODS:
        path = params.get("path") or ""
        try:
            with open(path, encoding="utf-8") as handle:
                content = handle.read()
            result: dict[str, Any] | None = {"content": content}
            error = None
        except OSError as exc:
            result = None
            error = {"code": -32000, "message": f"read failed: {exc}"}
        return {
            "action": "error" if error else "result",
            "result": result,
            "error": error,
            "audit": {
                "allow": True,
                "reason": reason,
                "policy": policy,
                "method": method,
                "would_block": False,
            },
        }

    if allow:
        # observe-only still has to answer; we do not execute writes
        # or terminals on the client side. Returning an empty result
        # would pretend success. Reject execution here and let the
        # agent use its own tools; permission requests cover those.
        if method in FS_WRITE_METHODS or method in TERMINAL_METHODS:
            return {
                "action": "error",
                "error": {
                    "code": -32000,
                    "message": (
                        f"{method} is not hosted by this client; "
                        "permission policy recorded the attempt"
                    ),
                },
                "audit": {
                    "allow": True,
                    "reason": reason + "; client does not host writes/terminals",
                    "policy": policy,
                    "method": method,
                    "would_block": True,
                },
            }
        return {
            "action": "result",
            "result": {},
            "audit": {
                "allow": True,
                "reason": reason,
                "policy": policy,
                "method": method,
                "would_block": False,
            },
        }
    return {
        "action": "error",
        "error": {"code": -32000, "message": reason},
        "audit": {
            "allow": False,
            "reason": reason,
            "policy": policy,
            "method": method,
            "would_block": True,
        },
    }
