"""NDJSON <-> Content-Length framing, without DeepSeek Harness or a model."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "scripts" / "dsh-mcp-ndjson-bridge.py"


class TestNdjsonBridge(unittest.TestCase):
    def test_initialize_roundtrip_is_ndjson(self) -> None:
        env = os.environ.copy()
        env["VERIF_ROOT"] = str(ROOT)
        env.pop("DASHSCOPE_API_KEY", None)
        proc = subprocess.Popen(
            [sys.executable, str(BRIDGE)],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "ndjson-bridge-test", "version": "0"},
            },
        }
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        err = b""
        try:
            proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            proc.stdin.flush()
            line = proc.stdout.readline()
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
            err = proc.stderr.read()
            proc.stderr.close()
            proc.stdout.close()
        self.assertTrue(line, err.decode("utf-8", errors="replace") or "no stdout")
        self.assertFalse(line.lower().startswith(b"content-length"))
        payload = json.loads(line.decode("utf-8"))
        self.assertEqual(payload.get("id"), 1)
        result = payload.get("result") or {}
        self.assertEqual(result.get("protocolVersion"), "2024-11-05")
        self.assertEqual((result.get("serverInfo") or {}).get("name"), "verif-assistant")
        text = line.decode("utf-8")
        self.assertNotIn("DASHSCOPE", text)
        self.assertNotIn("Authorization", text)


if __name__ == "__main__":
    unittest.main()
