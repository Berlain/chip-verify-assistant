"""Stage 6 task state/accounting + A5 stop enforcement (design section 5)."""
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
    BudgetExhaustedError, StopLimits, TaskError, TaskStore, check_claim,
    evaluate_stop, failure_signature, normalize_rejected, normalize_tried,
    task_summary_text, usage_summary, validate_task_id,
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
        # State file plus its H5 lock file; never a leftover temp file.
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()),
                         ["t1.json", "t1.lock"])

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

    def test_no_progress_marker_and_boundary_stop(self):
        self.tasks.create("g", tier="debug", task_id="t1")
        sig = failure_signature(tool="vcs", key_error="STRETCH_TIMEOUT",
                                path="dv/tb.sv")
        for _ in range(3):
            self.tasks.record_round("t1", tier="debug", packed_tokens=1000,
                                    result="fail", signature=sig)
        state = self.tasks.get("t1")
        self.assertTrue(state["usage"]["no_progress"])
        self.assertEqual(state["usage"]["consecutive_same_signature"], 3)
        self.assertEqual(state["status"], "active")
        # A5: the limit stops the task at the round boundary (summary
        # persisted, unresolved); recording a completed round itself
        # never refuses, refusal happens before new work starts.
        self.assertTrue(state["usage"]["stopped"])
        self.assertTrue(state["stop"]["summary"]["unresolved"])
        # A changed signature resets; a pass resets too.
        self.tasks.record_round("t1", tier="debug", result="fail",
                                signature=failure_signature(tool="vcs", key_error="NACK"))
        self.assertFalse(self.tasks.get("t1")["usage"]["no_progress"])

    def test_threshold_markers_and_stop_state(self):
        self.tasks.create("g", tier="locate", task_id="t1")
        for _ in range(11):
            self.tasks.record_round("t1", tier="locate", packed_tokens=200_000)
        usage = self.tasks.get("t1")["usage"]
        self.assertTrue(usage["over_round_budget"])
        self.assertTrue(usage["over_token_budget"])
        # A5: enforcement is on by default; observe-only only when the
        # calibration switch disables it (covered separately below).
        self.assertFalse(usage["observe_only"])
        self.assertTrue(usage["stopped"])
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


