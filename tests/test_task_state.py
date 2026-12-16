"""Stage 6 task-level state/accounting: observe-only, never stops."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ingest.chunk import Chunk, estimate_tokens
from ingest.memory import MemoryStore
from ingest.pack import pack_context
from ingest.store import ChunkStore
from ingest.tasks import (
    TaskError, TaskStore, failure_signature, task_summary_text,
    usage_summary, validate_task_id,
)


def _store_with_chunk():
    store = ChunkStore()
    store.add([Chunk(
        chunk_id="c1", source_type="spec", title="Clock stretching",
        text="target clock stretching acq_stretch tx_stretch " * 20,
        path="doc/theory_of_operation.md", start_line=185, end_line=191,
        tokens=120)])
    return store


class TaskStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "tasks"
        self.tasks = TaskStore(self.dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_get_list_roundtrip(self):
        state = self.tasks.create("fix stretch timeout", tier="debug",
                                  task_id="i2c-stretch", next_step="repro")
        self.assertEqual(state["status"], "active")
        got = self.tasks.get("i2c-stretch")
        self.assertEqual(got["goal"], "fix stretch timeout")
        self.assertEqual(got["usage"]["rounds"], 0)
        rows = self.tasks.list()
        self.assertEqual([r["task_id"] for r in rows], ["i2c-stretch"])
        self.assertEqual(self.tasks.list("done"), [])

    def test_create_duplicate_and_invalid_id(self):
        self.tasks.create("g", task_id="t1")
        with self.assertRaises(TaskError):
            self.tasks.create("g2", task_id="t1")
        for bad in ("../etc", "a/b", "", "x" * 65, "-lead"):
            with self.assertRaises(TaskError):
                validate_task_id(bad)
        with self.assertRaises(TaskError):
            self.tasks.get("missing-task")

    def test_atomic_write_no_tmp_left(self):
        self.tasks.create("g", task_id="t1")
        self.tasks.update("t1", next_step="step 2")
        self.assertEqual([p.name for p in self.dir.iterdir()], ["t1.json"])

    def test_corrupt_file_errors_not_overwritten(self):
        self.dir.mkdir(parents=True)
        (self.dir / "bad.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(TaskError):
            self.tasks.get("bad")
        with self.assertRaises(TaskError):
            self.tasks.update("bad", next_step="x")
        self.assertEqual((self.dir / "bad.json").read_text(), "{not json")

    def test_signature_deterministic_volatile_fields_stripped(self):
        a = failure_signature(tool="VCS", failure_class=["Stretch-Timeout"],
                              key_error="STRETCH_TIMEOUT at 2026-12-16 10:00:00 line:123",
                              path="dv/i2c_tb.sv:456")
        b = failure_signature(tool="vcs", failure_class="stretch-timeout",
                              key_error="stretch_timeout at 2026-12-17 11:22:33",
                              path="dv/i2c_tb.sv:789-790")
        self.assertEqual(a, b)
        c = failure_signature(tool="vcs", failure_class="nack",
                              key_error="NACK", path="dv/i2c_tb.sv")
        self.assertNotEqual(a, c)
        with self.assertRaises(TaskError):
            failure_signature()

    def test_no_progress_marker_only_never_stops(self):
        self.tasks.create("g", tier="debug", task_id="t1")
        sig = failure_signature(tool="vcs", key_error="STRETCH_TIMEOUT",
                                path="dv/tb.sv")
        for _ in range(3):
            self.tasks.record_round("t1", tier="debug", packed_tokens=1000,
                                    result="fail", signature=sig)
        state = self.tasks.get("t1")
        self.assertTrue(state["usage"]["no_progress"])
        self.assertEqual(state["usage"]["consecutive_same_signature"], 3)
        self.assertEqual(state["status"], "active")  # marker, not stopped
        # A changed signature resets; a pass resets too.
        self.tasks.record_round("t1", tier="debug", result="fail",
                                signature=failure_signature(tool="vcs", key_error="NACK"))
        self.assertFalse(self.tasks.get("t1")["usage"]["no_progress"])

    def test_threshold_markers_observe_only(self):
        self.tasks.create("g", tier="locate", task_id="t1")
        for _ in range(11):
            self.tasks.record_round("t1", tier="locate", packed_tokens=200_000)
        usage = self.tasks.get("t1")["usage"]
        self.assertTrue(usage["over_round_budget"])
        self.assertTrue(usage["over_token_budget"])
        self.assertTrue(usage["observe_only"])
        self.assertEqual(usage["rounds_by_tier"], {"locate": 11})

    def test_update_delta_tried_rejected_result(self):
        self.tasks.create("g", tier="debug", task_id="t1")
        self.tasks.record_round("t1", tier="debug", packed_tokens=500)
        state = self.tasks.update(
            "t1", tried={"approach": "raise timeout", "result": "fail"},
            rejected={"approach": "disable stretch", "reason": "spec forbids"},
            result="fail", tool="vcs", failure_class="stretch-timeout",
            key_error="STRETCH_TIMEOUT", path="dv/tb.sv:10",
            next_step="check FSM", output_tokens=42)
        self.assertEqual(state["current_failure"]["round"], 1)
        self.assertIn("stretch_timeout", state["current_failure"]["signature"])
        self.assertEqual(state["rounds"][0]["output_tokens"], 42)
        state = self.tasks.update("t1", result="pass")
        self.assertIsNone(state["current_failure"])
        with self.assertRaises(TaskError):
            self.tasks.update("t1", bogus_field=1)

    def test_summary_bounded_keeps_rejected(self):
        self.tasks.create("goal " * 50, tier="debug", task_id="t1")
        for i in range(6):
            self.tasks.update("t1", tried=f"approach {i} " + "x " * 40)
        self.tasks.update("t1", rejected={"approach": "bad idea",
                                          "reason": "violates spec"})
        text = task_summary_text(self.tasks.get("t1"), 120)
        self.assertLessEqual(estimate_tokens(text), 120)
        self.assertIn("rejected:", text)
        self.assertIn("bad idea", text)

    def test_pack_with_task_id_records_round_and_summary(self):
        self.tasks.create("fix stretch", tier="lookup", task_id="t1",
                          next_step="read ToO")
        acct = Path(self.tmp.name) / "acct.jsonl"
        result = pack_context(_store_with_chunk(), query="clock stretching",
                              task_id="t1", task_store=self.tasks,
                              accounting_path=acct)
        self.assertEqual(result.task_round, 1)
        self.assertIn("fix stretch", result.task_summary_text)
        self.assertLessEqual(result.task_summary_tokens,
                             result.reserved_instruction_tokens // 3)
        summary = result.summary()
        self.assertEqual(summary["task_id"], "t1")
        self.assertEqual(summary["packed_instruction_tokens"],
                         result.task_summary_tokens)
        rec = json.loads(acct.read_text().splitlines()[0])
        self.assertEqual(rec["task_id"], "t1")
        self.assertEqual(rec["buckets"]["instruction"]["used"],
                         result.task_summary_tokens)
        self.assertEqual(self.tasks.get("t1")["usage"]["rounds"], 1)

    def test_pack_without_task_unchanged(self):
        acct = Path(self.tmp.name) / "acct.jsonl"
        result = pack_context(_store_with_chunk(), query="clock stretching",
                              accounting_path=acct)
        self.assertIsNone(result.task_id)
        self.assertEqual(result.task_summary_text, "")
        rec = json.loads(acct.read_text().splitlines()[0])
        self.assertIsNone(rec["task_id"])

    def test_pack_unknown_task_errors_before_pack(self):
        with self.assertRaises(TaskError):
            pack_context(_store_with_chunk(), query="clock stretching",
                         task_id="nope", task_store=self.tasks,
                         accounting=False)

    def test_archive_done_task_into_memory(self):
        self.tasks.create("fix stretch", task_id="t1")
        mem = MemoryStore(Path(self.tmp.name) / "mem.jsonl")
        with self.assertRaises(TaskError):
            self.tasks.archive("t1", mem, path="doc/too.md",
                               start_line=185, end_line=191)
        self.tasks.update("t1", status="done",
                          tried={"approach": "FSM fix", "result": "pass"})
        out = self.tasks.archive("t1", mem, path="doc/theory_of_operation.md",
                                 start_line=185, end_line=191)
        self.assertEqual(out["memory_item"]["memory_type"], "conclusion")
        self.assertIn("theory_of_operation.md:185-191",
                      out["memory_item"]["citation"])
        self.assertIn(out["memory_item"]["item_id"],
                      out["task"]["memory_refs"])
        self.assertEqual(len(mem.items), 1)

    def test_usage_summary_empty(self):
        usage = usage_summary({"tier": "lookup", "rounds": []})
        self.assertEqual(usage["rounds"], 0)
        self.assertFalse(usage["no_progress"])


if __name__ == "__main__":
    unittest.main()
