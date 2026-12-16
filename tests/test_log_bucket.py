"""Stage 4 debug log-bucket tests (docs/budget-tiers-design.md)."""

import tempfile
import unittest
from pathlib import Path

from ingest.chunk import Chunk
from ingest.log_bucket import pack_log_bucket
from ingest.memory import MemoryStore
from ingest.pack import pack_context
from ingest.store import ChunkStore
from verif_mcp.pack_export import ASSEMBLY_ORDER
from verif_mcp.server import _tool_schemas

SIM_LOG = """SAMPLE FIXTURE — fictional VCS/UVM sim log. Not a real run.
Chronologic VCS simulator copyright (c) Synopsys Inc.
Command: simv +UVM_TESTNAME=i2c_target_stretch_timeout
UVM_INFO @ 1000: reporter [RNTST] Running test i2c_target_stretch_timeout...
UVM_ERROR @ 850000: uvm_test_top.env.scoreboard [STRETCH_TIMEOUT] TIMEOUT_CTRL expired, cio_scl_i still 0
Test i2c_target_stretch_timeout FAILED
UVM_ERROR :    1
"""


def _store_with_chunk() -> ChunkStore:
    store = ChunkStore()
    store.add([Chunk(
        chunk_id="c1", source_type="spec", path="doc/i2c.md",
        title="Stretch", start_line=1, end_line=3,
        text="target clock stretching holds SCL low", tokens=6,
    )])
    return store


class LogBucketTests(unittest.TestCase):
    def test_log_file_fills_bucket_with_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "sim.log"
            log.write_text(SIM_LOG, encoding="utf-8")
            result = pack_context(
                _store_with_chunk(), query="clock stretching",
                tier="debug", log_sources=[log],
            )
        summary = result.summary()
        self.assertEqual(result.tier, "debug")
        self.assertEqual(summary["reserved_log_tokens"], 32_000)
        self.assertGreater(summary["packed_log_tokens"], 0)
        self.assertLessEqual(summary["packed_log_tokens"], 32_000)
        self.assertFalse(summary["log_truncated"])
        self.assertIn("STRETCH_TIMEOUT", result.log_text)
        self.assertTrue(result.log_items)
        for item in result.log_items:
            self.assertIn("sim.log:", item.citation)
            self.assertGreaterEqual(item.start_line, 1)
        self.assertEqual(summary["input_budget"], 128_000)

    def test_log_text_and_memory_item_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "memory.jsonl")
            item = store.write(
                "tool_result", "UVM_ERROR stretch timeout evidence",
                "sim/run.log", 6, 7, title="sim failure",
            )
            bucket = pack_log_bucket(
                [{"text": SIM_LOG, "path": "sim/inline.log"},
                 {"item_id": item.item_id}],
                32_000, memory_store=store,
            )
        self.assertGreater(bucket.packed_tokens, 0)
        self.assertIn("STRETCH_TIMEOUT", bucket.text)
        self.assertIn("sim/run.log:6-7", bucket.text)

    def test_over_budget_truncates_by_importance_and_marks(self):
        filler = "\n".join(
            f"UVM_INFO @ {i}: reporter [FILL] filler line number {i} with extra words here"
            for i in range(400)
        )
        text = SIM_LOG + filler + "\n"
        bucket = pack_log_bucket(
            [{"text": text, "path": "sim/big.log"}], 300)
        self.assertTrue(bucket.truncated)
        self.assertTrue(bucket.dropped)
        self.assertLessEqual(bucket.packed_tokens, 300)
        # Header + error evidence survive; filler is what gets dropped.
        self.assertIn("STRETCH_TIMEOUT", bucket.text)
        self.assertTrue(all(d.reason == "over log budget" for d in bucket.dropped))

    def test_waveform_rejected_everywhere(self):
        with self.assertRaises(ValueError):
            pack_log_bucket(["waves/top.fsdb"], 32_000)
        with self.assertRaises(ValueError):
            pack_log_bucket(
                [{"text": SIM_LOG, "path": "waves/top.vcd"}], 32_000)
        with self.assertRaises(ValueError):
            pack_context(
                _store_with_chunk(), query="clock stretching",
                tier="debug", log_sources=["waves/top.vpd"],
            )

    def test_non_debug_tier_with_logs_errors(self):
        with self.assertRaises(ValueError) as ctx:
            pack_context(
                _store_with_chunk(), query="clock stretching",
                tier="lookup", log_sources=[{"text": SIM_LOG}],
            )
        self.assertIn("debug", str(ctx.exception))

    def test_capped_downgrade_drops_logs_with_marker(self):
        result = pack_context(
            _store_with_chunk(), query="clock stretching",
            tier="debug", max_tier="locate",
            log_sources=[{"text": SIM_LOG, "path": "sim/run.log"}],
        )
        self.assertTrue(result.tier_capped)
        self.assertEqual(result.tier, "locate")
        self.assertEqual(result.packed_log_tokens, 0)
        self.assertTrue(result.log_truncated)
        self.assertTrue(result.dropped_log)
        self.assertEqual(
            result.dropped_log[0].reason, "no log bucket at this tier")

    def test_debug_without_logs_bucket_empty_and_honest(self):
        result = pack_context(
            _store_with_chunk(), query="clock stretching", tier="debug")
        summary = result.summary()
        self.assertEqual(summary["reserved_log_tokens"], 32_000)
        self.assertEqual(summary["packed_log_tokens"], 0)
        self.assertEqual(summary["unused_log_tokens"], 32_000)
        self.assertEqual(summary["packed_log_items"], 0)
        self.assertFalse(summary["log_truncated"])
        self.assertEqual(result.log_text, "")

    def test_non_debug_without_logs_unchanged(self):
        result = pack_context(_store_with_chunk(), query="clock stretching")
        summary = result.summary()
        self.assertEqual(summary["input_budget"], 32_000)
        self.assertEqual(summary["reserved_log_tokens"], 0)
        self.assertEqual(summary["packed_log_tokens"], 0)
        self.assertEqual(result.log_text, "")

    def test_debug_hard_top_with_logs(self):
        result = pack_context(
            _store_with_chunk(), query="clock stretching",
            tier="debug", input_budget=999_999,
            log_sources=[{"text": SIM_LOG, "path": "sim/run.log"}],
        )
        self.assertEqual(result.input_budget, 128_000)
        self.assertTrue(result.budget_clamped)
        total = (result.packed_tokens + result.packed_memory_tokens
                 + result.packed_log_tokens)
        self.assertLessEqual(total, 128_000)

    def test_unknown_item_id_and_missing_file_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "memory.jsonl")
            with self.assertRaises(ValueError):
                pack_log_bucket([{"item_id": "tool_result:nope"}], 1000,
                                memory_store=store)
        with self.assertRaises(ValueError):
            pack_log_bucket(["/nonexistent/sim.log"], 1000)

    def test_assembly_order_log_before_question(self):
        self.assertEqual(
            list(ASSEMBLY_ORDER),
            ["system_prompt", "verification_memory", "retrieved_context",
             "failure_log", "user_question"])

    def test_mcp_schema_has_log_parameters(self):
        schemas = {t["name"]: t for t in _tool_schemas()}
        for name in ("pack_context", "pack_context_stepwise"):
            props = schemas[name]["inputSchema"]["properties"]
            for key in ("log_file", "log_files", "log_text",
                        "log_item_ids", "log_kind"):
                self.assertIn(key, props, f"{name}.{key}")


if __name__ == "__main__":
    unittest.main()
