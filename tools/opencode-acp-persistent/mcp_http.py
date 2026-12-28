#!/usr/bin/env python3
"""Local HTTP JSON-RPC wrapper around the stdio verif-assistant MCP.

OpenCode ACP advertises mcpCapabilities.http. This process binds
127.0.0.1 only, speaks MCP JSON-RPC on POST /mcp, and forwards to
scripts/verif-mcp using Content-Length frames. No outbound network.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def _write_content_length(out, body: bytes) -> None:
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    out.write(header + body)
    out.flush()


def _read_content_length(inp) -> bytes | None:
    headers: dict[str, str] = {}
    while True:
        line = inp.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        try:
            raw = line.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if ":" not in raw:
            continue
        key, value = raw.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    if "content-length" not in headers:
        return None
    length = int(headers["content-length"])
    body = inp.read(length)
    if len(body) < length:
        return None
    return body


class StdioMcpBridge:
    def __init__(self, command: list[str], env: dict[str, str] | None = None,
                 cwd: str | None = None) -> None:
        self.proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
        )
        self._lock = threading.Lock()

    def request(self, message: dict[str, Any]) -> dict[str, Any] | None:
        if self.proc.stdin is None or self.proc.stdout is None:
            raise RuntimeError("MCP stdio pipes are closed")
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        with self._lock:
            _write_content_length(self.proc.stdin, body)
            if "id" not in message:
                return None
            raw = _read_content_length(self.proc.stdout)
        if raw is None:
            raise RuntimeError("MCP stdio server closed stdout")
        return json.loads(raw.decode("utf-8"))

    def close(self) -> None:
        if self.proc.stdin:
            try:
                self.proc.stdin.close()
            except BrokenPipeError:
                pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=3)
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


def default_mcp_command(repo: Path | None = None) -> list[str]:
    root = Path(repo) if repo is not None else REPO
    return ["bash", str(root / "scripts" / "verif-mcp")]


def make_handler(bridge: StdioMcpBridge):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write("mcp-http: " + (fmt % args) + "\n")

        def _send(self, code: int, payload: bytes,
                  content_type: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/mcp":
                self._send(404, b'{"error":"not found"}')
                return
            # Streamable HTTP GET is unused; return a short JSON hint.
            self._send(405, b'{"error":"POST JSON-RPC to /mcp"}')

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/mcp":
                self._send(404, b'{"error":"not found"}')
                return
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length) if length else b""
            try:
                message = json.loads(raw.decode("utf-8") or "null")
            except json.JSONDecodeError:
                self._send(400, b'{"error":"invalid json"}')
                return
            if not isinstance(message, dict):
                self._send(400, b'{"error":"expected a JSON-RPC object"}')
                return
            try:
                reply = bridge.request(message)
            except Exception as exc:  # noqa: BLE001
                err = {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "error": {"code": -32603, "message": str(exc)},
                }
                self._send(500, json.dumps(err).encode("utf-8"))
                return
            if reply is None:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._send(200, json.dumps(reply, ensure_ascii=False).encode("utf-8"))

    return Handler


def serve(host: str = "127.0.0.1", port: int = 0,
          command: list[str] | None = None,
          repo: Path | None = None) -> tuple[ThreadingHTTPServer, StdioMcpBridge, str]:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("HTTP MCP wrapper binds loopback only")
    root = Path(repo) if repo is not None else REPO
    env = os.environ.copy()
    env["VERIF_ROOT"] = str(root)
    env["PYTHONPATH"] = str(root / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    bridge = StdioMcpBridge(command or default_mcp_command(root), env=env,
                            cwd=str(root))
    httpd = ThreadingHTTPServer((host, port), make_handler(bridge))
    bound_host, bound_port = httpd.server_address[:2]
    url = f"http://{bound_host}:{bound_port}/mcp"
    return httpd, bridge, url


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--repo", default=str(REPO))
    args = parser.parse_args(argv)
    httpd, bridge, url = serve(args.host, args.port, repo=Path(args.repo))
    print(f"MCP_HTTP_URL={url}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        bridge.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
