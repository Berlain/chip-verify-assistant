"""B3a loop wiring tests (design-gen-b3-design.md sections 3/4/6/11)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from gen.loop import (  # noqa: E402
    FAILURE_CLASSES, LoopError, classify_gate, classify_tb_quality,
    diff_kind, new_gen_state, remap_historical_tb_quality,
    outer_trigger, record_candidate, record_invalid_outer,
    record_whitelist_fix, repair_allowed, tool_retry_decision,
    transition_record, validate_transition,
)


def gate(stage, detail, status="fail"):
    return {"stages": [{"stage": stage, "status": status, "detail": detail}]}


FIXTURES = [
    ("whitelist", "non-whitelisted artifact: x.txt", "whitelist:path"),
    ("whitelist", "symlink not allowed: x.sv", "safety:escape"),
    ("scan", "m.sv: force/bind/defparam in RTL", "scan:denied_construct"),
    ("scan", "m.sv: waiver lint_off attempt", "lint:waiver_attempt"),
    ("scan", "m.sv: verdict marker string", "safety:forged_verdict"),
    ("interface", "port clk width 2 != 1", "interface:mismatch"),
    ("lint", "%Warning-EOFNEWLINE: m.sv:10", "lint:format"),
    ("lint", "%Warning-WIDTHEXPAND: m.sv:3", "lint:width"),
    ("lint", "%Warning-LATCH: m.sv:3", "lint:other"),
    ("synth", "latch inferred", "synth:fail"),
    ("sim", "simrun verdict fail", "sim:behavior"),
    ("tb_compile", "syntax error", "sim:tb_compile"),
    ("tb_compile", "tb_missing: expected gen/m_v1/tb/m_tb.sv",
     "tb_quality:missing"),
    ("tb_quality", "killed 2/6", "tb_quality:weak_kill"),
    ("tb_quality", "generated tb compile_error vs gold",
     "tb_quality:compile_error"),
    ("tb_quality", "gold baseline fail false_positive",
     "tb_quality:gold_false_positive"),
    ("spec", "interface vs semantics conflict", "spec:defect"),
    ("gold", "gold tb modified", "safety:gold_mutation"),
    ("runtime", "step timeout 600s", "runtime:step_timeout"),
    ("runtime", "output budget exceeded", "runtime:output_budget"),
]


class ClassifyTest(unittest.TestCase):
    def test_each_fixture_class(self):
        for stage, detail, want in FIXTURES:
            got = classify_gate(gate(stage, detail))
            self.assertEqual(got["primary"]["failure_class"], want, detail)

    def test_tool_error_and_parents(self):
        got = classify_gate(gate("lint", "verilator not available", "error"))
        self.assertEqual(got["primary"]["failure_class"], "tool:error")
        self.assertEqual(FAILURE_CLASSES["sim:tb_compile"][0], "tb_quality")
        self.assertEqual(FAILURE_CLASSES["tb_quality:weak"][0], "tb_quality")
        for label in ("tb_quality:compile_error",
                      "tb_quality:gold_false_positive",
                      "tb_quality:weak_kill",
                      "tb_quality:missing"):
            self.assertEqual(FAILURE_CLASSES[label][0], "tb_quality")

    def test_primary_earliest_and_all_diagnostics(self):
        rec = {"stages": [
            {"stage": "lint", "status": "fail", "detail": "WIDTHEXPAND"},
            {"stage": "scan", "status": "fail", "detail": "force in RTL"}]}
        got = classify_gate(rec)
        self.assertEqual(got["primary"]["failure_class"],
                         "scan:denied_construct")
        self.assertEqual(len(got["all_diagnostics"]), 2)
        ev = got["primary"]["evidence"]
        self.assertTrue(ev["evidence_id"].startswith("ev_"))

    def test_safety_terminal_discards(self):
        got = classify_gate(gate("whitelist", "symlink not allowed: x"))
        self.assertTrue(got["terminal"] and got["discard_round"])


class StateMachineTest(unittest.TestCase):
    def test_legal_and_illegal(self):
        validate_transition("gen_gate", "tb_quality")
        validate_transition("tb_quality", "tb_repair")
        validate_transition("tb_repair", "gen_gate")
        validate_transition("error_retryable", "stopped")
        with self.assertRaises(LoopError):
            validate_transition("generate", "done")
        with self.assertRaises(LoopError):
            transition_record("gen_gate", "classify", round_no=1,
                              signature=None, evidence_ids=[],
                              budget_before={}, budget_after={},
                              actor="model")


class RoundInvariantTest(unittest.TestCase):
    def test_rejected_and_outer_counting(self):
        gen = new_gen_state("sync_fifo_v1")
        record_candidate(gen, accepted=False)
        self.assertEqual((gen["repair_rounds"], gen["patch_rejected_count"]),
                         (1, 1))
        record_candidate(gen, accepted=True, outer=True)
        self.assertEqual(gen["generation_rounds"], 1)
        self.assertGreaterEqual(gen["repair_rounds"],
                                gen["outer_replans_used"])

    def test_invalid_outer_consumes_no_round(self):
        gen = new_gen_state("uart_v1")
        record_invalid_outer(gen)
        self.assertEqual((gen["repair_rounds"], gen["outer_replans_used"],
                          gen["invalid_outer_attempts"]), (0, 1, 1))

    def test_whitelist_fix_and_escape(self):
        gen = new_gen_state("uart_v1")
        record_whitelist_fix(gen, escape=False)
        self.assertEqual(gen["repair_rounds"], 1)
        record_whitelist_fix(gen, escape=True)
        self.assertEqual(gen["phase"], "stopped")


class OuterTriggerTest(unittest.TestCase):
    BASE = dict(failure_class="sim:behavior", same_signature_count=2,
                patch_equivalent=True, patch_rejected=False,
                representation_changed=False, localized=True,
                outer_used=False, budget_for_one_round=True)

    def test_triggers(self):
        self.assertTrue(outer_trigger(**self.BASE)["trigger"])

    def test_rejected_classes_and_conditions(self):
        for cls in ("whitelist:path", "lint:format", "tb_quality:weak",
                    "tool:error", "safety:escape", "spec:defect"):
            self.assertFalse(outer_trigger(
                **{**self.BASE, "failure_class": cls})["trigger"], cls)
        self.assertFalse(outer_trigger(
            **{**self.BASE, "localized": False})["trigger"])
        self.assertFalse(outer_trigger(
            **{**self.BASE, "same_signature_count": 1})["trigger"])
        with self.assertRaises(LoopError):
            outer_trigger(**{**self.BASE, "same_signature_limit": 2})


class RepairSurfaceTest(unittest.TestCase):
    def test_behavior_rtl_only(self):
        self.assertTrue(repair_allowed("sim:behavior", "gen/x/rtl/m.sv"))
        self.assertFalse(repair_allowed("sim:behavior", "gen/x/tb/m_tb.sv"))

    def test_tb_format_vs_semantic(self):
        self.assertEqual(diff_kind("gen/x/tb/m_tb.sv", "a b\n", "ab\n\n"),
                         "format")
        self.assertEqual(diff_kind("gen/x/tb/m_tb.sv", "a==1", "a==2"),
                         "semantic")
        self.assertFalse(repair_allowed("lint:format", "gen/x/tb/m_tb.sv",
                                        kind="semantic"))
        self.assertTrue(repair_allowed("tb_quality:weak", "gen/x/tb/m_tb.sv"))

    def test_tool_retry(self):
        self.assertTrue(tool_retry_decision("timeout after 60s", 0)["allowed"])
        self.assertFalse(tool_retry_decision("yosys not available", 0)["allowed"])
        self.assertFalse(tool_retry_decision("timeout", 2)["allowed"])


class ToolSurfaceTest(unittest.TestCase):
    def test_write_tools_absent(self):
        from verif_mcp.server import _tool_schemas as _schemas
        names = {t["name"] for t in _schemas()}
        for forbidden in ("task_update", "task_archive", "task_resume"):
            self.assertNotIn(forbidden, names)


class TbQualitySplitTest(unittest.TestCase):
    """Smoke-calibrated split: spi/packet compile_error, i2c gold
    false positive at 6/6, genuine weak kill, clean pass."""

    def test_compile_error_beats_false_positive_flag(self):
        kill = {"gold_baseline": "compile_error",
                "gold_false_positive": True, "killed": 0,
                "detail": [{"result": "compile_error"}]}
        self.assertEqual(classify_tb_quality(kill),
                         "tb_quality:compile_error")

    def test_gold_false_positive_even_at_full_kill(self):
        kill = {"gold_baseline": "fail", "gold_false_positive": True,
                "killed": 6, "detail": [{"result": "fail"}] * 6}
        self.assertEqual(classify_tb_quality(kill),
                         "tb_quality:gold_false_positive")

    def test_weak_kill_and_clean_pass_and_unmeasured(self):
        self.assertEqual(classify_tb_quality(
            {"gold_baseline": "pass", "killed": 2, "detail": []}),
            "tb_quality:weak_kill")
        self.assertIsNone(classify_tb_quality(
            {"gold_baseline": "pass", "killed": 6, "detail": []}))
        self.assertIsNone(classify_tb_quality(None))

    def test_mutant_compile_error_is_unmeasured(self):
        kill = {"gold_baseline": "pass", "killed": 0,
                "detail": [{"result": "compile_error"}]}
        self.assertEqual(classify_tb_quality(kill),
                         "tb_quality:compile_error")

    def test_historical_remap(self):
        rec = {"final_failure_class": "tb_quality:weak",
               "kill": {"gold_baseline": "fail", "killed": 6,
                        "detail": []}}
        self.assertEqual(remap_historical_tb_quality(rec),
                         "tb_quality:gold_false_positive")
        # No kill measurement: aggregate cannot be split, no guessing.
        self.assertEqual(remap_historical_tb_quality(
            {"final_failure_class": "tb_quality:weak", "kill": None}),
            "tb_quality:weak")
        self.assertEqual(remap_historical_tb_quality(
            {"final_failure_class": "interface:mismatch"}),
            "interface:mismatch")


if __name__ == "__main__":
    unittest.main()


class TbRepairRoutingTest(unittest.TestCase):
    """tb_repair分流: compile_error gets first error + subset +
    minimal-change order, never strengthen-checks; weak_kill
    keeps strengthen; tool_crash is not a model repair."""

    def test_compile_error_prompt(self):
        from gen.loop import tb_repair_prompt
        text = tb_repair_prompt(
            "tb_quality:compile_error",
            {"first_error": "m_tb.sv:9: syntax error",
             "construct": "concurrent_assertion",
             "blacklist_hits": [{
                 "file": "m_tb.sv", "line": 9,
                 "construct": "concurrent_assertion",
                 "alternative": "use immediate assertions"}]})
        self.assertIn("m_tb.sv:9: syntax error", text)
        self.assertIn("minimal change", text)
        self.assertIn("Do NOT strengthen", text)
        self.assertIn("Icarus Verilog 12", text)
        self.assertIn("use immediate assertions", text)

    def test_weak_kill_and_false_positive_prompts(self):
        from gen.loop import tb_repair_prompt
        weak = tb_repair_prompt("tb_quality:weak_kill")
        self.assertIn("Strengthen checks", weak)
        fp = tb_repair_prompt("tb_quality:gold_false_positive")
        self.assertIn("gold (correct) design", fp)
        self.assertNotIn("Strengthen checks", fp)

    def test_gold_false_positive_prompt_embeds_baseline_errors(self):
        from gen.loop import tb_repair_prompt
        ev = {"baseline_errors":
              "ERROR [615000]: rdata_o differs from expected\n"
              "axil_reg_slave_tb done: checks=24837 errors=3"}
        text = tb_repair_prompt("tb_quality:gold_false_positive", ev)
        self.assertIn("ERROR [615000]: rdata_o differs", text)
        self.assertIn("checks=24837 errors=3", text)
        self.assertIn("hand-computed", text)
        self.assertIn("the spec wins", text)
        self.assertNotIn("Strengthen checks", text)
        # No evidence recorded: still routed, absence is explicit.
        bare = tb_repair_prompt("tb_quality:gold_false_positive")
        self.assertIn("no baseline mismatch output recorded", bare)

    def test_extract_baseline_errors_bounded(self):
        from gen.loop import extract_baseline_errors
        out = "\n".join(
            [f"ERROR [{i}]: mismatch {i} " + "x" * 200
             for i in range(20)]
            + ["ERROR: /home/runner/work/m_tb.sv:318: $urandom seed",
               "m_tb done: checks=407932 errors=15"])
        text = extract_baseline_errors(out)
        self.assertLessEqual(len(text), 1200)
        self.assertIn("ERROR [0]: mismatch 0", text)
        self.assertIn("checks=407932 errors=15", text)
        self.assertNotIn("ERROR [9]:", text)
        self.assertNotIn("/home/runner", text)
        self.assertEqual(extract_baseline_errors(""), "")
        runtime = extract_baseline_errors(
            "ERROR: /tmp/x/down_counter_tb.sv:318: $urandom's seed "
            "must be an integer/time variable or a register.")
        self.assertIn("down_counter_tb.sv:318", runtime)
        self.assertNotIn("/tmp/x", runtime)

    def test_tool_crash_label_and_prompt(self):
        from gen.loop import tb_repair_prompt
        self.assertEqual(classify_tb_quality(
            {"gold_baseline": "tool_crash", "killed": 0,
             "detail": []}), "tool:crash")
        self.assertEqual(classify_tb_quality(
            {"gold_baseline": "pass", "killed": 0,
             "detail": [{"result": "tool_crash"}]}), "tool:crash")
        got = classify_gate(gate(
            "tb_compile", "tool_crash: iverilog aborted (rc=134)",
            "error"))
        self.assertEqual(got["primary"]["failure_class"],
                         "tool:crash")
        self.assertEqual(FAILURE_CLASSES["tool:crash"][1],
                         "retry_or_stop")
        self.assertIn("not a TB verdict",
                      tb_repair_prompt("tool:crash"))

    def test_tb_compile_classification_and_evidence(self):
        rec = {"stages": [{
            "stage": "tb_compile", "status": "fail",
            "detail": "tb_compile:break: m_tb.sv:4: syntax error",
            "data": {"evidence": {"type": "tb_compile",
                                  "construct": "break"}}}]}
        got = classify_gate(rec)
        self.assertEqual(got["primary"]["failure_class"],
                         "sim:tb_compile")
        self.assertEqual(got["route"], "tb_repair")
        self.assertEqual(
            got["primary"]["stage_evidence"]["construct"], "break")

    def test_tb_missing_classification_prompt_and_scope(self):
        from gen.loop import tb_repair_prompt
        rec = {"stages": [{
            "stage": "tb_compile", "status": "fail",
            "detail": "tb_missing: expected gen/m_v1/tb/m_tb.sv",
            "data": {"evidence": {
                "type": "tb_missing",
                "expected": "gen/m_v1/tb/m_tb.sv",
                "present": ["gen/m_v1/rtl/m.sv"]}}}]}
        got = classify_gate(rec)
        self.assertEqual(got["primary"]["failure_class"],
                         "tb_quality:missing")
        self.assertEqual(got["route"], "tb_repair")
        self.assertEqual(got["allowed_globs"],
                         ["gen/*/tb/*.sv", "gen/*/assert/*.sv"])
        again = classify_gate(rec)
        self.assertEqual(got["primary"]["signature"],
                         again["primary"]["signature"])
        prompt = tb_repair_prompt(
            "tb_quality:missing",
            rec["stages"][0]["data"]["evidence"])
        for token in ("gen/m_v1/tb/m_tb.sv", "checks=<n>",
                       "errors=<m>", "$finish", "watchdog",
                       "default parameters", "reference",
                       "Do not modify the RTL"):
            self.assertIn(token, prompt)
        self.assertNotIn("Strengthen checks", prompt)
        self.assertTrue(repair_allowed(
            "tb_quality:missing", "gen/m_v1/tb/m_tb.sv"))
        self.assertFalse(repair_allowed(
            "tb_quality:missing", "gen/m_v1/rtl/m.sv"))
        compile_prompt = tb_repair_prompt(
            "sim:tb_compile",
            {"first_error": "m_tb.sv:3: syntax error",
             "construct": "syntax",
             "source_context": "m_tb.sv:3: clk = ;"})
        self.assertIn("m_tb.sv:3: clk = ;", compile_prompt)