class TolerantDeltaTest(unittest.TestCase):
    """Loop-test fix 1: JSON-string tried/rejected must not degrade."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "tasks"
        self.tasks = TaskStore(self.dir)
        self.tasks.create("g", tier="debug", task_id="t1")

    def tearDown(self):
        self.tmp.cleanup()

    def test_json_string_tried_rejected_parsed(self):
        state = self.tasks.update(
            "t1",
            tried=json.dumps({"approach": "raise timeout", "result": "fail"}),
            rejected=json.dumps({"approach": "disable stretch",
                                 "reason": "spec forbids"}))
        self.assertEqual(state["tried"][0]["approach"], "raise timeout")
        self.assertEqual(state["tried"][0]["result"], "fail")
        self.assertEqual(state["rejected"][0]["reason"], "spec forbids")

    def test_json_array_and_plain_text(self):
        state = self.tasks.update(
            "t1",
            tried=json.dumps([{"approach": "a", "result": "fail"}, "b"]),
            rejected="plain rejected idea")
        self.assertEqual([r["approach"] for r in state["tried"]], ["a", "b"])
        self.assertEqual(state["rejected"][0],
                         {"approach": "plain rejected idea", "reason": ""})
        self.assertEqual(normalize_tried("x")[0]["approach"], "x")
        self.assertEqual(normalize_rejected({"summary": "y"})[0]["approach"], "y")

    def test_bad_json_errors_naming_field(self):
        with self.assertRaises(TaskError) as ctx:
            self.tasks.update("t1", tried='{"approach": "x",}')
        self.assertIn("tried", str(ctx.exception))
        with self.assertRaises(TaskError) as ctx:
            self.tasks.update("t1", rejected='[{"approach": ]')
        self.assertIn("rejected", str(ctx.exception))
        # Nothing was stored from the failed deltas.
        self.assertEqual(self.tasks.get("t1")["tried"], [])

    def test_create_accepts_tried_rejected(self):
        state = self.tasks.create(
            "g2", task_id="t2",
            tried='{"approach": "seed", "result": "unknown"}',
            rejected=[{"approach": "no", "reason": "why"}])
        self.assertEqual(state["tried"][0]["approach"], "seed")
        self.assertEqual(state["rejected"][0]["reason"], "why")

    def test_legacy_text_rows_compat_read(self):
        # Pre-fix degradation: JSON string stored as approach, reason "".
        legacy = {
            "schema": "verif-task/1", "task_id": "old", "goal": "g",
            "tier": "debug", "status": "active",
            "tried": ['{"approach": "raise timeout", "result": "fail"}',
                      "plain approach"],
            "rejected": [{"approach": '{"approach": "disable stretch", '
                                      '"reason": "spec forbids"}',
                          "reason": ""}],
            "current_failure": None, "next_step": "", "rounds": [],
            "memory_refs": [], "stop_reason": "",
        }
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "old.json").write_text(json.dumps(legacy), encoding="utf-8")
        state = self.tasks.get("old")
        self.assertEqual(state["tried"][0]["approach"], "raise timeout")
        self.assertEqual(state["tried"][0]["result"], "fail")
        self.assertEqual(state["tried"][1]["approach"], "plain approach")
        self.assertEqual(state["rejected"][0]["approach"], "disable stretch")
        self.assertEqual(state["rejected"][0]["reason"], "spec forbids")


class StopEnforcementTest(unittest.TestCase):
    """Debug-loop A5: limits stop for real (design section 5).

    Deterministic judge, graceful boundary stop, pack/sim refusal,
    human-only resume that never resets the signature count (H4/D6),
    harness-ledger token basis (M1), atomic judge-and-charge (H5).
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "tasks"

    def tearDown(self):
        self.tmp.cleanup()

    def _store(self, **limit_kwargs):
        return TaskStore(self.dir, stop_limits=StopLimits(**limit_kwargs))

    def test_evaluate_stop_all_dimensions(self):
        def state(**kw):
            base = {"task_id": "t", "goal": "g", "tier": "debug",
                    "status": "active", "rounds": [],
                    "harness_ledger": {"total_tokens": 0,
                                       "base_rounds_total": 0},
                    "sim": {}, "tool_calls": {"by_round": {}},
                    "resume_grants": []}
            base.update(kw)
            return base

        def dims(decision):
            return {r["dimension"] for r in decision.reasons}

        # Rounds: debug 20 / locate 10 / lookup unlimited.
        rounds20 = [{"result": "fail", "signature": f"s{i}"}
                    for i in range(20)]
        d = evaluate_stop(state(rounds=rounds20))
        self.assertTrue(d.stopped)
        self.assertIn("rounds", dims(d))
        d = evaluate_stop(state(tier="locate", rounds=rounds20[:10]))
        self.assertIn("rounds", dims(d))
        d = evaluate_stop(state(tier="lookup", rounds=rounds20 * 3))
        self.assertNotIn("rounds", dims(d))
        # One below the limit still continues (stop at the boundary
        # after the 20th round, not before it).
        d = evaluate_stop(state(rounds=rounds20[:19]))
        self.assertEqual(d.action, "continue")
        # Harness total tokens.
        d = evaluate_stop(state(harness_ledger={
            "total_tokens": 2_000_000, "base_rounds_total": 0}))
        self.assertIn("total_tokens", dims(d))
        # Same-signature no-progress.
        same = [{"result": "fail", "signature": "sig"}] * 3
        d = evaluate_stop(state(rounds=same))
        self.assertIn("no_progress", dims(d))
        # Consecutive sim timeouts.
        d = evaluate_stop(state(sim={"consecutive_timeouts": 3}))
        self.assertIn("sim_consecutive_timeouts", dims(d))
        # Single-round dimensions (H5), current round = 1 here.
        d = evaluate_stop(state(sim={"by_round": {"1": {"runs": 8}}}))
        self.assertIn("sim_runs_per_round", dims(d))
        d = evaluate_stop(state(sim={"seconds": 1800.0}))
        self.assertIn("sim_seconds_total", dims(d))
        d = evaluate_stop(state(tool_calls={
            "by_round": {"1": {"calls": 64}}}))
        self.assertIn("tool_calls_per_round", dims(d))
        # check_stop scope excludes single-round dims.
        d = evaluate_stop(state(sim={"by_round": {"1": {"runs": 8}}}),
                          include_single_round=False)
        self.assertEqual(d.action, "continue")
        # Disabled enforcement: reasons reported, action continues.
        d = evaluate_stop(state(rounds=rounds20),
                          StopLimits(enabled=False))
        self.assertEqual(d.action, "continue")
        self.assertTrue(d.reasons)
        self.assertTrue(d.to_record()["observe_only"])
        # Done tasks are not stopped.
        d = evaluate_stop(state(status="done", rounds=rounds20))
        self.assertEqual(d.action, "continue")
        # Resume grants raise effective limits (quota only).
        d = evaluate_stop(state(rounds=rounds20, resume_grants=[{
            "count": 1, "by": "alen", "reason": "r",
            "grants": {"rounds": 5}}]))
        self.assertNotIn("rounds", dims(d))
        self.assertEqual(d.limits["rounds"], 25)
        self.assertEqual(d.limits["resume_count"], 1)

    def test_missing_harness_ledger_errors_explicitly(self):
        # M1: rounds exist, harness never wrote its total -> explicit
        # error, never substitute the pack accounting ledger.
        legacy = {"task_id": "old", "tier": "debug", "status": "active",
                  "rounds": [{"result": "fail", "signature": "s",
                              "packed_tokens": 10}]}
        with self.assertRaises(TaskError) as ctx:
            evaluate_stop(legacy)
        self.assertIn("harness total-token ledger missing",
                      str(ctx.exception))
        # Disabled enforcement does not need the ledger.
        d = evaluate_stop(legacy, StopLimits(enabled=False))
        self.assertEqual(d.action, "continue")

    def test_pack_refused_at_round_limit_with_summary(self):
        store = self._store(debug_rounds=2)
        store.create("fix stretch", tier="debug", task_id="t1",
                     next_step="check FSM")
        store.update("t1", rejected={"approach": "disable stretch",
                                     "reason": "spec forbids"})
        acct = Path(self.tmp.name) / "acct.jsonl"
        for expected_round in (1, 2):
            result = pack_context(
                _store_with_chunk(), query="clock stretching",
                tier="debug", task_id="t1", task_store=store,
                accounting_path=acct)
            self.assertEqual(result.task_round, expected_round)
        # The round that reached the limit carries the stop summary.
        self.assertIsNotNone(result.task_stop_summary)
        self.assertTrue(result.task_stop_summary["unresolved"])
        self.assertEqual(result.task_stop_summary["next_step"],
                         "check FSM")
        # Next pack is refused before packing, with reason + summary.
        with self.assertRaises(BudgetExhaustedError) as ctx:
            pack_context(_store_with_chunk(), query="clock stretching",
                         tier="debug", task_id="t1", task_store=store,
                         accounting_path=acct)
        self.assertIn("budget_exhausted", str(ctx.exception))
        self.assertEqual(ctx.exception.info["dimension"], "rounds")
        self.assertTrue(
            ctx.exception.info["stop_summary"]["unresolved"])
        self.assertEqual(store.get("t1")["usage"]["rounds"], 2)
        # check_stop agrees and persists the summary.
        decision = store.check_stop("t1")
        self.assertTrue(decision["stopped"])
        self.assertIn("disable stretch",
                      decision["stop_summary"]["text"])

    def test_disabled_enforcement_is_stage6_observe_only(self):
        store = self._store(enabled=False, debug_rounds=1,
                            total_tokens=10)
        store.create("g", tier="debug", task_id="t1")
        acct = Path(self.tmp.name) / "acct.jsonl"
        for _ in range(3):  # beyond every limit, never refused
            result = pack_context(
                _store_with_chunk(), query="clock stretching",
                tier="debug", task_id="t1", task_store=store,
                accounting_path=acct)
        self.assertEqual(result.task_round, 3)
        self.assertTrue(result.task_usage["observe_only"])
        self.assertTrue(result.task_usage["over_round_budget"])
        self.assertIsNone(result.task_stop_summary)
        self.assertEqual(store.check_stop("t1")["action"], "continue")

    def test_no_progress_stop_and_resume_never_resets_count(self):
        store = self._store()
        store.create("g", tier="debug", task_id="t1")
        sig = failure_signature(tool="vcs", key_error="STRETCH_TIMEOUT")
        for _ in range(3):
            store.record_round("t1", tier="debug", result="fail",
                               signature=sig)
        decision = store.check_stop("t1")
        self.assertTrue(decision["stopped"])
        self.assertEqual(decision["reasons"][0]["dimension"],
                         "no_progress")
        # Resume validation: initiator, reason and quota are required.
        with self.assertRaises(TaskError):
            store.resume("t1", by="", reason="r", grant_rounds=1)
        with self.assertRaises(TaskError):
            store.resume("t1", by="alen", reason="", grant_rounds=1)
        with self.assertRaises(TaskError):
            store.resume("t1", by="alen", reason="r")
        # Granting rounds alone does not clear a no-progress stop:
        # the signature count is not reset (D6), quota must cover it.
        out = store.resume("t1", by="alen", reason="try once more",
                           grant_rounds=5)
        self.assertEqual(out["decision"]["action"], "stop")
        out = store.resume("t1", by="alen", reason="new hypothesis",
                           grant_no_progress_rounds=2)
        self.assertEqual(out["decision"]["action"], "continue")
        state = store.get("t1")
        self.assertEqual(state["usage"]["consecutive_same_signature"], 3)
        self.assertEqual(state["usage"]["resume_count"], 2)
        self.assertFalse(state["usage"]["stopped"])
        # Next identical signature keeps counting from 3, not from 0.
        store.record_round("t1", tier="debug", result="fail",
                           signature=sig)
        self.assertEqual(
            store.get("t1")["usage"]["consecutive_same_signature"], 4)
        # Stop summary records who / how many times / why.
        summary = store.check_stop("t1")
        # 4 < 3+2 granted, still continuing; force the summary shape
        # via a fresh stop after two more identical rounds.
        store.record_round("t1", tier="debug", result="fail",
                           signature=sig)
        decision = store.check_stop("t1")
        self.assertTrue(decision["stopped"])
        text = decision["stop_summary"]["text"]
        self.assertIn("resume #1 by alen: try once more", text)
        self.assertIn("resume #2 by alen: new hypothesis", text)
        self.assertEqual(decision["stop_summary"]["resume_count"], 2)

    def test_sim_reserve_refuses_stopped_and_single_round_caps(self):
        store = self._store(sim_runs_per_round=2,
                            tool_calls_per_round=3)
        store.create("g", tier="debug", task_id="t1")
        store.reserve_sim("t1", reserve_seconds=10)
        store.settle_sim("t1", {"round": 1, "reserved_seconds": 10},
                         duration_s=1.0, status="fail")
        store.reserve_sim("t1", reserve_seconds=10)
        store.settle_sim("t1", {"round": 1, "reserved_seconds": 10},
                         duration_s=1.0, status="timeout")
        # Third sim in the round: single-round cap refuses pre-run.
        with self.assertRaises(BudgetExhaustedError) as ctx:
            store.reserve_sim("t1", reserve_seconds=10)
        self.assertIn("sim_runs_per_round", str(ctx.exception))
        self.assertEqual(store.get("t1")["sim"]["runs"], 2)
        self.assertEqual(
            store.get("t1")["usage"]["consecutive_sim_timeouts"], 1)
        # Stopped task: sim refused with the stop summary attached.
        store2 = TaskStore(Path(self.tmp.name) / "tasks2",
                           stop_limits=StopLimits(
                               sim_consecutive_timeouts=1))
        store2.create("g", tier="debug", task_id="t2")
        store2.reserve_sim("t2", reserve_seconds=10)
        store2.settle_sim("t2", {"round": 1, "reserved_seconds": 10},
                          duration_s=10.0, status="timeout")
        with self.assertRaises(BudgetExhaustedError) as ctx:
            store2.reserve_sim("t2", reserve_seconds=10)
        self.assertEqual(ctx.exception.info["dimension"],
                         "sim_consecutive_timeouts")
        self.assertIn("stop_summary", ctx.exception.info)

    def test_harness_total_ledger_offset_and_floor(self):
        store = self._store(total_tokens=1000)
        store.create("g", tier="debug", task_id="t1")
        store.record_round("t1", tier="debug", packed_tokens=100)
        # Harness total includes model/tool tokens beyond pack rounds.
        store.write_harness_total("t1", 900, by="harness-loop")
        store.record_round("t1", tier="debug", packed_tokens=50)
        usage = store.get("t1")["usage"]
        self.assertEqual(usage["harness_total_tokens"], 950)
        self.assertEqual(store.check_stop("t1")["action"], "continue")
        store.record_round("t1", tier="debug", packed_tokens=50)
        self.assertTrue(store.check_stop("t1")["stopped"])
        # The total cannot be lowered below deterministic accounting.
        with self.assertRaises(TaskError):
            store.write_harness_total("t1", 10)
        # Model-facing update cannot write the ledger or grants.
        with self.assertRaises(TaskError):
            store.update("t1", harness_ledger={"total_tokens": 0})
        with self.assertRaises(TaskError):
            store.update("t1", resume_grants=[])

    def test_parallel_reserve_round_no_double_spend(self):
        import threading
        store = self._store(debug_rounds=1)
        store.create("g", tier="debug", task_id="t1")
        outcomes = []

        def worker():
            try:
                store.reserve_round("t1")
                outcomes.append("ok")
            except BudgetExhaustedError:
                outcomes.append("refused")

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(outcomes),
                         ["ok", "refused", "refused", "refused"])

    def test_parallel_reserve_sim_no_double_spend(self):
        import threading
        store = self._store(sim_runs_per_round=1)
        store.create("g", tier="debug", task_id="t1")
        outcomes = []

        def worker():
            try:
                store.reserve_sim("t1", reserve_seconds=1)
                outcomes.append("ok")
            except BudgetExhaustedError:
                outcomes.append("refused")

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(outcomes),
                         ["ok", "refused", "refused", "refused"])


