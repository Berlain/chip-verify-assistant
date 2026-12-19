"""B3b strategy/outer tests (design sections 5, 6.2, 11; M3/M4/M12)."""
import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.loop import (  # noqa: E402
    FAILURE_CLASSES, LoopError, new_gen_state, outer_trigger,
    record_candidate, record_invalid_outer,
)
from gen.strategy import (  # noqa: E402
    SEMANTIC_RISK_FIELDS, detect_oscillation, evaluate_gen_stop,
    no_progress, select_evidence, sketch_diff, validate_b3_start,
    validate_outer_replan, validate_strategy_sketch,
)

CAPS = {"max_steps": 8, "max_output_tokens_per_step": 24000}


def sketch(**over):
    base = {
        "representation": "single always_ff + occupancy counter",
        "semantic_risks": {f: ["none stated"] for f in SEMANTIC_RISK_FIELDS},
        "evidence_plan": ["interface diff first"],
        "repair_targets": ["rtl only for behavior"],
        "requested_budget": {"max_steps": 4,
                             "max_output_tokens_per_step": 24000},
    }
    base.update(over)
    return base


class SketchTest(unittest.TestCase):
    def test_valid_normalizes(self):
        got = validate_strategy_sketch(sketch(), budget_caps=CAPS)
        self.assertEqual(got["requested_budget"]["max_steps"], 4)
        self.assertEqual(set(got["semantic_risks"]),
                         set(SEMANTIC_RISK_FIELDS))

    def test_unknown_and_missing_fields_rejected(self):
        with self.assertRaises(LoopError):
            validate_strategy_sketch(sketch(extra=1), budget_caps=CAPS)
        bad = sketch()
        del bad["evidence_plan"]
        with self.assertRaises(LoopError):
            validate_strategy_sketch(bad, budget_caps=CAPS)
        bad = sketch()
        del bad["semantic_risks"]["reset"]
        with self.assertRaises(LoopError):
            validate_strategy_sketch(bad, budget_caps=CAPS)

    def test_over_cap_rejected_not_clamped(self):
        bad = sketch(requested_budget={
            "max_steps": 4, "max_output_tokens_per_step": 99999})
        with self.assertRaises(LoopError):
            validate_strategy_sketch(bad, budget_caps=CAPS)

    def test_max_steps_below_generation_steps_rejected(self):
        bad = sketch(requested_budget={
            "max_steps": 3, "max_output_tokens_per_step": 1000})
        with self.assertRaises(LoopError):
            validate_strategy_sketch(bad, budget_caps=CAPS)

    def test_leakage_and_overlong_rejected(self):
        with self.assertRaises(LoopError):
            validate_strategy_sketch(
                sketch(representation="match gold_tb checks"),
                budget_caps=CAPS)
        with self.assertRaises(LoopError):
            validate_strategy_sketch(
                sketch(representation="x" * 501), budget_caps=CAPS)


class OuterDiffTest(unittest.TestCase):
    def test_meaningful_diff(self):
        old = validate_strategy_sketch(sketch(), budget_caps=CAPS)
        new = validate_strategy_sketch(
            sketch(representation="pointer difference, no counter"),
            budget_caps=CAPS)
        got = validate_outer_replan(old, new, expected_signature="sig1")
        self.assertTrue(got["representation_changed"])

    def test_wording_and_budget_only_invalid_consumes_chance(self):
        old = validate_strategy_sketch(sketch(), budget_caps=CAPS)
        new = copy.deepcopy(old)
        new["representation"] = "  Single   always_ff + occupancy counter "
        new["requested_budget"] = {"max_steps": 6,
                                   "max_output_tokens_per_step": 12000}
        self.assertFalse(sketch_diff(old, new)["meaningful"])
        with self.assertRaises(LoopError):
            validate_outer_replan(old, new, expected_signature="sig1")
        gen = new_gen_state("sync_fifo_v1")
        record_invalid_outer(gen)
        self.assertEqual(gen["outer_replans_used"], 1)
        self.assertEqual(gen["repair_rounds"], 0)  # F3: no round
        with self.assertRaises(LoopError):  # M12: second impossible
            record_invalid_outer(gen)


