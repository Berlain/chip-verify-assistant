"""Stdio JSON-RPC 2.0 ACP client (newline-delimited, protocolVersion 1).

Talks to `opencode acp` or a mock agent. Incoming agent-to-client
requests are answered by the configured permission/tool policy.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from typing import Any, Callable, Mapping

from policy import decide_client_request, normalize_policy

PROTOCOL_VERSION = 1
CLIENT_INFO = {
    "name": "chip-verify-opencode-acp",
    "title": "chip-verify-assistant OpenCode ACP adapter",
    "version": "0.1.0",
}


class AcpError(RuntimeError):
    def __init__(self, message: str, error: Mapping[str, Any] | None = None):
        super().__init__(message)
        self.error = dict(error or {})


class AcpClient:
    def __init__(
        self,
        command: list[str],
        *,
        policy: str = "observe",
        timeout_s: float = 30.0,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        stderr=None,
    ) -> None:
        self.command = list(command)
        self.policy = normalize_policy(policy)
        self.timeout_s = float(timeout_s)
        self.cwd = cwd
        self.env = dict(env) if env is not None else None
        self.on_event = on_event
        self.stderr = stderr
        self.proc: subprocess.Popen | None = None
        self._next_id = 1
        self._pending: dict[Any, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._cv = threading.Condition(self._lock)
        self._reader: threading.Thread | None = None
        self._closed = False
        self.updates: list[dict[str, Any]] = []
        self.agent_capabilities: dict[str, Any] = {}
        self.initialize_result: dict[str, Any] = {}

    def start(self) -> None:
        if self.proc is not None:
            return
        self.proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.stderr if self.stderr is not None else subprocess.PIPE,
            cwd=self.cwd,
            env=self.env if self.env is not None else os.environ.copy(),
            bufsize=0,
        )
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def close(self) -> None:
        self._closed = True
        proc = self.proc
        if proc is None:
            return
        if proc.stdin:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        if self._reader is not None:
            self._reader.join(timeout=2)
            self._reader = None
        self.proc = None

    def __enter__(self) -> "AcpClient":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _emit(self, event: dict[str, Any]) -> None:
        if self.on_event:
            self.on_event(event)

    def _write(self, message: Mapping[str, Any]) -> None:
        proc = self.proc
        if proc is None or proc.stdin is None:
            raise AcpError("ACP process is not running")
        line = json.dumps(message, ensure_ascii=False) + "\n"
        with self._write_lock:
            proc.stdin.write(line.encode("utf-8"))
            proc.stdin.flush()

    def _read_loop(self) -> None:
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        while not self._closed:
            line = proc.stdout.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError:
                self._emit({"type": "protocol_error", "line": text[:200]})
                continue
            if not isinstance(message, dict):
                continue
            self._dispatch(message)
        with self._cv:
            for slot in self._pending.values():
                if "result" not in slot and "error" not in slot:
                    slot["error"] = {
                        "code": -32000,
                        "message": "ACP agent closed stdout",
                    }
            self._cv.notify_all()

    def _dispatch(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        msg_id = message.get("id", None)
        if method and msg_id is not None:
            self._handle_incoming_request(message)
            return
        if method:
            self._handle_notification(message)
            return
        if msg_id is None:
            return
        with self._cv:
            slot = self._pending.get(msg_id)
            if slot is None:
                return
            if "error" in message:
                slot["error"] = message.get("error") or {
                    "code": -32000, "message": "unknown error"}
            else:
                slot["result"] = message.get("result")
            self._cv.notify_all()

    def _handle_notification(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        params = message.get("params") or {}
        if method == "session/update":
            self.updates.append(params)
            self._emit({"type": "session_update", "params": params})
        else:
            self._emit({"type": "notification", "method": method,
                        "params": params})

    def _handle_incoming_request(self, message: dict[str, Any]) -> None:
        method = str(message.get("method") or "")
        params = message.get("params") or {}
        decision = decide_client_request(self.policy, method, params)
        self._emit({
            "type": "client_request",
            "method": method,
            "params": params,
            "audit": decision.get("audit"),
        })
        reply: dict[str, Any] = {"jsonrpc": "2.0", "id": message.get("id")}
        if decision.get("action") == "error":
            reply["error"] = decision.get("error") or {
                "code": -32000, "message": "rejected"}
        else:
            reply["result"] = decision.get("result")
        self._write(reply)

    def request(self, method: str, params: Mapping[str, Any] | None = None,
                timeout_s: float | None = None) -> Any:
        self.start()
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = {}
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": dict(params or {}),
        }
        self._write(payload)
        deadline = time.time() + (self.timeout_s if timeout_s is None
                                  else float(timeout_s))
        with self._cv:
            slot = self._pending[req_id]
            while "result" not in slot and "error" not in slot:
                remaining = deadline - time.time()
                if remaining <= 0:
                    self._pending.pop(req_id, None)
                    raise AcpError(f"timeout waiting for {method}")
                self._cv.wait(timeout=remaining)
            self._pending.pop(req_id, None)
            if "error" in slot:
                err = slot["error"] or {}
                raise AcpError(
                    f"{method} failed: {err.get('message') or err}", err)
            return slot.get("result")

    def notify(self, method: str, params: Mapping[str, Any] | None = None) -> None:
        self.start()
        self._write({
            "jsonrpc": "2.0",
            "method": method,
            "params": dict(params or {}),
        })

    def initialize(self) -> dict[str, Any]:
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "clientCapabilities": {
                "fs": {"readTextFile": True, "writeTextFile": False},
                "terminal": False,
            },
            "clientInfo": CLIENT_INFO,
        }) or {}
        self.initialize_result = result
        self.agent_capabilities = dict(result.get("agentCapabilities") or {})
        version = result.get("protocolVersion")
        if version not in (PROTOCOL_VERSION, str(PROTOCOL_VERSION)):
            raise AcpError(
                f"unsupported ACP protocolVersion {version!r}; expected 1")
        return result

    def _session_params(self, cwd: str, mcp_servers: list[dict[str, Any]] | None,
                        extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if not os.path.isabs(cwd):
            raise AcpError("cwd must be an absolute path")
        params: dict[str, Any] = {
            "cwd": cwd,
            "mcpServers": list(mcp_servers or []),
        }
        if extra:
            params.update(extra)
        return params

    def session_new(self, cwd: str,
                    mcp_servers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return self.request("session/new", self._session_params(cwd, mcp_servers)) or {}

    def session_load(self, session_id: str, cwd: str,
                     mcp_servers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        caps = self.agent_capabilities
        if not caps.get("loadSession"):
            raise AcpError("agent does not advertise loadSession")
        self.updates.clear()
        return self.request("session/load", self._session_params(
            cwd, mcp_servers, {"sessionId": session_id})) or {}

    def session_resume(self, session_id: str, cwd: str,
                       mcp_servers: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        caps = (self.agent_capabilities.get("sessionCapabilities") or {})
        if "resume" not in caps:
            raise AcpError("agent does not advertise sessionCapabilities.resume")
        return self.request("session/resume", self._session_params(
            cwd, mcp_servers, {"sessionId": session_id})) or {}

    def session_fork(self, session_id: str, cwd: str,
                     mcp_servers: list[dict[str, Any]] | None = None,
                     cursor_id: str | None = None) -> dict[str, Any]:
        caps = (self.agent_capabilities.get("sessionCapabilities") or {})
        if "fork" not in caps:
            raise AcpError("agent does not advertise sessionCapabilities.fork")
        extra: dict[str, Any] = {"sessionId": session_id}
        if cursor_id:
            extra["cursorId"] = cursor_id
        return self.request("session/fork", self._session_params(
            cwd, mcp_servers, extra)) or {}

    def session_prompt(self, session_id: str, text: str,
                       timeout_s: float | None = None) -> dict[str, Any]:
        self.updates.clear()
        result = self.request("session/prompt", {
            "sessionId": session_id,
            "prompt": [{"type": "text", "text": text}],
        }, timeout_s=timeout_s) or {}
        result = dict(result)
        result["updates"] = list(self.updates)
        result["text"] = assemble_agent_text(self.updates)
        return result

    def session_close(self, session_id: str) -> dict[str, Any]:
        caps = (self.agent_capabilities.get("sessionCapabilities") or {})
        if "close" not in caps:
            raise AcpError("agent does not advertise sessionCapabilities.close")
        return self.request("session/close", {"sessionId": session_id}) or {}

    def session_cancel(self, session_id: str) -> None:
        self.notify("session/cancel", {"sessionId": session_id})


def assemble_agent_text(updates: list[Mapping[str, Any]]) -> str:
    chunks: list[str] = []
    for params in updates:
        update = params.get("update") or params
        kind = update.get("sessionUpdate")
        if kind != "agent_message_chunk":
            continue
        content = update.get("content") or {}
        if isinstance(content, Mapping) and content.get("type") == "text":
            chunks.append(str(content.get("text") or ""))
        elif isinstance(content, str):
            chunks.append(content)
    return "".join(chunks)


def default_agent_command() -> list[str]:
    binary = os.environ.get("OPENCODE_BIN") or "opencode"
    extra = os.environ.get("OPENCODE_ACP_ARGS", "").strip()
    command = [binary, "acp"]
    if extra:
        command.extend(extra.split())
    return command
