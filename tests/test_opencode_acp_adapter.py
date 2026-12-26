"""OpenCode ACP persistent-session adapter tests.

Uses a self-contained mock ACP stdio server. No network, no OpenCode
binary, no model. HTTP MCP checks bind loopback only.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools" / "opencode-acp-persistent"
MOCK = Path(__file__).resolve().parent / "mock_opencode_acp_server.py"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(ROOT / "src"))

from acp_client import AcpClient, AcpError  # noqa: E402
from budget import (  # noqa: E402
    DEFAULT_INPUT_BUDGET,
    INPUT_BUDGET_CAP,
    BudgetError,
    assess_tokens,
    resolve_input_budget,
)
from mcp_attach import http_verif_mcp, mcp_servers_for, stdio_verif_mcp  # noqa: E402
from mcp_http import serve as serve_mcp_http  # noqa: E402
from policy import decide_client_request, decide_permission, normalize_policy  # noqa: E402
from session_store import SessionStore, normalize_usage  # noqa: E402


def mock_command() -> list[str]:
    return [sys.executable, str(MOCK)]


class TestBudget(unittest.TestCase):
    def test_default_is_locked_32k(self) -> None:
        resolved = resolve_input_budget(None)
        self.assertEqual(resolved["input_budget"], DEFAULT_INPUT_BUDGET)
        self.assertEqual(DEFAULT_INPUT_BUDGET, 32 * 1024)
        self.assertFalse(resolved["default_raised"])
        self.assertFalse(resolved["budget_clamped"])

    def test_explicit_over_cap_is_clamped_not_silent(self) -> None:
        resolved = resolve_input_budget(128 * 1024)
        self.assertEqual(resolved["input_budget"], INPUT_BUDGET_CAP)
        self.assertTrue(resolved["budget_clamped"])
        self.assertEqual(resolved["requested_input_budget"], 128 * 1024)
        self.assertFalse(resolved["default_raised"])

    def test_invalid_budget_errors(self) -> None:
        with self.assertRaises(BudgetError):
            resolve_input_budget(0)

    def test_warns_when_approaching_or_over(self) -> None:
        budget = resolve_input_budget(None)
        approaching = assess_tokens(int(DEFAULT_INPUT_BUDGET * 0.8), budget)
        self.assertTrue(approaching["approaching"])
        self.assertIsNotNone(approaching["warning"])
        over = assess_tokens(DEFAULT_INPUT_BUDGET + 1, budget)
        self.assertTrue(over["over_budget"])
        self.assertTrue(over["over_default"])
        cap = assess_tokens(INPUT_BUDGET_CAP + 1, budget)
        self.assertTrue(cap["over_cap"])
        self.assertFalse(cap["default_raised"])


class TestPolicy(unittest.TestCase):
    def test_default_policy_is_observe(self) -> None:
        self.assertEqual(normalize_policy(None), "observe")

    def test_unknown_policy_errors(self) -> None:
        with self.assertRaises(ValueError):
            normalize_policy("yolo")

    def test_observe_allows_write_permission(self) -> None:
        decision = decide_permission("observe", {
            "toolCall": {"kind": "edit", "title": "Edit file"},
            "options": [
                {"optionId": "once", "kind": "allow_once"},
                {"optionId": "reject", "kind": "reject_once"},
            ],
        })
        self.assertTrue(decision["allow"])
        self.assertEqual(decision["outcome"]["optionId"], "once")
        self.assertTrue(decision["would_block"])

    def test_read_only_rejects_write_permission(self) -> None:
        decision = decide_permission("read_only", {
            "toolCall": {"kind": "edit", "title": "Edit file"},
            "options": [
                {"optionId": "once", "kind": "allow_once"},
                {"optionId": "reject", "kind": "reject_once"},
            ],
        })
        self.assertFalse(decision["allow"])
        self.assertEqual(decision["outcome"]["optionId"], "reject")

    def test_read_only_allows_read_permission(self) -> None:
        decision = decide_permission("read_only", {
            "toolCall": {"kind": "read", "title": "Read file"},
            "options": [
                {"optionId": "once", "kind": "allow_once"},
                {"optionId": "reject", "kind": "reject_once"},
            ],
        })
        self.assertTrue(decision["allow"])

    def test_read_only_rejects_terminal_request(self) -> None:
        decision = decide_client_request("read_only", "terminal/create",
                                         {"command": "ls"})
        self.assertEqual(decision["action"], "error")
        self.assertFalse(decision["audit"]["allow"])


class TestMcpAttach(unittest.TestCase):
    def test_stdio_descriptor_points_at_verif_mcp(self) -> None:
        desc = stdio_verif_mcp(ROOT)
        self.assertEqual(desc["name"], "verif-assistant")
        self.assertTrue(desc["command"].endswith("scripts/verif-mcp"))
        self.assertEqual(mcp_servers_for("off"), [])
        self.assertEqual(mcp_servers_for("stdio", repo=ROOT)[0]["name"],
                         "verif-assistant")

    def test_http_descriptor(self) -> None:
        desc = http_verif_mcp("http://127.0.0.1:9/mcp")
        self.assertEqual(desc["type"], "http")
        servers = mcp_servers_for("http", http_url="http://127.0.0.1:9/mcp")
        self.assertEqual(servers[0]["url"], "http://127.0.0.1:9/mcp")


class TestSessionStore(unittest.TestCase):
    def test_named_session_roundtrip_and_usage_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(tmp)
            store.put("alpha", {"sessionId": "sess_1", "cwd": "/tmp",
                                "status": "open"})
            got = store.get("alpha")
            self.assertEqual(got["sessionId"], "sess_1")
            usage = normalize_usage({
                "inputTokens": 10,
                "outputTokens": 2,
                "cachedReadTokens": 7,
                "cachedWriteTokens": 1,
                "thoughtTokens": 3,
            })
            self.assertEqual(usage["totalTokens"], 12)
            store.log_telemetry({"name": "alpha", "usage": usage})
            line = Path(tmp, "telemetry.jsonl").read_text(encoding="utf-8")
            row = json.loads(line)
            self.assertEqual(row["usage"]["cachedReadTokens"], 7)
            self.assertEqual(row["usage"]["thoughtTokens"], 3)


class TestAcpClientMock(unittest.TestCase):
    def setUp(self) -> None:
        self.cwd = str(ROOT)
        self.client = AcpClient(mock_command(), policy="observe", timeout_s=5)
        self.client.start()
        self.init = self.client.initialize()

    def tearDown(self) -> None:
        self.client.close()

    def test_initialize_capabilities(self) -> None:
        caps = self.init["agentCapabilities"]
        self.assertEqual(self.init["protocolVersion"], 1)
        self.assertTrue(caps["loadSession"])
        self.assertEqual(caps["mcpCapabilities"], {"http": True, "sse": False})
        self.assertIn("resume", caps["sessionCapabilities"])
        self.assertIn("fork", caps["sessionCapabilities"])
        self.assertIn("close", caps["sessionCapabilities"])

    def test_new_prompt_usage_and_text(self) -> None:
        created = self.client.session_new(self.cwd, [])
        sid = created["sessionId"]
        self.assertTrue(sid)
        self.assertEqual(created["configOptions"][0]["id"], "model")
        result = self.client.session_prompt(sid, "hello adapter")
        self.assertEqual(result["stopReason"], "end_turn")
        self.assertIn("echo:hello adapter", result["text"])
        usage = result["usage"]
        for key in ("inputTokens", "outputTokens", "totalTokens",
                    "cachedReadTokens", "cachedWriteTokens", "thoughtTokens"):
            self.assertIn(key, usage)
        self.client.session_close(sid)

    def test_load_replays_history_resume_does_not(self) -> None:
        created = self.client.session_new(self.cwd, [])
        sid = created["sessionId"]
        self.client.session_prompt(sid, "persist me")
        self.client.updates.clear()
        loaded = self.client.session_load(sid, self.cwd, [])
        self.assertIsInstance(loaded, dict)
        replay_kinds = [
            (item.get("update") or {}).get("sessionUpdate")
            for item in self.client.updates
        ]
        self.assertIn("user_message_chunk", replay_kinds)
        self.assertIn("agent_message_chunk", replay_kinds)
        self.client.updates.clear()
        self.client.session_resume(sid, self.cwd, [])
        resume_kinds = [
            (item.get("update") or {}).get("sessionUpdate")
            for item in self.client.updates
        ]
        self.assertNotIn("user_message_chunk", resume_kinds)

    def test_fork_returns_new_session(self) -> None:
        created = self.client.session_new(self.cwd, [])
        sid = created["sessionId"]
        self.client.session_prompt(sid, "fork source")
        forked = self.client.session_fork(sid, self.cwd, [])
        self.assertNotEqual(forked["sessionId"], sid)
        result = self.client.session_prompt(forked["sessionId"], "on fork")
        self.assertIn("echo:on fork", result["text"])

    def test_relative_cwd_rejected(self) -> None:
        with self.assertRaises(AcpError):
            self.client.session_new("relative/path", [])

    def test_permission_observe_allows_write(self) -> None:
        created = self.client.session_new(self.cwd, [])
        result = self.client.session_prompt(
            created["sessionId"], "NEED_PERMISSION WRITE")
        self.assertIn("echo:NEED_PERMISSION WRITE", result["text"])

    def test_permission_read_only_denies_write(self) -> None:
        self.client.close()
        self.client = AcpClient(mock_command(), policy="read_only", timeout_s=5)
        self.client.start()
        self.client.initialize()
        created = self.client.session_new(self.cwd, [])
        result = self.client.session_prompt(
            created["sessionId"], "NEED_PERMISSION WRITE")
        self.assertIn("denied", result["text"])

    def test_permission_read_only_allows_read(self) -> None:
        self.client.close()
        self.client = AcpClient(mock_command(), policy="read_only", timeout_s=5)
        self.client.start()
        self.client.initialize()
        created = self.client.session_new(self.cwd, [])
        result = self.client.session_prompt(
            created["sessionId"], "NEED_PERMISSION READ")
        self.assertIn("echo:NEED_PERMISSION READ", result["text"])

    def test_high_usage_crosses_default_budget(self) -> None:
        created = self.client.session_new(self.cwd, [])
        result = self.client.session_prompt(created["sessionId"], "HIGH_USAGE")
        assessed = assess_tokens(result["usage"]["inputTokens"],
                                 resolve_input_budget(None))
        self.assertTrue(assessed["over_default"])
        self.assertIsNotNone(assessed["warning"])


class TestNamedCli(unittest.TestCase):
    def test_named_session_persists_across_invocations(self) -> None:
        import run_acp

        with tempfile.TemporaryDirectory() as tmp:
            cmd = json.dumps(mock_command())
            os.environ["MOCK_ACP_STATE"] = str(Path(tmp) / "mock-acp.json")
            try:
                rc = run_acp.main([
                    "--state-dir", tmp,
                    "--cwd", str(ROOT),
                    "--agent-cmd", cmd,
                    "--timeout", "5",
                    "prompt", "--name", "demo", "--text", "first turn",
                ])
                self.assertEqual(rc, 0)
                store = SessionStore(tmp)
                first = store.get("demo")
                self.assertIsNotNone(first)
                sid = first["sessionId"]
                rc = run_acp.main([
                    "--state-dir", tmp,
                    "--cwd", str(ROOT),
                    "--agent-cmd", cmd,
                    "--timeout", "5",
                    "--reattach", "resume",
                    "prompt", "--name", "demo", "--text", "second turn",
                ])
                self.assertEqual(rc, 0)
                second = store.get("demo")
                self.assertEqual(second["sessionId"], sid)
                self.assertEqual(second["lastAttach"], "session/resume")
                turns = Path(tmp, "turns.jsonl").read_text(encoding="utf-8").strip().splitlines()
                self.assertEqual(len(turns), 2)
                telemetry = json.loads(
                    Path(tmp, "telemetry.jsonl").read_text(encoding="utf-8").splitlines()[0]
                )
                self.assertIn("cachedReadTokens", telemetry["usage"])
                rc = run_acp.main([
                    "--state-dir", tmp,
                    "--cwd", str(ROOT),
                    "--agent-cmd", cmd,
                    "--timeout", "5",
                    "--reattach", "load",
                    "prompt", "--name", "demo", "--text", "third turn",
                ])
                self.assertEqual(rc, 0)
                loaded = store.get("demo")
                self.assertEqual(loaded["lastAttach"], "session/load")
            finally:
                os.environ.pop("MOCK_ACP_STATE", None)

    def test_cli_fork_and_close(self) -> None:
        import run_acp

        with tempfile.TemporaryDirectory() as tmp:
            cmd = json.dumps(mock_command())
            os.environ["MOCK_ACP_STATE"] = str(Path(tmp) / "mock-acp.json")
            try:
                self.assertEqual(run_acp.main([
                    "--state-dir", tmp, "--cwd", str(ROOT),
                    "--agent-cmd", cmd, "--timeout", "5",
                    "new", "--name", "src",
                ]), 0)
                self.assertEqual(run_acp.main([
                    "--state-dir", tmp, "--cwd", str(ROOT),
                    "--agent-cmd", cmd, "--timeout", "5",
                    "fork", "--name", "src", "--as-name", "dst",
                ]), 0)
                store = SessionStore(tmp)
                self.assertNotEqual(store.get("src")["sessionId"],
                                    store.get("dst")["sessionId"])
                self.assertEqual(run_acp.main([
                    "--state-dir", tmp, "--cwd", str(ROOT),
                    "--agent-cmd", cmd, "--timeout", "5",
                    "close", "--name", "src",
                ]), 0)
                self.assertEqual(store.get("src")["status"], "closed")
            finally:
                os.environ.pop("MOCK_ACP_STATE", None)


class TestHttpMcpLoopback(unittest.TestCase):
    def test_http_wrapper_initialize_and_get_budget(self) -> None:
        httpd, bridge, url = serve_mcp_http("127.0.0.1", 0, repo=ROOT)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            init = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "acp-http-test", "version": "0"},
                },
            }
            req = urllib.request.Request(
                url, data=json.dumps(init).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(payload["id"], 1)
            self.assertEqual(payload["result"]["serverInfo"]["name"],
                             "verif-assistant")
            note = urllib.request.Request(
                url,
                data=json.dumps({
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized",
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(note, timeout=10) as resp:
                self.assertEqual(resp.status, 202)
            budget_req = urllib.request.Request(
                url,
                data=json.dumps({
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "get_budget", "arguments": {}},
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(budget_req, timeout=10) as resp:
                budget = json.loads(resp.read().decode("utf-8"))
            text = budget["result"]["content"][0]["text"]
            self.assertIn("lookup", text)
        finally:
            httpd.shutdown()
            httpd.server_close()
            bridge.close()

    def test_http_wrapper_rejects_non_loopback_bind(self) -> None:
        with self.assertRaises(ValueError):
            serve_mcp_http("0.0.0.0", 0, repo=ROOT)


if __name__ == "__main__":
    unittest.main()