class TriggerTableTest(unittest.TestCase):
    BASE = dict(same_signature_count=2, patch_equivalent=True,
                patch_rejected=False, representation_changed=False,
                localized=True, outer_used=False,
                budget_for_one_round=True)

    def test_admitted_classes_trigger(self):
        for cls in ("sim:behavior", "synth:fail", "interface:mismatch",
                    "lint:width", "scan:denied_construct"):
            got = outer_trigger(failure_class=cls, **self.BASE)
            self.assertTrue(got["trigger"], cls)

    def test_rejected_classes_never_trigger(self):
        for cls in FAILURE_CLASSES:
            if cls in ("sim:behavior", "synth:fail", "interface:mismatch",
                       "lint:width", "scan:denied_construct"):
                continue
            got = outer_trigger(failure_class=cls, **self.BASE)
            self.assertFalse(got["trigger"], cls)
            self.assertFalse(got["checks"]["class_admitted"], cls)

    def test_each_condition_row(self):
        rows = [
            ({"same_signature_count": 1}, "second_same_signature"),
            ({"patch_equivalent": False, "representation_changed": True},
             "patch_shape"),
            ({"localized": False}, "localized_evidence"),
            ({"outer_used": True}, "outer_unused"),
            ({"budget_for_one_round": False}, "budget"),
        ]
        for over, check in rows:
            got = outer_trigger(failure_class="sim:behavior",
                                **{**self.BASE, **over})
            self.assertFalse(got["trigger"], check)
            self.assertFalse(got["checks"][check], check)

    def test_no_localization_does_not_consume_chance(self):
        gen = new_gen_state("sync_fifo_v1")
        got = outer_trigger(failure_class="sim:behavior",
                            **{**self.BASE, "localized": False})
        self.assertFalse(got["trigger"])
        self.assertEqual(gen["outer_replans_used"], 0)

    def test_at_most_once_and_no_counter_reset(self):
        gen = new_gen_state("sync_fifo_v1")
        record_candidate(gen, accepted=False)
        record_candidate(gen, accepted=False, outer=True)
        self.assertEqual(gen["outer_replans_used"], 1)
        self.assertEqual(gen["repair_rounds"], 2)  # not reset
        got = outer_trigger(failure_class="sim:behavior",
                            **{**self.BASE, "outer_used": True})
        self.assertFalse(got["trigger"])

    def test_limit_below_three_refuses_start(self):
        with self.assertRaises(LoopError):
            validate_b3_start(same_signature_limit=2)
        with self.assertRaises(LoopError):
            outer_trigger(failure_class="sim:behavior",
                          same_signature_limit=2, **self.BASE)


class EvidenceUtilityTest(unittest.TestCase):
    def ev(self, cls, stage, sig, *, localized=True, cost=100,
           flaky=False):
        return {"evidence_id": f"ev_{sig}", "failure_class": cls,
                "stage": stage, "signature": sig, "summary": "x",
                "localized": localized, "token_cost": cost,
                "flaky": flaky}

    def test_lexicographic_order_and_bound(self):
        items = [
            self.ev("sim:behavior", "sim", "s1"),
            self.ev("lint:width", "lint", "s2"),
            self.ev("scan:denied_construct", "scan", "s3"),
            self.ev("sim:behavior", "sim", "s4", cost=99999),
        ]
        got = select_evidence(items, token_budget=1000)
        self.assertEqual([e["signature"] for e in got["selected"]],
                         ["s3", "s2", "s1"])  # gate order first
        self.assertEqual(got["dropped"][0]["drop_reason"], "token_budget")
        self.assertTrue(got["truncated"])

    def test_never_drop_kept_over_budget_declared(self):
        items = [self.ev("safety:escape", "whitelist", "s9", cost=5000)]
        got = select_evidence(items, token_budget=100)
        self.assertEqual(len(got["selected"]), 1)
        self.assertTrue(got["over_budget"])

    def test_novel_before_repeat_and_request_bound(self):
        items = [self.ev("sim:behavior", "sim", "old"),
                 self.ev("sim:behavior", "sim", "new")]
        got = select_evidence(items, token_budget=100,
                              previous_signatures=["old"])
        self.assertEqual(got["selected"][0]["signature"], "new")
        with self.assertRaises(LoopError):
            select_evidence(items, token_budget=10 ** 9)


class OscillationStopTest(unittest.TestCase):
    def test_oscillation_counts_no_progress(self):
        self.assertTrue(detect_oscillation(["a", "b", "a"])["oscillating"])
        self.assertTrue(
            detect_oscillation(["a", "b", "c", "a"])["oscillating"])
        self.assertFalse(detect_oscillation(["a", "b", "c"])["oscillating"])
        self.assertTrue(no_progress(["a", "b", "a"])["no_progress"])
        self.assertFalse(no_progress(["a", "b"])["no_progress"])

    def test_limit_stop_three_scenarios(self):
        gen = new_gen_state("sync_fifo_v1")
        gen["repair_rounds"] = 5
        got = evaluate_gen_stop(gen, signatures=["a"], tokens_used=0,
                                max_repair_rounds=5, max_tokens=10 ** 6)
        self.assertEqual(got["exhausted_dimension"], "repair_rounds")
        gen["repair_rounds"] = 1
        got = evaluate_gen_stop(gen, signatures=["a", "b", "a"],
                                tokens_used=0, max_repair_rounds=5,
                                max_tokens=10 ** 6)
        self.assertEqual(got["exhausted_dimension"], "no_progress")
        got = evaluate_gen_stop(gen, signatures=["a"],
                                tokens_used=10 ** 6, max_repair_rounds=5,
                                max_tokens=10 ** 6)
        self.assertEqual(got["exhausted_dimension"], "total_tokens")
        got = evaluate_gen_stop(gen, signatures=["a"], tokens_used=0,
                                max_repair_rounds=5, max_tokens=10 ** 6)
        self.assertFalse(got["stop"])
        self.assertFalse(got["counters_reset"])


if __name__ == "__main__":
    unittest.main()
