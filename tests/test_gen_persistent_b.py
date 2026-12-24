"""Persistent-session stage B tests: checkpoint/ledger
projection + anchoring probe (O-4), subagent segmented quota
observe-only (O-5), process metrics completion (O-9).

Zero model cost. Negative coverage is the point: stale/missing
checkpoint must block compaction in enforce, oversize/unknown
checkpoint fields rejected not truncated, injected wrong
hypothesis + same-signature repeat must prompt and record an
inconsistency event, quota observe-only must never block while
simulated false-block impact is reported, and the slope meter
must refuse a conclusion below the minimum sample.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.case_ledger import CaseLedger  # noqa: E402
from gen.persistent_checkpoint import (  # noqa: E402
    AnchorMonitor, CheckpointError, CheckpointStore,
    build_checkpoint, project_context)
from gen.persistent_process_metrics import (  # noqa: E402
    MIN_SLOPE_POINTS, ProcessMeter, ProcessMetricsError)
from gen.persistent_quota import (  # noqa: E402
    QuotaError, QuotaExceeded, QuotaMeter, segment_caps)

AT = "2026-12-24T08:00:00+08:00"


def ledger_with_cases(open_cases=3, resolved=1):
    ledger = CaseLedger()
    for i in range(open_cases):
        ledger.open_case(
            f"case_{i}", "sim:tb_compile",
            signature=f"sigv1:tb_compile:{i}",
            actor_kind="orchestration", actor_id="orch",
            at=AT)
    for i in range(resolved):
        cid = f"done_{i}"
        ledger.open_case(cid, "lint:width",
                         signature=f"sigv1:lint:{i}",
                         actor_kind="orchestration",
                         actor_id="orch", at=AT)
        ledger.resolve_by_gate(
            cid, ["gate:run1"], actor_kind="deterministic_gate",
            actor_id="gate", at=AT)
    return ledger


def checkpoint(round_index=1, ledger=None, **over):
    kw = dict(
        session_id="sess1", task_id="crc_packet_parser_v1",
        round_index=round_index,
        intent="pass gen_gate for crc_packet_parser",
        hypotheses=[{
            "hypothesis_id": "h1",
            "text": "tb_rand bare call missing parentheses",
            "status": "active",
            "evidence_refs": ["evidence/tb_compile.log"],
        }, {
            "hypothesis_id": "h0",
            "text": "declaration order",
            "status": "excluded",
            "evidence_refs": ["evidence/order_probe.log"],
        }],
        next_step="dispatch repairer with tb_compile evidence",
        ledger=ledger or ledger_with_cases(),
        experiment_id="persistent-b-probe")
    kw.update(over)
    return build_checkpoint(**kw)


class CheckpointTest(unittest.TestCase):
    def test_projection_is_bounded_and_sunk_cases_counted(self):
        record = checkpoint(ledger=ledger_with_cases(3, 2))
        proj = project_context(record)
        self.assertEqual(proj["active_count"], 3)
        self.assertEqual(len(proj["open_cases"]), 3)
        self.assertEqual(proj["sunk_count"], 2)
        self.assertGreater(proj["projection_tokens_est"], 0)
        self.assertEqual(proj["token_estimate"], "chars/4")
        self.assertEqual(
            [h["hypothesis_id"] for h in proj["hypotheses"]],
            ["h1", "h0"])

    def test_projection_does_not_grow_with_history(self):
        # Retention: many resolved cases sink; projection carries
        # open summaries + counts only.
        small = project_context(checkpoint(
            ledger=ledger_with_cases(2, 0)))
        big = project_context(checkpoint(
            ledger=ledger_with_cases(2, 40)))
        self.assertEqual(len(big["open_cases"]), 2)
        self.assertEqual(big["sunk_count"], 40)
        self.assertLess(
            big["projection_chars"],
            small["projection_chars"] + 200)

    def test_oversize_and_unknown_rejected_not_truncated(self):
        with self.assertRaises(CheckpointError):
            checkpoint(intent="x" * 501)
        with self.assertRaises(CheckpointError):
            checkpoint(hypotheses=[{
                "hypothesis_id": "h1", "text": "t",
                "evidence_refs": ["/home/user/secret.log"]}])
        record = checkpoint()
        record["verdict"] = "pass"  # checkpoint mints no verdict
        with self.assertRaises(CheckpointError):
            project_context(record)

    def test_compaction_gate_modes(self):
        enforce = CheckpointStore(mode="enforce")
        with self.assertRaises(CheckpointError):
            enforce.request_compaction("sess1", 1)
        enforce.put(checkpoint(round_index=1))
        self.assertTrue(
            enforce.request_compaction("sess1", 1)["allowed"])
        with self.assertRaises(CheckpointError):
            enforce.request_compaction("sess1", 2)  # stale
        observe = CheckpointStore(mode="observe")
        result = observe.request_compaction("sess1", 1)
        self.assertTrue(result["allowed"])
        self.assertTrue(result["would_block"])
        off = CheckpointStore(mode="off")
        self.assertTrue(
            off.request_compaction("sess1", 9)["allowed"])

    def test_store_latest_only_and_round_regression_rejected(self):
        store = CheckpointStore()
        store.put(checkpoint(round_index=1))
        store.put(checkpoint(round_index=2))
        self.assertEqual(store.latest("sess1")["round_index"], 2)
        self.assertEqual(store.metering()["superseded_checkpoints"],
                         1)
        with self.assertRaises(CheckpointError):
            store.put(checkpoint(round_index=1))

    def test_store_save_load_roundtrip(self):
        store = CheckpointStore(mode="enforce")
        store.put(checkpoint(round_index=3))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "ckpt.json")
            store.save(path)
            loaded = CheckpointStore.load(path, mode="enforce")
        self.assertEqual(
            loaded.latest("sess1")["round_index"], 3)
        self.assertTrue(
            loaded.request_compaction("sess1", 3)["allowed"])


class AnchorProbeTest(unittest.TestCase):
    def test_injected_wrong_hypothesis_repeat_prompts(self):
        # Anchoring probe (plan stage B acceptance): inject a
        # wrong hypothesis, repeat the same failure signature,
        # tool must prompt switch + record inconsistency.
        monitor = AnchorMonitor()
        monitor.register({
            "hypothesis_id": "h_wrong",
            "text": "declaration order causes bind failure",
            "evidence_refs": ["evidence/probe.log"]})
        monitor.register({
            "hypothesis_id": "h_dead", "text": "old idea",
            "status": "excluded", "evidence_refs": []})
        first = monitor.observe_failure(
            signature="sigv1:tb_compile:bind",
            hypothesis_id="h_wrong", round_index=1)
        self.assertIsNone(first["prompt"])
        second = monitor.observe_failure(
            signature="sigv1:tb_compile:bind",
            hypothesis_id="h_wrong", round_index=2)
        self.assertIn("Change hypothesis", second["prompt"])
        self.assertEqual(second["inconsistency"]["kind"],
                         "same_signature_repeat")
        self.assertEqual(second["excluded_hypotheses"], ["h_dead"])
        metering = monitor.metering()
        self.assertEqual(metering["prompts_issued"], 1)
        self.assertEqual(metering["inconsistency_events"], 1)

    def test_excluded_hypothesis_reuse_flagged_immediately(self):
        monitor = AnchorMonitor()
        monitor.register({
            "hypothesis_id": "h_dead", "text": "old",
            "status": "excluded", "evidence_refs": []})
        result = monitor.observe_failure(
            signature="sigv1:x", hypothesis_id="h_dead",
            round_index=1)
        self.assertEqual(result["inconsistency"]["kind"],
                         "excluded_hypothesis_reused")

    def test_unregistered_hypothesis_and_off_mode(self):
        monitor = AnchorMonitor()
        with self.assertRaises(CheckpointError):
            monitor.observe_failure(
                signature="sigv1:x", hypothesis_id="ghost",
                round_index=1)
        off = AnchorMonitor(mode="off")
        off.register({"hypothesis_id": "h1", "text": "t",
                      "evidence_refs": []})
        for rnd in (1, 2, 3):
            result = off.observe_failure(
                signature="sigv1:x", hypothesis_id="h1",
                round_index=rnd)
            self.assertIsNone(result["prompt"])
        self.assertEqual(off.metering()["observations"], 0)


class QuotaObserveOnlyTest(unittest.TestCase):
    def test_segment_caps_sum_to_tier(self):
        for tier, total in (("lookup", 32768),
                            ("locate", 65536),
                            ("debug", 131072)):
            self.assertEqual(sum(segment_caps(tier).values()),
                             total)

    def test_observe_only_never_blocks_over_tier(self):
        meter = QuotaMeter()  # observe default
        # Persistent-sample subagent peak 138,918 > debug 128K.
        record = meter.record(
            role="repairer", peak_tokens=138918,
            segment_tokens={"system": 20000, "spec": 30000,
                            "evidence": 60000,
                            "log_bucket": 20000,
                            "output_reserve": 8918},
            outcome="quality_gate_met")
        self.assertTrue(record["over_tier"])
        self.assertTrue(record["would_block"])
        self.assertIn("evidence", record["over_segments"])
        report = meter.report()
        self.assertEqual(report["enforcement"], "observe_only")
        self.assertEqual(report["over_tier_count"], 1)
        # Simulated impact: this success would have been blocked.
        self.assertEqual(
            report["simulated_false_block_count"], 1)
        self.assertGreater(
            report["m4_weight_reconciliation"]
            ["peak_over_estimate_max"], 1.0)

    def test_distribution_and_blocked_recovery(self):
        meter = QuotaMeter()
        for peak, outcome, recovered in (
                (50000, "completed", None),
                (90000, "completed", None),
                (140000, "blocked", True),
                (150000, "blocked", False),
                (60000, "timeout", None)):
            meter.record(
                role="tb_writer", peak_tokens=peak,
                segment_tokens={"evidence": peak // 2},
                outcome=outcome,
                recovered_after_blocked=recovered)
        report = meter.report()
        self.assertEqual(report["dispatches"], 5)
        self.assertEqual(report["over_tier_count"], 2)
        self.assertEqual(report["blocked_recovery_rate"], 0.5)
        self.assertEqual(
            report["by_role"]["tb_writer"]["dispatches"], 5)
        self.assertGreater(report["peak_p95"],
                           report["peak_p50"])

    def test_enforce_is_explicit_opt_in_only(self):
        meter = QuotaMeter(mode="enforce")
        with self.assertRaises(QuotaExceeded):
            meter.record(role="repairer", peak_tokens=200000,
                         segment_tokens={})
        off = QuotaMeter(mode="off")
        off.record(role="repairer", peak_tokens=200000,
                   segment_tokens={})
        self.assertEqual(off.report()["dispatches"], 0)

    def test_invalid_inputs_rejected(self):
        meter = QuotaMeter()
        with self.assertRaises(QuotaError):
            meter.record(role="ghost", peak_tokens=1,
                         segment_tokens={})
        with self.assertRaises(QuotaError):
            meter.record(role="repairer", peak_tokens=1,
                         segment_tokens={"history": 5})
        with self.assertRaises(QuotaError):
            meter.record(role="repairer", peak_tokens=-1,
                         segment_tokens={})


class ProcessMetricsTest(unittest.TestCase):
    def test_full_report_and_completeness(self):
        meter = ProcessMeter(experiment_id="persistent-b")
        meter.record_mcp_opportunity(4)
        for correct in (True, True, True, False):
            meter.record_mcp_call(correct=correct)
        meter.record_next_actions(adopted=True)
        meter.record_next_actions(adopted=False)
        meter.record_wall(coordination_seconds=100,
                          task_wall_seconds=1000)
        for trigger in ("generate", "generate", "repair",
                        "small_task_self"):
            meter.record_dispatch(trigger=trigger)
        meter.record_round_peak(round_index=0, prompt_p95=20000)
        for outcome in ("quality_gate_met", "timeout",
                        "cancelled", "sample_replaced"):
            meter.record_outcome(outcome=outcome)
        report = meter.report()
        self.assertEqual(report["mcp"]["call_rate"], 1.0)
        self.assertEqual(report["mcp"]["correctness_rate"], 0.75)
        self.assertEqual(
            report["next_actions"]["adoption_rate"], 0.5)
        self.assertEqual(
            report["coordination"]["overhead_share"], 0.1)
        self.assertEqual(
            report["dispatch_triggers"]["generate"]["share"],
            0.5)
        # Denominator keeps timeout/cancelled/sample_replaced.
        self.assertEqual(
            report["quality_guardrails"]["denominator"], 4)
        self.assertEqual(
            report["quality_guardrails"]
            ["quality_gate_met_rate"], 0.25)
        self.assertEqual(
            report["metric_completeness"]["completeness_rate"],
            1.0)

    def test_slope_refused_below_minimum_sample(self):
        meter = ProcessMeter(experiment_id="persistent-b")
        for rnd in range(4):  # 4x1 cannot estimate a slope
            meter.record_round_peak(
                round_index=rnd, prompt_p95=20000 + rnd * 5000)
        slope = meter.slope_report()
        self.assertFalse(slope["sufficient"])
        self.assertIsNone(slope["slope_tokens_per_round"])
        self.assertEqual(len(slope["round_points"]), 4)

    def test_slope_reported_with_enough_points(self):
        meter = ProcessMeter(experiment_id="persistent-b")
        for rnd in range(MIN_SLOPE_POINTS):
            meter.record_round_peak(
                round_index=rnd, prompt_p95=20000 + rnd * 1000)
        slope = meter.slope_report()
        self.assertTrue(slope["sufficient"])
        self.assertAlmostEqual(
            slope["slope_tokens_per_round"], 1000.0)

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ProcessMetricsError):
            ProcessMeter(experiment_id="")
        meter = ProcessMeter(experiment_id="x")
        with self.assertRaises(ProcessMetricsError):
            meter.record_dispatch(trigger="poll")
        with self.assertRaises(ProcessMetricsError):
            meter.record_outcome(outcome="vanished")
        with self.assertRaises(ProcessMetricsError):
            meter.record_wall(coordination_seconds=10,
                              task_wall_seconds=5)


if __name__ == "__main__":
    unittest.main()
