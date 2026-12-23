"""M3 debug-agent / TraceWeave evidence-ref tests (design 3/9).

Zero model cost: scripted dispatches/hypotheses only.
Acceptance: excluded hypotheses are carried into the dispatch
and repeats are flagged (not re-explored), TraceWeave evidence
crosses only as evidence_id + bounded summary (raw payloads
rejected), and the claim_check pass rate is measurable
(unchecked claims stay out of the denominator).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.case_ledger import CaseLedger  # noqa: E402
from gen.debug_agent import (  # noqa: E402
    DebugError, debug_dispatch, debug_receipt,
    evidence_ref_errors, hypothesis_errors, is_excluded_repeat,
    normalize_hypothesis, record_debug_outcome, run_claim_checks,
    validate_evidence_refs,
)

EXCLUDED = "reset release races the first transfer"


def ledger_with_case():
    ledger = CaseLedger()
    ledger.open_case("case-1", "sim:behavior",
                     evidence_refs=["ev-log-1"])
    ledger.exclude_hypothesis(
        "case-1", EXCLUDED, actor_kind="subagent",
        actor_id="debug-agent")
    ledger.record_attempt(
        "case-1", "checked reset sequencing in waveform",
        actor_kind="subagent", actor_id="debug-agent")
    return ledger


def ref(**kw):
    base = {"evidence_id": "ev-wave-1",
            "kind": "waveform_window",
            "signal_path": "top.dut.fifo.wr_en",
            "time_window": [1000, 2000],
            "waveform_ref": "run-42",
            "summary": "wr_en stays high while full=1 for 3 cycles"}
    base.update(kw)
    return base


def dispatch(ledger=None, **kw):
    ledger = ledger or ledger_with_case()
    kw.setdefault("task_id", "dbg-1")
    kw.setdefault("case", ledger.get_case("case-1"))
    kw.setdefault("evidence_refs", [ref()])
    return debug_dispatch(**kw)


def hypothesis(**kw):
    base = {"statement": "full flag asserts one cycle late",
            "evidence_ids": ["ev-wave-1"],
            "citation": "rtl/fifo.sv:88-104"}
    base.update(kw)
    return base


def fake_checker(outcomes):
    """check_claim-shaped stub keyed by statement substring."""
    def checker(conclusion, path, start, end, chunk_store=None):
        for needle, outcome in outcomes.items():
            if needle in conclusion:
                return outcome
        return {"checked": True, "ok": True, "status": "ok",
                "claim_unverified": False, "warnings": []}
    return checker


OK = {"checked": True, "ok": True, "status": "ok",
      "claim_unverified": False, "warnings": []}
WARN = {"checked": True, "ok": False, "status": "warning",
        "claim_unverified": True,
        "warnings": ["identifiers missing from cited lines"]}
UNCHECKED = {"checked": False, "ok": None, "status": "unchecked",
             "claim_unverified": True,
             "warnings": ["no chunk index available"]}


class EvidenceRefTest(unittest.TestCase):
    def test_valid_ref_normalizes(self):
        refs = validate_evidence_refs([ref()])
        self.assertEqual(refs[0]["evidence_id"], "ev-wave-1")
        self.assertFalse(refs[0]["truncated"])
        self.assertEqual(refs[0]["time_window"], [1000, 2000])

    def test_raw_payload_rejected_by_name(self):
        errors = evidence_ref_errors([ref(raw_text="x" * 10)])
        codes = {(e["field"], e["code"]) for e in errors}
        self.assertIn(("evidence_refs[0].raw_text",
                       "raw_payload"), codes)

    def test_unknown_field_and_absolute_paths_rejected(self):
        errors = evidence_ref_errors(
            [ref(extra=1, signal_path="/home/x/top.dut")])
        codes = {e["code"] for e in errors}
        self.assertIn("unknown_field", codes)
        self.assertIn("not_relative", codes)
        errors = evidence_ref_errors(
            [ref(kind="signal_driver",
                 source_ref="/abs/rtl/fifo.sv:10")])
        self.assertIn("not_relative",
                      {e["code"] for e in errors})

    def test_kind_specific_anchors_required(self):
        errors = evidence_ref_errors(
            [ref(signal_path=None)])
        self.assertIn("missing", {e["code"] for e in errors})
        errors = evidence_ref_errors(
            [ref(kind="signal_driver")])
        self.assertTrue(any(
            e["field"].endswith("source_ref")
            for e in errors))

    def test_truncated_requires_retained_reference(self):
        errors = evidence_ref_errors(
            [ref(kind="sim_log", signal_path=None,
                 time_window=None, truncated=True)])
        self.assertIn("truncation_unreferenced",
                      {e["code"] for e in errors})
        self.assertEqual(evidence_ref_errors(
            [ref(truncated=True)]), [])

    def test_duplicate_ids_and_pack_budget(self):
        errors = evidence_ref_errors([ref(), ref()])
        self.assertIn("duplicate", {e["code"] for e in errors})
        many = [ref(evidence_id=f"ev-{i}",
                    summary="s" * 1000) for i in range(9)]
        errors = evidence_ref_errors(many)
        self.assertIn("pack_too_large",
                      {e["code"] for e in errors})

    def test_bad_window_rejected(self):
        errors = evidence_ref_errors(
            [ref(time_window=[2000, 1000])])
        self.assertIn("range", {e["code"] for e in errors})


class DispatchTest(unittest.TestCase):
    def test_dispatch_carries_excluded_and_attempted(self):
        bundle = dispatch()
        self.assertEqual(bundle["excluded_hypotheses"],
                         [EXCLUDED])
        self.assertIn(EXCLUDED, bundle["prompt"])
        self.assertIn("do not re-explore", bundle["prompt"])
        self.assertIn("checked reset sequencing",
                      bundle["prompt"])
        envelope = bundle["envelope"]
        self.assertEqual(envelope["role"], "debug")
        self.assertEqual(envelope["budget"]["tier"], "debug")
        self.assertEqual(envelope["write_scope"], [])
        self.assertEqual(envelope["case_id"], "case-1")

    def test_closed_case_not_dispatched(self):
        ledger = ledger_with_case()
        ledger.resolve_by_gate(
            "case-1", ["gate-run-9"],
            actor_kind="deterministic_gate",
            actor_id="gen_gate")
        with self.assertRaises(DebugError):
            dispatch(ledger)

    def test_cloud_dispatch_of_local_only_rejected(self):
        with self.assertRaises(Exception):
            dispatch(executor_class="cloud")


class RepeatTest(unittest.TestCase):
    def test_normalized_repeat_detection(self):
        self.assertTrue(is_excluded_repeat(
            "Reset release races the first transfer!",
            [EXCLUDED]))
        self.assertTrue(is_excluded_repeat(
            "reset release races the first transfer when "
            "backpressure is high", [EXCLUDED]))
        self.assertFalse(is_excluded_repeat(
            "full flag asserts one cycle late", [EXCLUDED]))
        self.assertEqual(
            normalize_hypothesis(" A,  B\tc "), "a b c")


class ReceiptTest(unittest.TestCase):
    def test_receipt_flags_repeat_and_no_verdict(self):
        bundle = dispatch()
        out = debug_receipt(
            bundle,
            hypotheses=[
                hypothesis(),
                hypothesis(statement=EXCLUDED,
                           citation=None)],
            claim_checker=fake_checker({}))
        receipt = out["receipt"]
        self.assertEqual(receipt["verdict_refs"], [])
        self.assertIsNone(receipt["failure_class"])
        self.assertEqual(out["repeat_count"], 1)
        self.assertTrue(
            out["hypotheses"][1]["repeat_of_excluded"])
        self.assertFalse(
            out["hypotheses"][0]["repeat_of_excluded"])

    def test_hypothesis_must_cite_dispatched_evidence(self):
        errors = hypothesis_errors(
            [hypothesis(evidence_ids=["ev-nope"])],
            evidence_ids=["ev-wave-1"])
        self.assertIn("not_dispatched",
                      {e["code"] for e in errors})
        errors = hypothesis_errors(
            [hypothesis(evidence_ids=[])],
            evidence_ids=["ev-wave-1"])
        self.assertIn("missing", {e["code"] for e in errors})

    def test_verdict_vocabulary_rejected(self):
        errors = hypothesis_errors(
            [hypothesis(root_cause="fifo bug")],
            evidence_ids=["ev-wave-1"])
        self.assertIn("verdict_field",
                      {e["code"] for e in errors})


class ClaimCheckRateTest(unittest.TestCase):
    def test_pass_rate_over_checked_only(self):
        hyps = [hypothesis(),
                hypothesis(statement="warn claim here"),
                hypothesis(statement="unchecked claim",
                           citation=None),
                hypothesis(statement="no index claim")]
        out = run_claim_checks(
            hyps, checker=fake_checker(
                {"warn claim": WARN,
                 "no index": UNCHECKED}))
        self.assertEqual(out["checked"], 2)
        self.assertEqual(out["ok"], 1)
        self.assertEqual(out["warning"], 1)
        self.assertEqual(out["unchecked"], 2)
        self.assertEqual(out["pass_rate"], 0.5)

    def test_no_checks_no_invented_rate(self):
        out = run_claim_checks(
            [hypothesis(citation=None)],
            checker=fake_checker({}))
        self.assertIsNone(out["pass_rate"])
        self.assertEqual(out["unchecked"], 1)

    def test_receipt_reports_rate(self):
        out = debug_receipt(
            dispatch(), hypotheses=[hypothesis()],
            claim_checker=fake_checker({}))
        self.assertEqual(out["claim_check"]["pass_rate"], 1.0)
        self.assertIn("pass_rate 1.00",
                      out["receipt"]["conclusion"])


class LedgerWritebackTest(unittest.TestCase):
    def test_outcome_writes_back_and_next_dispatch_carries(self):
        ledger = ledger_with_case()
        bundle = dispatch(ledger)
        out = debug_receipt(
            bundle, hypotheses=[hypothesis()],
            newly_excluded=["clock gating drops the write",
                            EXCLUDED],
            claim_checker=fake_checker({}))
        result = record_debug_outcome(ledger, bundle, out)
        # Already-excluded entry is not duplicated.
        self.assertEqual(result["recorded_excluded"],
                         ["clock gating drops the write"])
        case = result["case"]
        self.assertEqual(case["status"], "open")
        self.assertIn("ev-wave-1", case["evidence_refs"])
        self.assertIn("clock gating drops the write",
                      case["excluded_hypotheses"])
        self.assertTrue(any(
            "debug dispatch dbg-1" in action
            for action in case["attempted_actions"]))
        # Next dispatch carries the enlarged excluded list.
        nxt = dispatch(ledger, task_id="dbg-2")
        self.assertIn("clock gating drops the write",
                      nxt["excluded_hypotheses"])
        self.assertIn("clock gating drops the write",
                      nxt["prompt"])


if __name__ == "__main__":
    unittest.main()
