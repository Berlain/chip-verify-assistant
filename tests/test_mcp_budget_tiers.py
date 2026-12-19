"""Stage 3 MCP budget-tier exposure tests (docs/budget-tiers-design.md).

These exercise the tool layer and schemas without a chunk index: get_budget
needs no index, invalid tiers fail before any packing, and assembly order is
checked on the export helper. End-to-end debug packing is covered by the MCP
smoke test in CI.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ingest.budget_config import BudgetConfigError
from verif_mcp.pack_export import ASSEMBLY_ORDER, export_pack
from verif_mcp.server import _tool_schemas, bind_tools
from verif_mcp.tools import VerifTools


def _tools() -> VerifTools:
    tmp = tempfile.mkdtemp(prefix="verif-mcp-tier-test-")
    return VerifTools(root=Path(tmp), index=Path(tmp) / "index.jsonl",
                      memory=Path(tmp) / "memory.jsonl")


class GetBudgetTests(unittest.TestCase):
    def test_no_config_legacy_default_plus_tier_table(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            out = _tools().get_budget()
        # Legacy fields/numbers unchanged.
        self.assertEqual(out["input_budget"], 32000)
        self.assertEqual(out["retrieved_budget"], 20000)
        self.assertEqual(out["memory_budget"], 6000)
        self.assertEqual(out["instruction_budget"], 6000)
        self.assertEqual(out["output_reserve_tokens"], 8000)
        self.assertEqual(out["max_input_budget"], 64000)
        # Stage 3 additions.
        self.assertEqual(out["hard_max_input_budget"], 128000)
        self.assertEqual(out["default_tier"], "lookup")
        self.assertIsNone(out["max_tier"])
        self.assertEqual(set(out["tiers"]), {"lookup", "locate", "debug"})
        self.assertEqual(out["tiers"]["debug"]["input_budget"], 128000)
        self.assertEqual(out["tiers"]["debug"]["log_budget"], 32000)
        self.assertEqual(out["tiers"]["locate"]["retrieved_budget"], 44000)

    def test_tier_parameter_returns_that_tier_split(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            out = _tools().get_budget(tier="debug")
        self.assertEqual(out["tier"], "debug")
        self.assertEqual(out["input_budget"], 128000)
        self.assertEqual(out["retrieved_budget"], 64000)
        self.assertEqual(out["log_budget"], 32000)
        self.assertEqual(out["output_reserve_tokens"], 16000)
        self.assertFalse(out["tier_capped"])

    def test_env_default_and_parameter_priority(self):
        env = {"VERIF_BUDGET_TIER": "locate"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(_tools().get_budget()["tier"], "locate")
            self.assertEqual(
                _tools().get_budget(tier="lookup")["tier"], "lookup")

    def test_max_tier_caps_and_marks(self):
        env = {"VERIF_BUDGET_MAX_TIER": "locate"}
        with mock.patch.dict(os.environ, env, clear=True):
            out = _tools().get_budget(tier="debug")
        self.assertEqual(out["tier"], "locate")
        self.assertEqual(out["requested_tier"], "debug")
        self.assertTrue(out["tier_capped"])
        self.assertEqual(out["input_budget"], 64000)

    def test_invalid_tier_errors_clearly(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(BudgetConfigError) as ctx:
                _tools().get_budget(tier="huge")
        self.assertIn("tier", str(ctx.exception))


class SchemaAndBindingTests(unittest.TestCase):
    def test_tier_parameter_in_schemas(self):
        schemas = {t["name"]: t for t in _tool_schemas()}
        for name in ("pack_context", "pack_context_stepwise", "get_budget"):
            props = schemas[name]["inputSchema"]["properties"]
            self.assertEqual(props["tier"]["enum"],
                             ["lookup", "locate", "debug"], name)
            # No schema default for input_budget: omitting it must let the
            # tier total apply instead of forcing the legacy 32K.
            self.assertNotIn("default", props["input_budget"], name)

    def test_check_stop_tool_and_no_resume_tool(self):
        # A5/H4: task_check_stop is the model-facing judge; resume
        # must not exist in the MCP tool list or the SKILL tool list.
        names = [t["name"] for t in _tool_schemas()]
        self.assertIn("task_check_stop", names)
        self.assertNotIn("task_resume", names)
        self.assertEqual(set(names), set(bind_tools(_tools())))
        skill = (Path(__file__).resolve().parents[1]
                 / ".agents/skills/verif-assistant/SKILL.md")
        self.assertNotIn("task_resume", skill.read_text(encoding="utf-8"))
        self.assertIn("task_check_stop",
                      skill.read_text(encoding="utf-8"))

    def test_invalid_tier_rejected_before_packing(self):
        handlers = bind_tools(_tools())
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(BudgetConfigError):
                handlers["pack_context"]({"query": "x", "tier": "huge"})


class AssemblyOrderTests(unittest.TestCase):
    def test_stable_prefix_order(self):
        self.assertEqual(
            list(ASSEMBLY_ORDER),
            ["system_prompt", "verification_memory",
             "retrieved_context", "failure_log", "user_question"])

    def test_pack_files_listed_memory_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = export_pack(
                query="q", retrieved_text="retrieved\n", memory_text="memory\n",
                retrieved_citations=[], memory_citations=[],
                dest_root=Path(tmp))
        roles = [f["role"] for f in out["pack_files"]]
        self.assertLess(roles.index("memory_text"),
                        roles.index("retrieved_text"))
        self.assertEqual(out["assembly_order"], list(ASSEMBLY_ORDER))


if __name__ == "__main__":
    unittest.main()