def _claim_store():
    store = ChunkStore()
    store.add([Chunk(
        chunk_id="c1", source_type="rtl", title="i2c_core intr",
        text=('assign intr_hw_acq_overflow = prim_intr_hw #(.IntrT("Status")) '
              'u_intr_hw_acq_overflow (.clk_i, .rst_ni);'),
        path="rtl/i2c_core.sv", start_line=814, end_line=817, tokens=30)])
    return store


class ClaimCheckTest(unittest.TestCase):
    """Loop-test fix 2: archive claim spot check, markers only."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tasks = TaskStore(Path(self.tmp.name) / "tasks")
        self.tasks.create("fix overflow intr", tier="debug", task_id="t1")
        self.tasks.update("t1", status="done", result="pass")
        self.mem = MemoryStore(Path(self.tmp.name) / "mem.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def test_claim_ok(self):
        out = self.tasks.archive(
            "t1", self.mem, path="rtl/i2c_core.sv", start_line=814,
            end_line=817, chunk_store=_claim_store(),
            conclusion="intr_hw_acq_overflow uses prim_intr_hw IntrT Status")
        check = out["claim_check"]
        self.assertTrue(check["checked"])
        self.assertTrue(check["ok"])
        self.assertFalse(check["claim_unverified"])
        self.assertEqual(out["task"]["claim_check"]["status"], "ok")
        extras = out["memory_item"]["extras"]
        self.assertFalse(extras["claim_unverified"])

    def test_fabricated_absence_claim_warns_not_blocks(self):
        # The loop-test failure: real citation, fabricated claim.
        out = self.tasks.archive(
            "t1", self.mem, path="rtl/i2c_core.sv", start_line=814,
            end_line=817, chunk_store=_claim_store(),
            conclusion="intr_hw_acq_overflow is missing IntrT Status")
        check = out["claim_check"]
        self.assertEqual(check["status"], "warning")
        self.assertTrue(check["claim_unverified"])
        self.assertTrue(any("absence" in w for w in check["warnings"]))
        # Archiving still happened (observe-only).
        self.assertEqual(len(self.mem.items), 1)
        self.assertTrue(out["memory_item"]["extras"]["claim_unverified"])

    def test_bad_citation_and_low_overlap_warn(self):
        check = check_claim("acq_stretch tx_stretch handshake",
                            "rtl/nope.sv", 1, 9, _claim_store())
        self.assertEqual(check["status"], "warning")
        check = check_claim("acq_stretch tx_stretch handshake",
                            "rtl/i2c_core.sv", 814, 817, _claim_store())
        self.assertEqual(check["status"], "warning")
        self.assertLess(check["identifier_overlap"], 0.5)
        check = check_claim("intr_hw_acq_overflow", "rtl/i2c_core.sv",
                            9000, 9010, _claim_store())
        self.assertTrue(any("outside indexed range" in w
                            for w in check["warnings"]))

    def test_literals_and_module_names_not_false_warnings(self):
        # Eval false warnings: 8'hFE-style literals and module names
        # lowered identifier overlap although the claim was true.
        store = ChunkStore()
        store.add([Chunk(
            chunk_id="c2", source_type="rtl", title="fifo",
            text="module sync_fifo; assign full_o = (count_q == DEPTH);",
            path="rtl/sync_fifo.sv", start_line=1, end_line=9, tokens=20)])
        check = check_claim(
            "sync_fifo full_o asserted at 8'hFE count_q DEPTH",
            "rtl/sync_fifo.sv", 1, 9, store)
        self.assertTrue(check["ok"], check["warnings"])
        self.assertNotIn("sync_fifo", check["identifiers_checked"])
        self.assertNotIn("FE", check["identifiers_checked"])

    def test_unchecked_without_index(self):
        out = self.tasks.archive(
            "t1", self.mem, path="rtl/i2c_core.sv", start_line=814,
            end_line=817, conclusion="intr_hw_acq_overflow fixed")
        check = out["claim_check"]
        self.assertFalse(check["checked"])
        self.assertEqual(check["status"], "unchecked")
        self.assertTrue(check["claim_unverified"])
        self.assertEqual(len(self.mem.items), 1)


if __name__ == "__main__":
    unittest.main()
