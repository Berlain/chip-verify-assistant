"""Stage C2: paired form-comparison analysis discipline."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gen.persistent_form_compare import (FormCompareError,
                                         compare_forms)


def rec(qid, form, outcome="quality_gate_met", wall=1000,
        peak=50000, config="cfg-a1a2b"):
    return {"question_id": qid, "form": form, "outcome": outcome,
            "wall_clock_s": wall, "main_peak_context": peak,
            "subagent_peak_context": 60000, "repair_rounds": 2,
            "followup_rounds": 1 if form == "persistent" else 0,
            "compactions": 0, "config_id": config,
            "experiment_id": "persistent-c2"}


def pairs(n, **kw):
    out = []
    for i in range(n):
        out.append(rec(f"q{i}", "persistent", **kw))
        out.append(rec(f"q{i}", "per_step", **kw))
    return out


class C2CompareTest(unittest.TestCase):
    def test_single_pair_descriptive_only_no_conclusion(self):
        result = compare_forms(pairs(1))
        self.assertIsNone(result["conclusion"])
        self.assertEqual(result["pairs"], 1)
        self.assertIn("descriptive only",
                      result["conclusion_reason"])

    def test_unpaired_and_duplicate_rejected(self):
        with self.assertRaises(FormCompareError):
            compare_forms([rec("q0", "persistent")])
        with self.assertRaises(FormCompareError):
            compare_forms([rec("q0", "persistent"),
                           rec("q0", "persistent"),
                           rec("q0", "per_step")])

    def test_config_mismatch_within_pair_rejected(self):
        with self.assertRaises(FormCompareError):
            compare_forms([
                rec("q0", "persistent", config="cfg-a"),
                rec("q0", "per_step", config="cfg-b")])

    def test_denominator_keeps_timeout_and_replaced(self):
        records = pairs(8)
        records[0]["outcome"] = "timeout"
        records[3]["outcome"] = "sample_replaced"
        result = compare_forms(records)
        self.assertEqual(result["denominator"], 8)
        self.assertEqual(
            result["per_form"]["persistent"]["outcomes"]
            ["timeout"], 1)
        self.assertEqual(
            result["per_form"]["per_step"]["outcomes"]
            ["sample_replaced"], 1)
        # quality delta -0? persistent 7 met, per_step 7 met
        self.assertEqual(
            result["paired"]["quality_delta_met_count"], 0)

    def test_conclusion_at_min_pairs_noninferior(self):
        result = compare_forms(pairs(8))
        self.assertTrue(
            result["conclusion"]["persistent_noninferior"])

    def test_conclusion_wall_ratio_breach(self):
        records = []
        for i in range(8):
            records.append(rec(f"q{i}", "persistent", wall=2000))
            records.append(rec(f"q{i}", "per_step", wall=1000))
        result = compare_forms(records)
        self.assertFalse(result["conclusion"]["wall_ok"])
        self.assertFalse(
            result["conclusion"]["persistent_noninferior"])

    def test_conclusion_quality_regression(self):
        records = pairs(8)
        records[0]["outcome"] = "failed"
        result = compare_forms(records)
        self.assertFalse(result["conclusion"]["quality_ok"])

    def test_unknown_field_and_outcome_rejected(self):
        bad = rec("q0", "persistent")
        bad["score"] = 1
        with self.assertRaises(FormCompareError):
            compare_forms([bad, rec("q0", "per_step")])
        bad2 = rec("q0", "persistent", outcome="passed")
        with self.assertRaises(FormCompareError):
            compare_forms([bad2, rec("q0", "per_step")])


if __name__ == "__main__":
    unittest.main()
