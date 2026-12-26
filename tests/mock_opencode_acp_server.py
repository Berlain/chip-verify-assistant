#!/usr/bin/env python3
"""Deterministic mock OpenCode ACP agent over newline-delimited JSON-RPC.

No network, no model, no OpenCode binary. Capabilities match the
OpenCode v2 ACP initialize shape used by the adapter tests.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

SESSIONS: dict[str, dict[str, Any]] = {}
NEXT_ID = 1
PENDING_PERMISSION: dict[str, Any] | None = None
STATE_PATH = os.environ.get("MOCK_ACP_STATE", "")


def _load_state() -> None:
    global SESSIONS, NEXT_ID
    if not STATE_PATH or not os.path.exists(STATE_PATH):
        return
    with open(STATE_PATH, encoding="utf-8") as handle:
        data = json.load(handle)
    SESSIONS = dict(data.get("sessions") or {})
    NEXT_ID = int(data.get("next_id") or 1)


def _save_state() -> None:
    if not STATE_PATH:
        return
    payload = {"sessions": SESSIONS, "next_id": NEXT_ID}
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    os.replace(tmp, STATE_PATH)


def send(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def result(req_id: Any, payload: dict[str, Any]) -> None:
    send({"jsonrpc": "2.0", "id": req_id, "result": payload})


def error(req_id: Any, code: int, message: str) -> None:
    send({"jsonrpc": "2.0", "id": req_id,
          "error": {"code": code, "message": message}})


def notify_update(session_id: str, update: dict[str, Any]) -> None:
    send({
        "jsonrpc": "2.0",
        "method": "session/update",
        "params": {"sessionId": session_id, "update": update},
    })


def new_session_id() -> str:
    global NEXT_ID
    sid = f"sess_{NEXT_ID}"
    NEXT_ID += 1
    return sid


def handle_initialize(req_id: Any, params: dict[str, Any]) -> None:
    version = params.get("protocolVersion")
    if version not in (1, "1"):
        error(req_id, -32602, "protocolVersion must be 1")
        return
    result(req_id, {
        "protocolVersion": 1,
        "agentCapabilities": {
            "loadSession": True,
            "mcpCapabilities": {"http": True, "sse": False},
            "promptCapabilities": {"embeddedContext": True, "image": True},
            "sessionCapabilities": {
                "additionalDirectories": {},
                "close": {},
                "delete": {},
                "fork": {},
                "list": {},
                "resume": {},
            },
            "_meta": {"steering": {"supported": True}},
        },
        "authMethods": [],
        "agentInfo": {"name": "mock-opencode-acp", "version": "0"},
    })


def handle_new(req_id: Any, params: dict[str, Any]) -> None:
    cwd = params.get("cwd") or ""
    if not cwd.startswith("/"):
        error(req_id, -32602, "cwd must be an absolute path")
        return
    sid = new_session_id()
    SESSIONS[sid] = {
        "cwd": cwd,
        "mcpServers": params.get("mcpServers") or [],
        "history": [],
    }
    _save_state()
    result(req_id, {
        "sessionId": sid,
        "configOptions": [{
            "id": "model",
            "category": "model",
            "currentValue": "mock/qwen",
        }],
    })


def _require_session(req_id: Any, params: dict[str, Any]) -> str | None:
    sid = params.get("sessionId")
    if sid not in SESSIONS:
        error(req_id, -32002, "unknown session")
        return None
    cwd = params.get("cwd") or ""
    if cwd and cwd != SESSIONS[sid]["cwd"]:
        error(req_id, -32602, "cwd does not match session")
        return None
    return sid


def handle_load(req_id: Any, params: dict[str, Any]) -> None:
    sid = _require_session(req_id, params)
    if sid is None:
        return
    for item in SESSIONS[sid]["history"]:
        notify_update(sid, {
            "sessionUpdate": "user_message_chunk",
            "content": {"type": "text", "text": item["prompt"]},
        })
        notify_update(sid, {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": item["text"]},
        })
    result(req_id, {
        "configOptions": [{
            "id": "model",
            "category": "model",
            "currentValue": "mock/qwen",
        }],
    })


def handle_resume(req_id: Any, params: dict[str, Any]) -> None:
    sid = _require_session(req_id, params)
    if sid is None:
        return
    result(req_id, {
        "configOptions": [{
            "id": "model",
            "category": "model",
            "currentValue": "mock/qwen",
        }],
    })


def handle_fork(req_id: Any, params: dict[str, Any]) -> None:
    sid = _require_session(req_id, params)
    if sid is None:
        return
    new_id = new_session_id()
    source = SESSIONS[sid]
    SESSIONS[new_id] = {
        "cwd": source["cwd"],
        "mcpServers": params.get("mcpServers") or source["mcpServers"],
        "history": list(source["history"]),
        "forkedFrom": sid,
    }
    _save_state()
    result(req_id, {
        "sessionId": new_id,
        "configOptions": [{
            "id": "model",
            "category": "model",
            "currentValue": "mock/qwen",
        }],
    })


def handle_close(req_id: Any, params: dict[str, Any]) -> None:
    sid = params.get("sessionId")
    SESSIONS.pop(sid, None)
    _save_state()
    result(req_id, {})


def _usage_for(prompt: str) -> dict[str, int]:
    if "HIGH_USAGE" in prompt:
        inp = 40000
    elif "CAP_USAGE" in prompt:
        inp = 70000
    else:
        inp = 1200
    out = 340
    thought = 12
    cached_read = 800
    cached_write = 50
    return {
        "inputTokens": inp,
        "outputTokens": out,
        "totalTokens": inp + out,
        "cachedReadTokens": cached_read,
        "cachedWriteTokens": cached_write,
        "thoughtTokens": thought,
    }


def handle_prompt(req_id: Any, params: dict[str, Any]) -> None:
    global PENDING_PERMISSION
    sid = params.get("sessionId")
    if sid not in SESSIONS:
        error(req_id, -32002, "unknown session")
        return
    blocks = params.get("prompt") or []
    text = ""
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text":
            text += str(block.get("text") or "")
    notify_update(sid, {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": "mock:"},
    })
    if "NEED_PERMISSION" in text:
        kind = "edit" if "WRITE" in text else "read"
        PENDING_PERMISSION = {
            "prompt_id": req_id,
            "session_id": sid,
            "text": text,
        }
        send({
            "jsonrpc": "2.0",
            "id": 9001,
            "method": "session/request_permission",
            "params": {
                "sessionId": sid,
                "toolCall": {
                    "toolCallId": "call_1",
                    "title": "Edit file" if kind == "edit" else "Read file",
                    "kind": kind,
                },
                "options": [
                    {"optionId": "once", "kind": "allow_once",
                     "name": "Allow once"},
                    {"optionId": "always", "kind": "allow_always",
                     "name": "Always allow"},
                    {"optionId": "reject", "kind": "reject_once",
                     "name": "Reject"},
                ],
            },
        })
        return
    _finish_prompt(req_id, sid, text, allowed=True)


def _finish_prompt(req_id: Any, sid: str, text: str, allowed: bool) -> None:
    reply = "denied" if not allowed else f"echo:{text}"
    notify_update(sid, {
        "sessionUpdate": "agent_message_chunk",
        "content": {"type": "text", "text": reply},
    })
    SESSIONS[sid]["history"].append({"prompt": text, "text": "mock:" + reply})
    _save_state()
    result(req_id, {"stopReason": "end_turn", "usage": _usage_for(text)})


def handle_permission_response(message: dict[str, Any]) -> None:
    global PENDING_PERMISSION
    pending = PENDING_PERMISSION
    if pending is None:
        return
    PENDING_PERMISSION = None
    outcome = ((message.get("result") or {}).get("outcome") or {})
    allowed = outcome.get("outcome") == "selected" and outcome.get(
        "optionId") in ("once", "always")
    _finish_prompt(pending["prompt_id"], pending["session_id"],
                   pending["text"], allowed)


def dispatch(message: dict[str, Any]) -> None:
    if "method" not in message and message.get("id") == 9001:
        handle_permission_response(message)
        return
    method = message.get("method")
    req_id = message.get("id")
    params = message.get("params") or {}
    if method == "initialize":
        handle_initialize(req_id, params)
    elif method == "session/new":
        handle_new(req_id, params)
    elif method == "session/load":
        handle_load(req_id, params)
    elif method == "session/resume":
        handle_resume(req_id, params)
    elif method == "session/fork":
        handle_fork(req_id, params)
    elif method == "session/prompt":
        handle_prompt(req_id, params)
    elif method == "session/close":
        handle_close(req_id, params)
    elif method == "session/cancel":
        return
    elif req_id is not None:
        error(req_id, -32601, f"Method not found: {method}")


def main() -> int:
    _load_state()
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(message, dict):
            dispatch(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
