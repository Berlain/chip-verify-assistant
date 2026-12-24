#!/usr/bin/env python3
"""Newline-JSON (Claude Code MCP stdio) <-> Content-Length framed
(verif_mcp server) bridge. Harness-side wiring only; the server and
its tool semantics are unchanged. Env (VERIF_ROOT/PYTHONPATH/PATH)
passes through to the server subprocess.

A2a switch (PERSISTENT_A2A=1): gen_gate replies are replaced by
the bounded summary from gen.persistent_gate_summary (O-2)
before they reach the main session; full record stays server
side. Default off: replies pass through byte-identical (B0).
Any parse/import failure passes the original reply through and
logs to stderr -- summarization must never break the gate."""
import json, os, shutil, subprocess, sys, threading
from pathlib import Path

def sync_gen():
    """Copy ws/gen -> <VERIF_ROOT>/gen (real files) before gen_gate.
    A symlinked gen dir is rejected by the sim stage
    (sources: symlink not allowed), found 2026-12-24."""
    ws_gen = os.environ.get("PERSISTENT_WS_GEN", "")
    root = os.environ.get("VERIF_ROOT", "")
    if not ws_gen or not root:
        return
    src = Path(ws_gen); dst = Path(root) / "gen"
    if dst.is_symlink():
        dst.unlink()
    if dst.exists():
        shutil.rmtree(dst)
    if src.exists():
        shutil.copytree(src, dst)

GATE_IDS = set()
A2A = os.environ.get("PERSISTENT_A2A") == "1"

def summarize_reply(body):
    """Replace a gen_gate result text with its A2a summary."""
    msg = json.loads(body)
    if msg.get("id") not in GATE_IDS:
        return body
    GATE_IDS.discard(msg.get("id"))
    content = (msg.get("result") or {}).get("content") or []
    for item in content:
        if item.get("type") == "text":
            record = json.loads(item["text"])
            from gen.persistent_gate_summary import summarize_gate
            item["text"] = json.dumps(
                summarize_gate(record), ensure_ascii=False, indent=2)
    return json.dumps(msg, ensure_ascii=False).encode()

def pump_replies(proc):
    out = sys.stdout.buffer
    while True:
        headers = {}
        while True:
            line = proc.stdout.readline()
            if not line:
                return
            if line in (b"\r\n", b"\n"):
                break
            if b":" in line:
                k, v = line.decode("ascii", "ignore").split(":", 1)
                headers[k.strip().lower()] = v.strip()
        n = int(headers.get("content-length", "0"))
        if n <= 0:
            continue
        body = proc.stdout.read(n)
        if len(body) < n:
            return
        if A2A:
            try:
                body = summarize_reply(body)
            except Exception as exc:
                print(f"mcp_bridge a2a summarize failed: {exc}",
                      file=sys.stderr)
        out.write(body + b"\n")
        out.flush()

def main():
    proc = subprocess.Popen(
        [sys.executable, "-m", "verif_mcp"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=dict(os.environ))
    t = threading.Thread(target=pump_replies, args=(proc,), daemon=True)
    t.start()
    try:
        for line in sys.stdin.buffer:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
                if (msg.get("method") == "tools/call"
                        and (msg.get("params") or {}).get("name") == "gen_gate"):
                    sync_gen()
                    if A2A and "id" in msg:
                        GATE_IDS.add(msg["id"])
            except Exception as exc:
                print(f"mcp_bridge sync failed: {exc}", file=sys.stderr)
            proc.stdin.write(
                f"Content-Length: {len(line)}\r\n\r\n".encode("ascii") + line)
            proc.stdin.flush()
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
        proc.wait(timeout=10)

if __name__ == "__main__":
    main()
