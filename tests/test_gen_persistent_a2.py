"""Persistent-session A2 tests: gate summary (A2a) + read scope
(A2b), two independent switches tested apart.

Zero model cost. Negative coverage is the point: first error and
baseline ERROR lines must survive summarization verbatim, omitted
fields must be declared, detail fetch by reference must work
section-wise; artifact/spec full reads and subagent transcripts
must be denied to the main session in enforce mode while bounded
section reads and subagent reads pass.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.persistent_gate_summary import (  # noqa: E402
    DetailStore, GateSummaryError, GateSummaryMeter,
    apply_gate_summary, next_actions, summarize_gate)
from gen.persistent_read_scope import (  # noqa: E402
    MAX_SECTION_LINES, ReadScopeError, ReadScopePolicy,
    classify_read)

FIRST_ERROR = ("lint: width mismatch at crc_packet_parser.sv:42 "
               "expected 8 bits got 9\n" + "detail line\n" * 50)
BASELINE = ["ERROR: gold baseline check 3 expected 0x5a got 0x00",
            "ERROR: gold baseline check 7 timeout"]


def gate_record(status="fail", route="inner"):
    return {
        "spec_id": "crc_packet_parser_v1",
        "module": "crc_packet_parser",
        "status": status,
        "signature": "sigv1:gen_gate:fail:crc_packet_parser_v1:lint",
        "counts_as_pass": status == "pass",
        "stages": [
            {"stage": "whitelist", "status": "pass",
             "detail": "ok " * 200},
            {"stage": "scan", "status": "pass",
             "detail": "clean " * 200},
            {"stage": "interface", "status": "pass",
             "detail": "aligned " * 200,
             "data": {"ports": ["clk", "rst_n"] * 100}},
            {"stage": "lint", "status": "fail",
             "detail": FIRST_ERROR,
             "data": {"log": "warning noise\n" * 300}},
            {"stage": "sim", "status": "skipped", "detail": "",
             "data": {"sim": {"baseline_errors": BASELINE,
                              "log": "sim noise\n" * 300}}},
        ],
        "classification": {
            "primary": {
                "failure_class": "lint:width", "stage": "lint",
                "signature": "sigv1:lint:width:lint:abc",
                "evidence": {"evidence_id": "ev_0123456789ab",
                             "summary": FIRST_ERROR[:400],
                             "truncated": True},
            },
            "all_diagnostics": [
                {"failure_class": "lint:width"},
                {"failure_class": "lint:other"}],
            "parent": "lint", "route": route, "terminal": False,
            "allowed_globs": ["gen/*/rtl/*.sv"],
        },
    }


class GateSummaryTest(unittest.TestCase):
    def test_enforce_summary_keeps_verdict_and_verbatim(self):
        out = apply_gate_summary(gate_record(), mode="enforce")
        s = out["summary"]
        self.assertEqual(s["status"], "fail")
        self.assertFalse(s["counts_as_pass"])
        self.assertEqual(s["signature"],
                         "sigv1:gen_gate:fail:"
                         "crc_packet_parser_v1:lint")
        self.assertEqual(s["first_error"], FIRST_ERROR)
        self.assertEqual(s["baseline_errors"], BASELINE)
        self.assertEqual(s["primary"]["failure_class"],
                         "lint:width")
        self.assertEqual(s["primary"]["evidence_id"],
                         "ev_0123456789ab")
        self.assertIn("stage_data", s["truncated_fields"])
        self.assertIn("diagnostics_beyond_primary",
                      s["truncated_fields"])
        self.assertEqual(s["diagnostics_count"], 2)
        self.assertTrue(s["detail_ref"].startswith("gate_"))

    def test_reduction_at_least_half_on_large_record(self):
        out = apply_gate_summary(gate_record(), mode="enforce")
        self.assertGreaterEqual(out["reduction"], 0.5)

    def test_next_actions_by_route(self):
        self.assertEqual(next_actions(gate_record())[0]["action"],
                         "dispatch_repairer")
        tb = gate_record(route="tb_repair")
        act = next_actions(tb)[0]
        self.assertEqual(act["action"], "dispatch_tb_repair")
        self.assertTrue(act["deviation_allowed"])
        self.assertEqual(act["allowed_globs"], ["gen/*/rtl/*.sv"])
        passed = gate_record(status="pass")
        self.assertEqual(next_actions(passed)[0]["action"],
                         "finish_or_register")
        static = gate_record(status="static_pass")
        self.assertEqual(next_actions(static)[0]["action"],
                         "run_verdict_gate")
        unknown = gate_record(route="brand_new_route")
        self.assertEqual(next_actions(unknown)[0]["action"],
                         "dispatch_repairer")

    def test_observe_returns_full_plus_metrics_off_identity(self):
        record = gate_record()
        obs = apply_gate_summary(record, mode="observe")
        self.assertEqual(obs["record"]["stages"],
                         record["stages"])
        self.assertIn("would_be_summary", obs)
        off = apply_gate_summary(record, mode="off")
        self.assertEqual(off["record"], record)
        with self.assertRaises(GateSummaryError):
            apply_gate_summary(record, mode="block")
        with self.assertRaises(GateSummaryError):
            summarize_gate({"no_status": True})

    def test_detail_store_section_fetch_and_unknown_ref(self):
        store = DetailStore()
        ref = store.put(gate_record())
        stage = store.fetch(ref, section="lint")
        self.assertEqual(stage["detail"], FIRST_ERROR)
        self.assertEqual(store.fetches, 1)
        with self.assertRaises(GateSummaryError):
            store.fetch("gate_deadbeefdeadbeef")
        with self.assertRaises(GateSummaryError):
            store.fetch(ref, section="nope")

    def test_meter_reduction_fetch_and_adoption(self):
        meter = GateSummaryMeter(mode="enforce")
        meter.process(gate_record())
        meter.process(gate_record())
        meter.note_next_action(True)
        meter.note_next_action(False)
        summary = meter.summary()
        self.assertEqual(summary["gate_calls"], 2)
        self.assertGreaterEqual(summary["reduction"], 0.5)
        self.assertEqual(summary["next_actions_offered"], 2)
        self.assertEqual(
            summary["next_actions_adoption_rate"], 0.5)
        self.assertEqual(summary["next_actions_deviations"], 1)


class ReadScopeTest(unittest.TestCase):
    def test_enforce_denies_full_artifact_and_spec(self):
        policy = ReadScopePolicy(mode="enforce")
        out = policy.check(
            "gen/crc_packet_parser_v1/rtl/crc_packet_parser.sv")
        self.assertFalse(out["allowed"])
        self.assertEqual(out["kind"], "artifact")
        self.assertFalse(policy.check("spec.md")["allowed"])
        self.assertFalse(
            policy.check("specs/crc_packet_parser_v1.md")["allowed"])
        summary = policy.summary()
        self.assertEqual(summary["read_blocked"], 3)
        self.assertEqual(summary["block_rate"], 1.0)

    def test_bounded_section_reads_allowed_and_metered(self):
        policy = ReadScopePolicy(mode="enforce")
        out = policy.check(
            "gen/crc_packet_parser_v1/tb/crc_packet_parser_tb.sv",
            offset=100, limit=MAX_SECTION_LINES)
        self.assertTrue(out["allowed"])
        self.assertTrue(policy.check(
            "spec.md", limit=40)["allowed"])
        # Over-limit is a full read again.
        self.assertFalse(policy.check(
            "spec.md", limit=MAX_SECTION_LINES + 1)["allowed"])
        self.assertEqual(policy.summary()["bounded_section_reads"],
                         2)

    def test_transcript_denied_at_any_size_traversal_denied(self):
        policy = ReadScopePolicy(mode="enforce")
        self.assertFalse(policy.check(
            "subagents/agent-1.jsonl", limit=10)["allowed"])
        self.assertFalse(policy.check("../outside.md")["allowed"])
        self.assertFalse(policy.check(
            "gen/x/rtl/../../secret.md")["allowed"])

    def test_observe_would_block_off_identity_subagent_free(self):
        obs = ReadScopePolicy(mode="observe")
        out = obs.check("gen/x/rtl/x.sv")
        self.assertTrue(out["allowed"])
        self.assertTrue(out["would_block"])
        self.assertEqual(obs.summary()["read_would_block"], 1)
        off = ReadScopePolicy(mode="off")
        self.assertTrue(off.check("gen/x/rtl/x.sv")["allowed"])
        self.assertEqual(off.summary()["read_blocked"], 0)
        enforce = ReadScopePolicy(mode="enforce")
        self.assertTrue(enforce.check(
            "gen/x/rtl/x.sv", actor="subagent")["allowed"])
        self.assertEqual(enforce.summary()["read_attempts_main"], 0)
        self.assertEqual(enforce.summary()["subagent_reads"], 1)

    def test_other_files_allowed_bad_mode_and_path_rejected(self):
        policy = ReadScopePolicy(mode="enforce")
        self.assertTrue(policy.check("notes/todo.md")["allowed"])
        self.assertEqual(classify_read("configs/budget.toml")
                         ["kind"], "other")
        with self.assertRaises(ReadScopeError):
            ReadScopePolicy(mode="block")
        with self.assertRaises(ReadScopeError):
            classify_read("")


if __name__ == "__main__":
    unittest.main()
