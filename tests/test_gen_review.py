"""M2 review-agent advisory tests (design sections 3/9).

Zero model cost: scripted dispatches/findings only. Acceptance:
findings carry file/line evidence inside the dispatched scope,
review never participates in the success verdict (no score /
PASS-FAIL / verdict_refs / failure_class by construction), and
the wall-clock increment is measurable against a declared
baseline.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.case_ledger import CaseLedger  # noqa: E402
from gen.envelope import EnvelopeError, receipt_summary  # noqa: E402
from gen.review import (  # noqa: E402
    CHECKLISTS, MAX_FINDINGS, MAX_REVIEW_SCOPE_FILES, ReviewError,
    checklist_for, file_review_disagreements, finding_errors,
    review_dispatch, review_receipt, validate_findings,
    wall_clock_increment,
)

SCOPE = ["gen/spi/rtl/spi_master.sv", "gen/spi/tb/spi_master_tb.sv"]


def dispatch(**kw):
    kw.setdefault("task_id", "rev-1")
    kw.setdefault("trigger", "gate_passed")
    kw.setdefault("scope", SCOPE)
    return review_dispatch(**kw)


def finding(**kw):
    base = {"checklist_id": "gen-magic-number", "severity": "minor",
            "file": SCOPE[0], "line": 42,
            "evidence": "parameter-less literal 8'hA5 in FSM"}
    base.update(kw)
    return base


class ChecklistTest(unittest.TestCase):
    def test_gate_passed_general_subset(self):
        items = checklist_for("gate_passed")
        self.assertEqual([i["id"] for i in items],
                         [i for i, _ in CHECKLISTS["general"]])

    def test_gate_passed_rejects_failure_class(self):
        with self.assertRaises(ReviewError):
            checklist_for("gate_passed", "sim:behavior")

    def test_ambiguous_subset_by_parent(self):
        items = checklist_for("ambiguous_diagnosis",
                              "tb_quality:gold_false_positive")
        self.assertIn("tb-hand-computed-expectation",
                      [i["id"] for i in items])
        items = checklist_for("ambiguous_diagnosis", "lint:width")
        self.assertIn("lint-width-truncation",
                      [i["id"] for i in items])

    def test_terminal_and_tool_classes_not_reviewable(self):
        for cls in ("safety:forged_verdict", "spec:defect",
                    "tool:crash", "runtime:step_timeout"):
            with self.assertRaises(ReviewError, msg=cls):
                checklist_for("ambiguous_diagnosis", cls)

    def test_unknown_trigger_and_class_rejected(self):
        with self.assertRaises(ReviewError):
            checklist_for("always")
        with self.assertRaises(ReviewError):
            checklist_for("ambiguous_diagnosis", "nope:nope")
        with self.assertRaises(ReviewError):
            checklist_for("ambiguous_diagnosis", None)


class DispatchTest(unittest.TestCase):
    def test_envelope_read_only_locate_tier(self):
        d = dispatch()
        env = d["envelope"]
        self.assertEqual(env["role"], "review")
        self.assertEqual(env["write_scope"], [])
        self.assertEqual(env["budget"]["tier"], "locate")
        self.assertEqual(env["budget"]["max_rounds"], 1)
        self.assertEqual(
            [r["path"] for r in env["inputs"]["artifact_refs"]],
            SCOPE)

    def test_prompt_forbids_verdict_and_bounds_scope(self):
        prompt = dispatch()["prompt"]
        self.assertIn("do not output a score, PASS, or FAIL",
                      prompt)
        self.assertIn("do not edit files", prompt)
        for path in SCOPE:
            self.assertIn(path, prompt)
        self.assertIn("[gen-magic-number]", prompt)

    def test_scope_required_bounded_relative_unique(self):
        with self.assertRaises(ReviewError):
            dispatch(scope=[])
        with self.assertRaises(ReviewError):
            dispatch(scope=[f"gen/x/rtl/m{i}.sv" for i in
                            range(MAX_REVIEW_SCOPE_FILES + 1)])
        with self.assertRaises(ReviewError):
            dispatch(scope=["/home/user/rtl/top.sv"])
        with self.assertRaises(ReviewError):
            dispatch(scope=[SCOPE[0], SCOPE[0]])

    def test_data_class_cloud_guard_applies(self):
        with self.assertRaises(EnvelopeError):
            dispatch(executor_class="cloud")
        d = dispatch(executor_class="cloud",
                     data_class="public_corpus")
        self.assertEqual(d["envelope"]["data_class"],
                         "public_corpus")


class FindingsTest(unittest.TestCase):
    def setUp(self):
        self.d = dispatch()
        self.ids = [i["id"] for i in self.d["checklist"]]

    def errors(self, findings):
        return finding_errors(findings, scope=SCOPE,
                              checklist_ids=self.ids)

    def test_valid_finding_and_empty_list(self):
        self.assertEqual(self.errors([finding()]), [])
        self.assertEqual(self.errors([]), [])
        out = validate_findings([finding(suggestion="name it")],
                                scope=SCOPE, checklist_ids=self.ids)
        self.assertEqual(out[0]["line"], 42)
        self.assertEqual(out[0]["suggestion"], "name it")

    def test_file_line_evidence_mandatory(self):
        for bad in (finding(line=0), finding(line=None),
                    finding(line="42"), finding(evidence=""),
                    finding(file=None)):
            self.assertTrue(self.errors([bad]), msg=str(bad))

    def test_out_of_scope_and_undispatched_checklist(self):
        self.assertTrue(self.errors(
            [finding(file="gen/other/rtl/other.sv")]))
        self.assertTrue(self.errors(
            [finding(checklist_id="lint-width-truncation")]))

    def test_verdict_fields_rejected_by_name(self):
        for key in ("verdict", "score", "pass_fail", "passed"):
            errs = self.errors([finding(**{key: "PASS"})])
            self.assertTrue(
                any(e["code"] == "verdict_field" for e in errs),
                msg=key)

    def test_severity_enum_and_caps(self):
        self.assertTrue(self.errors([finding(severity="blocker")]))
        self.assertTrue(self.errors(
            [finding() for _ in range(MAX_FINDINGS + 1)]))
        self.assertTrue(self.errors(
            [finding(evidence="x" * 501)]))


class ReceiptTest(unittest.TestCase):
    def test_receipt_carries_no_verdict(self):
        d = dispatch()
        out = review_receipt(
            d, findings=[finding(severity="major"), finding()],
            metering={"wall_clock_s": 95.0, "queue_wait_s": 5.0,
                      "peak_context": 40000})
        receipt = out["receipt"]
        self.assertTrue(out["advisory"])
        self.assertEqual(receipt["verdict_refs"], [])
        self.assertIsNone(receipt["failure_class"])
        self.assertEqual(receipt["artifacts"], [])
        self.assertEqual(out["finding_counts"],
                         {"info": 0, "minor": 1, "major": 1})
        self.assertEqual(receipt["open_items"],
                         [f"{SCOPE[0]}:42 [gen-magic-number]"])
        # Main-session summary stays bounded and verdict-free.
        summary = receipt_summary(receipt)
        self.assertEqual(summary["verdict_count"], 0)
        self.assertIsNone(summary["failure_class"])

    def test_empty_findings_valid(self):
        out = review_receipt(dispatch(), findings=[])
        self.assertEqual(out["finding_counts"]["major"], 0)
        self.assertIn("0 finding(s)", out["receipt"]["conclusion"])

    def test_invalid_findings_rejected_before_receipt(self):
        with self.assertRaises(ReviewError):
            review_receipt(dispatch(),
                           findings=[finding(score=9)])

    def test_wall_clock_increment_measurable(self):
        metering = {"wall_clock_s": 120.0, "queue_wait_s": 30.0}
        inc = wall_clock_increment(metering,
                                   baseline_wall_s=2400.0)
        self.assertEqual(inc["increment_s"], 120.0)
        self.assertAlmostEqual(inc["increment_ratio"], 0.05)
        no_base = wall_clock_increment(metering)
        self.assertIsNone(no_base["increment_ratio"])
        with self.assertRaises(ReviewError):
            wall_clock_increment(metering, baseline_wall_s=0)
        with self.assertRaises(ReviewError):
            wall_clock_increment({"wall_clock_s": -1})


class TriageTieInTest(unittest.TestCase):
    def test_major_findings_enter_triage_verdict_stands(self):
        ledger = CaseLedger()
        ledger.open_case("case-1", "sim:behavior",
                         actor_kind="orchestration",
                         actor_id="harness")
        d = dispatch(trigger="ambiguous_diagnosis",
                     failure_class="sim:behavior", case_id="case-1")
        out = review_receipt(d, findings=[
            {"checklist_id": "beh-off-by-one", "severity": "major",
             "file": SCOPE[0], "line": 77,
             "evidence": "count == DEPTH-1 wraps one early"},
            {"checklist_id": "beh-spec-corner",
             "severity": "minor", "file": SCOPE[0], "line": 90,
             "evidence": "reset corner unhandled"}])
        entries = file_review_disagreements(
            ledger, "case-1", out["findings"],
            verdict_ref="gate-run-7")
        self.assertEqual(len(entries), 1)   # major only
        self.assertEqual(entries[0]["status"], "pending")
        self.assertIn("spi_master.sv:77", entries[0]["advisory"])
        # Case stays open; review closed nothing.
        self.assertEqual(ledger.get_case("case-1")["status"],
                         "open")


if __name__ == "__main__":
    unittest.main()
