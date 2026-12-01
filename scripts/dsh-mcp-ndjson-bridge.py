#!/usr/bin/env python3
"""Stdio bridge: DeepSeek Harness MCP client (NDJSON) <-> verif-mcp (Content-Length).

DeepSeek Harness 0.2.2-rc.5 bundles @modelcontextprotocol/client 2.2.0,
whose stdio transport serializes JSON-RPC as newline-delimited JSON.
This project's verif-mcp server still speaks classic Content-Length
framing. Register this adapter as the DSH stdio command instead of
calling scripts/verif-mcp directly. The server itself is unchanged.

If a later DSH MCP client speaks Content-Length, point the harness at
scripts/verif-mcp and skip this bridge.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_ROOT = os.path.abspath(os.path.join(_SCRIPT_DIR, ".."))
ROOT = os.environ.get("VERIF_ROOT", _DEFAULT_ROOT)
CMD = ["bash", os.path.join(ROOT, "scripts", "verif-mcp")]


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


def client_to_server(proc: subprocess.Popen) -> None:
    assert proc.stdin is not None
    stdin = sys.stdin.buffer
    try:
        while True:
            line = stdin.readline()
            if not line:
                break
            body = line.strip()
            if not body:
                continue
            _write_content_length(proc.stdin, body)
    except BrokenPipeError:
        pass
    finally:
        try:
            proc.stdin.close()
        except BrokenPipeError:
            pass


def server_to_client(proc: subprocess.Popen) -> None:
    assert proc.stdout is not None
    stdout = sys.stdout.buffer
    try:
        while True:
            body = _read_content_length(proc.stdout)
            if body is None:
                break
            if not body.endswith(b"\n"):
                body += b"\n"
            stdout.write(body)
            stdout.flush()
    except BrokenPipeError:
        pass


def main() -> int:
    env = os.environ.copy()
    env.setdefault("VERIF_ROOT", ROOT)
    proc = subprocess.Popen(
        CMD,
        cwd=ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=sys.stderr,
        env=env,
    )
    t_in = threading.Thread(target=client_to_server, args=(proc,), daemon=True)
    t_out = threading.Thread(target=server_to_client, args=(proc,), daemon=True)
    t_in.start()
    t_out.start()
    t_in.join()
    t_out.join(timeout=8)
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
    return proc.returncode or 0


if __name__ == "__main__":
    raise SystemExit(main())
