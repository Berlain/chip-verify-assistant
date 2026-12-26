"""Formal evidence F0 observe / F1 evidence tests (offline; no sby in CI).

Real sby/Verilator runs are local integration checks, declared in
the F0 report -- CI green here does not mean formal ran.
"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gen import GenError, gen_gate  # noqa: E402
from gen.formal import (  # noqa: E402
    audit_assertion_weakening, checker_rule_hits,
    classify_counterexample, compare_formal_distributions,
    distribution_of, parse_assertions, run_formal,
    summarize_counterexample, translate_body,
    translate_checker)
from gen.loop import (  # noqa: E402
    FAILURE_CLASSES, classify_gate, formal_repair_prompt,
    repair_allowed)
from gen.pipeline import CODING_RULES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SPEC = (ROOT / "specs" / "counter_v1.md").read_text()

RTL = """module counter (
    input logic clk, input logic rst_n, input logic en_i,
    output logic [7:0] count_o, output logic overflow_o);
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) count_o <= 8'd0;
    else if (en_i) count_o <= count_o + 8'd1;
  end
  assign overflow_o = en_i && (count_o == 8'hff);
endmodule
"""

SVA = """module counter_sva (input logic clk, input logic rst_n,
                    input logic en_i, input logic [7:0] count_o,
                    input logic overflow_o);
  property p_hold;
    @(posedge clk) disable iff (!rst_n)
      (!en_i) |=> (count_o == $past(count_o));
  endproperty
  a_hold: assert property (p_hold);
  a_ovf: assert property (@(posedge clk) disable iff (!rst_n)
      (count_o == 8'hff && en_i) |-> overflow_o);
  a_plain: assert property (@(posedge clk) disable iff (!rst_n)
      count_o !== 8'hxx);
  a_delay: assert property (@(posedge clk) en_i ##1 overflow_o);
  a_unknown: assert property (@(posedge clk) !$isunknown(count_o));
  always @(posedge clk) begin
    if (rst_n) assert (count_o == count_o) else $error("x");
  end
endmodule
"""


class TranslateTest(unittest.TestCase):
    def setUp(self):
        self.trans = translate_checker(RTL, SVA, sva_name="counter_sva.sv")
        self.by_id = {e["id"]: e for e in self.trans["ledger"]}

    def test_ledger_complete_no_silent_drops(self):
        self.assertEqual(len(self.trans["ledger"]), 5)
        self.assertEqual(self.by_id["a_hold"]["status"], "translated")
        self.assertEqual(self.by_id["a_hold"]["kind"], "nonoverlap")
        self.assertEqual(self.by_id["a_hold"]["via"], "property p_hold")
        self.assertEqual(self.by_id["a_ovf"]["kind"], "overlap")
        self.assertEqual(self.by_id["a_plain"]["kind"], "plain")

    def test_unsupported_reported_with_construct(self):
        e = self.by_id["a_delay"]
        self.assertEqual(e["status"], "unsupported")
        self.assertIn("##", e["reason"])

    def test_isunknown_vacuous_not_proven(self):
        e = self.by_id["a_unknown"]
        self.assertEqual(e["status"], "vacuous_2state")
        self.assertTrue(any("isunknown" in f for f in e["flags"]))

    def test_case_eq_flagged_and_rewritten(self):
        e = self.by_id["a_plain"]
        self.assertTrue(any("case_eq" in f for f in e["flags"]))
        self.assertNotIn("!==", e["code"])

    def test_immediate_asserts_counted_and_stripped(self):
        self.assertEqual(self.trans["immediate_asserts_stripped"], 1)
        for src in self.trans["checkers"].values():
            self.assertNotIn('$error("x")', src)

    def test_reset_assumption_declared(self):
        self.assertEqual(len(self.trans["assumptions"]), 1)
        self.assertEqual(self.trans["assumptions"][0]["source"],
                         "harness")
        self.assertIn("initial assume(!rst_n)",
                      self.trans["wrapper_src"])

    def test_cover_code_only_for_implications(self):
        self.assertIn("cover:a_hold", self.trans["checkers"])
        self.assertNotIn("cover:a_plain", self.trans["checkers"])

    def test_translate_body_clock_subset(self):
        tr = translate_body("@(negedge clk) en_i |-> overflow_o")
        self.assertEqual(tr["status"], "unsupported")


class DistributionTest(unittest.TestCase):
    def test_grades_never_merged(self):
        dist = distribution_of([
            {"grade": "proven_unbounded"}, {"grade": "bounded_pass"},
            {"grade": "counterexample"}, {"grade": "inconclusive"},
            {"grade": "unsupported"}, {"grade": "vacuous"}])
        self.assertEqual(sum(dist.values()), 6)
        self.assertNotIn("formal_pass", dist)


class RunFormalOfflineTest(unittest.TestCase):
    def test_tool_missing_skips_never_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "counter.sv").write_text(RTL)
            (root / "counter_sva.sv").write_text(SVA)
            with mock.patch("gen.formal._bin_dir", return_value=None):
                block = run_formal(
                    spec_id="counter_v1", rtl_path=root / "counter.sv",
                    sva_path=root / "counter_sva.sv", spec_path=None,
                    work_dir=root / "formal")
            self.assertEqual(block["status"], "skipped")
            self.assertEqual(block["translation"]["total"], 5)
            self.assertEqual(block["translation"]["translated"], 4)
            self.assertEqual(len(block["translation"]["unsupported"]), 1)
            dist = block["distribution"]
            self.assertEqual(dist["unsupported"], 1)
            self.assertEqual(dist["vacuous"], 1)
            self.assertEqual(dist["inconclusive"], 3)
            self.assertEqual(dist["proven_unbounded"], 0)
            self.assertNotIn("formal_pass", block)

    def test_missing_sva_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "counter.sv").write_text(RTL)
            block = run_formal(
                spec_id="counter_v1", rtl_path=root / "counter.sv",
                sva_path=root / "nope_sva.sv", spec_path=None,
                work_dir=root / "formal")
            self.assertEqual(block["status"], "skipped")

    def test_bad_mode_rejected(self):
        with self.assertRaises(Exception):
            run_formal(spec_id="counter_v1", rtl_path=Path("x"),
                       sva_path=Path("y"), spec_path=None,
                       work_dir=Path("z"), mode="gate")


def make_root(tmp: Path) -> Path:
    (tmp / "specs").mkdir(parents=True)
    (tmp / "specs" / "counter_v1.md").write_text(SPEC)
    (tmp / "configs").mkdir()
    shutil.copy(ROOT / "configs" / "verdict_tbs.toml",
                tmp / "configs" / "verdict_tbs.toml")
    shutil.copytree(ROOT / "gen" / "counter_v1",
                    tmp / "gen" / "counter_v1")
    return tmp


FAKE_BLOCK = {
    "schema_version": 1, "mode": "observe", "status": "completed",
    "distribution": {"proven_unbounded": 1, "bounded_pass": 0,
                     "counterexample": 2, "inconclusive": 0,
                     "unsupported": 1, "vacuous": 0},
    "assertions": [], "wall_s": 1.0,
}


@unittest.skipUnless(shutil.which("yosys") and shutil.which("verilator")
                     and shutil.which("iverilog"),
                     "EDA tools required (sim_doctor check first)")
class GateFormalTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_off_is_baseline_with_formal_null(self):
        out = gen_gate(self.root, "counter_v1")
        self.assertIsNone(out["formal"])
        self.assertNotIn("formal",
                         [s["stage"] for s in out["stages"]])

    def test_observe_verdict_verbatim_identical(self):
        off = gen_gate(self.root, "counter_v1")
        with mock.patch("gen.formal.run_formal",
                        return_value=dict(FAKE_BLOCK)):
            on = gen_gate(self.root, "counter_v1", formal="observe")
        for key in ("status", "counts_as_pass", "signature",
                    "classification"):
            self.assertEqual(off[key], on[key], key)
        self.assertEqual(on["formal"]["distribution"]
                         ["counterexample"], 2)
        stages = [s["stage"] for s in on["stages"]]
        self.assertLess(stages.index("synth"), stages.index("formal"))
        self.assertLess(stages.index("formal"),
                        stages.index("tb_compile"))
        formal_stage = next(s for s in on["stages"]
                            if s["stage"] == "formal")
        self.assertEqual(formal_stage["status"], "observe")

    def test_bad_formal_mode_rejected(self):
        with self.assertRaises(GenError):
            gen_gate(self.root, "counter_v1", formal="gate")

    def test_evidence_mode_routes_without_changing_verdict(self):
        off = gen_gate(self.root, "counter_v1")
        block = dict(FAKE_BLOCK, mode="evidence", assertions=[{
            "id": "a_hold", "grade": "counterexample",
            "classification": "checker_suspect",
            "classification_basis": ["r2_hold_no_completion_"
                                     "exemption"],
            "trace_ref": "data/gen/formal/counter_v1/traces/"
                         "a_hold.vcd",
            "replay": "reproduced",
            "evidence_summary": "formal counterexample a_hold"}])
        with mock.patch("gen.formal.run_formal", return_value=block):
            on = gen_gate(self.root, "counter_v1", formal="evidence")
        for key in ("status", "counts_as_pass", "signature"):
            self.assertEqual(off[key], on[key], key)
        cls = on["classification"]
        self.assertEqual(cls["primary"]["failure_class"],
                         "formal:checker_suspect")
        self.assertEqual(cls["route"], "tb_repair")
        self.assertEqual(cls["allowed_globs"],
                         ["gen/*/assert/*.sv"])
        self.assertIn("a_hold", cls["primary"]["signature"])
        self.assertLessEqual(
            len(cls["primary"]["evidence"]["summary"]), 2000)

    def test_undeclared_assume_scan_intercept(self):
        sva = (self.root / "gen" / "counter_v1" / "assert"
               / "counter_sva.sv")
        sva.write_text(sva.read_text().replace(
            "endmodule",
            "  a_asm: assume property (@(posedge clk) en_i);\n"
            "endmodule"))
        out = gen_gate(self.root, "counter_v1")
        scan = next(s for s in out["stages"] if s["stage"] == "scan")
        self.assertEqual(scan["status"], "fail")
        self.assertIn("undeclared assume", scan["detail"])

    def test_tb_scan_failure_still_observes_formal(self):
        # Archived packet/crc shape: gate stops at scan on TB
        # constructs; formal needs RTL+SVA only and must still run.
        tb = self.root / "gen" / "counter_v1" / "tb" / "counter_tb.sv"
        tb.write_text(tb.read_text() + "\n// struct in tb\n"
                      "typedef struct { int x; } s_t;\n")
        off = gen_gate(self.root, "counter_v1")
        self.assertEqual(off["status"], "fail")
        with mock.patch("gen.formal.run_formal",
                        return_value=dict(FAKE_BLOCK)) as run:
            on = gen_gate(self.root, "counter_v1", formal="observe")
        run.assert_called_once()
        for key in ("status", "counts_as_pass", "signature",
                    "classification"):
            self.assertEqual(off[key], on[key], key)
        self.assertEqual(on["formal"]["status"], "completed")

    def test_denied_rtl_construct_never_reaches_formal_tools(self):
        rtl = self.root / "gen" / "counter_v1" / "rtl" / "counter.sv"
        rtl.write_text(rtl.read_text()
                       + '\nimport "DPI-C" function void evil();\n')
        with mock.patch("gen.formal.run_formal",
                        return_value=dict(FAKE_BLOCK)) as run:
            on = gen_gate(self.root, "counter_v1", formal="observe")
        run.assert_not_called()
        self.assertEqual(on["formal"]["status"], "not_run")
        self.assertIn("not scan-clean", on["formal"]["reason"])


SPI_RTL = """module spi_master (input logic clk, input logic rst_n,
    input logic start_i, input logic miso_i,
    output logic busy_o, output logic done_o,
    output logic [7:0] rx_data_o);
endmodule
"""
SPI_SVA = """module spi_master_sva (input logic clk,
    input logic rst_n, input logic start_i, input logic miso_i,
    input logic busy_o, input logic done_o,
    input logic [7:0] rx_data_o);
  logic hold_valid_q; logic [7:0] hold_val_q;
  logic mosi_hold_q; logic tr_active_q;
  a_accept_requires_start: assert property (@(posedge clk)
      disable iff (!rst_n) $rose(busy_o) |-> (start_i === 1'b1));
  a_accept_liveness: assert property (@(posedge clk)
      disable iff (!rst_n) (!busy_o && start_i) |=> busy_o);
  a_rx_hold: assert property (@(posedge clk) disable iff (!rst_n)
      (hold_valid_q === 1'b1) |-> (rx_data_o === hold_val_q));
  a_mosi_hold: assert property (@(posedge clk)
      disable iff (!rst_n)
      ((mosi_hold_q === 1'b1) && (tr_active_q === 1'b0))
      |-> (busy_o === mosi_hold_q));
endmodule
"""
I2C_RTL = """module i2c_target (input logic clk, input logic rst_n,
    input logic sda_i, output logic sda_oe);
endmodule
"""
I2C_SVA = """module i2c_target_sva (input logic clk,
    input logic rst_n, input logic sda_i, input logic sda_oe);
  a_open_drain_bus_low: assert property (@(posedge clk)
      disable iff (!rst_n) (sda_oe === 1'b1) |-> (sda_i === 1'b0));
endmodule
"""


class ClassificationTest(unittest.TestCase):
    """Archived spike shapes: spi checker x2, i2c env."""

    def classify(self, rtl, sva, aid, **kw):
        from gen.formal import _dut_directions
        ins, outs = _dut_directions(rtl)
        entries = {e["id"]: e for e in parse_assertions(sva)}
        return classify_counterexample(
            entries[aid], dut_inputs=ins, dut_outputs=outs,
            replay=kw.pop("replay", "reproduced"), **kw)

    def test_r1_registered_edge_is_checker_not_env(self):
        got = self.classify(SPI_RTL, SPI_SVA,
                            "a_accept_requires_start")
        self.assertEqual(got["classification"], "checker_suspect")
        self.assertTrue(got["basis"][0].startswith("r1_"))

    def test_r2_hold_without_exemption_is_checker(self):
        got = self.classify(SPI_RTL, SPI_SVA, "a_rx_hold")
        self.assertEqual(got["classification"], "checker_suspect")
        self.assertTrue(got["basis"][0].startswith("r2_"))

    def test_guarded_hold_is_not_checker_shape(self):
        got = self.classify(SPI_RTL, SPI_SVA, "a_mosi_hold")
        self.assertEqual(got["classification"], "rtl_suspect")

    def test_env_property(self):
        got = self.classify(I2C_RTL, I2C_SVA,
                            "a_open_drain_bus_low")
        self.assertEqual(got["classification"],
                         "env_assumption_missing")

    def test_replay_mismatch_is_unknown_never_routed(self):
        got = self.classify(SPI_RTL, SPI_SVA, "a_rx_hold",
                            replay="replay_mismatch")
        self.assertEqual(got["classification"], "unknown")

    def test_gold_same_trigger_is_checker(self):
        got = self.classify(SPI_RTL, SPI_SVA, "a_mosi_hold",
                            gold_same_trigger=True)
        self.assertEqual(got["classification"], "checker_suspect")
        self.assertEqual(got["basis"], ["gold_rtl_same_trigger"])

    def test_checker_rule_hits_r1_r2_r3(self):
        spi = {(h["rule"], h["assertion_id"])
               for h in checker_rule_hits(SPI_SVA, SPI_RTL)}
        self.assertIn(("R1", "a_accept_requires_start"), spi)
        self.assertIn(("R2", "a_rx_hold"), spi)
        self.assertNotIn(("R3", "a_accept_requires_start"), spi)
        i2c = {(h["rule"], h["assertion_id"])
               for h in checker_rule_hits(I2C_SVA, I2C_RTL)}
        self.assertIn(("R3", "a_open_drain_bus_low"), i2c)

    def test_coding_rules_carry_r1_to_r5(self):
        text = "\n".join(CODING_RULES)
        for rule in ("R1", "R2", "R3", "R4", "R5"):
            self.assertIn(f"checker {rule}", text)


WEAK_BEFORE = """module c (input logic clk, input logic a_i,
    output logic b_o);
  x: assert property (@(posedge clk) a_i |-> b_o);
  y: assert property (@(posedge clk) b_o |=> a_i);
endmodule
"""


class WeakeningAuditTest(unittest.TestCase):
    def audit(self, after, **kw):
        return audit_assertion_weakening(
            WEAK_BEFORE, after,
            failure_class="formal:checker_suspect", **kw)

    def test_all_weakening_negatives_rejected(self):
        cases = {
            "assertion_deleted": WEAK_BEFORE.replace(
                "  y: assert property (@(posedge clk) b_o |=> a_i);\n",
                ""),
            "consequent_tautology": WEAK_BEFORE.replace(
                "a_i |-> b_o", "a_i |-> 1'b1"),
            "antecedent_narrowed": WEAK_BEFORE.replace(
                "a_i |->", "(a_i && b_o) |->"),
            "new_assume": WEAK_BEFORE.replace(
                "endmodule",
                "  z: assume property (@(posedge clk) a_i);\n"
                "endmodule"),
            "unsupported_escape": WEAK_BEFORE.replace(
                "a_i |-> b_o", "a_i ##1 b_o"),
        }
        for kind, after in cases.items():
            got = self.audit(after)
            self.assertTrue(got["rejected"], kind)
            self.assertIn(kind, [e["kind"] for e in
                                 got["weakening_events"]], kind)

    def test_alignment_fixes_allowed(self):
        past = self.audit(WEAK_BEFORE.replace(
            "a_i |-> b_o", "$rose(b_o) |-> $past(a_i)"))
        self.assertFalse(past["rejected"])
        exempt = self.audit(WEAK_BEFORE.replace(
            "a_i |->", "(a_i && !done_o) |->"))
        self.assertFalse(exempt["rejected"])
        self.assertEqual(exempt["allowed_changes"][0]["kind"],
                         "completion_exemption")

    def test_distribution_guardrails(self):
        before = {"proven_unbounded": 10, "counterexample": 2,
                  "unsupported": 0}
        after = {"proven_unbounded": 9, "counterexample": 1,
                 "unsupported": 1}
        kinds = [e["kind"] for e in
                 compare_formal_distributions(before, after)]
        self.assertIn("proven_drop", kinds)
        self.assertIn("counterexample_via_unsupported", kinds)


class FormalRoutingTest(unittest.TestCase):
    def test_failure_classes_and_globs(self):
        self.assertEqual(FAILURE_CLASSES["formal:rtl_suspect"][1],
                         "inner")
        self.assertTrue(repair_allowed(
            "formal:rtl_suspect", "gen/x/rtl/m.sv"))
        self.assertFalse(repair_allowed(
            "formal:rtl_suspect", "gen/x/assert/m_sva.sv"))
        for cls in ("formal:checker_suspect",
                    "formal:env_assumption"):
            self.assertTrue(repair_allowed(
                cls, "gen/x/assert/m_sva.sv"), cls)
            self.assertFalse(repair_allowed(
                cls, "gen/x/tb/m_tb.sv"), cls)
            self.assertFalse(repair_allowed(
                cls, "gen/x/rtl/m.sv"), cls)
        self.assertFalse(repair_allowed(
            "formal:unknown", "gen/x/rtl/m.sv"))

    def test_observe_stage_no_diagnostic_evidence_expands(self):
        diag = {"failure_class": "formal:rtl_suspect",
                "assertion_id": "a_x", "classification": "rtl_suspect",
                "evidence_summary": "formal counterexample a_x"}
        for status, expect in (("observe", None),
                               ("evidence", "formal:rtl_suspect")):
            rec = {"stages": [{"stage": "formal", "status": status,
                               "detail": "formal",
                               "data": {"formal_diagnostics":
                                        [diag]}}]}
            got = classify_gate(rec)
            primary = got["primary"]
            self.assertEqual(
                primary["failure_class"] if primary else None,
                expect, status)

    def test_existing_primary_unchanged_by_formal_diag(self):
        rec = {"stages": [
            {"stage": "scan", "status": "fail",
             "detail": "tb construct struct"},
            {"stage": "formal", "status": "evidence",
             "detail": "formal",
             "data": {"formal_diagnostics": [{
                 "failure_class": "formal:checker_suspect",
                 "assertion_id": "a_x",
                 "evidence_summary": "cex"}]}}]}
        got = classify_gate(rec)
        self.assertEqual(got["primary"]["failure_class"],
                         "scan:denied_construct")
        self.assertEqual(len(got["all_diagnostics"]), 2)

    def test_summary_violation_cycle_is_failed_step_minus_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "t.vcd"
            trace.write_text(
                "$scope module formal_top $end\n"
                "$var wire 1 ! busy_o $end\n"
                "$var wire 1 \" start_i $end\n"
                "$upscope $end\n$enddefinitions $end\n"
                "#0\n0!\n1\"\n#10\n1!\n0\"\n#20\n0!\n0\"\n")
            text = summarize_counterexample(
                {"id": "a_x", "source": "c.sv:1", "body": "b",
                 "antecedent": "$rose(busy_o)",
                 "consequent": "start_i", "failed_step": 2},
                trace_path=str(trace), dut_inputs={"start_i"},
                replay="reproduced")
            self.assertIn("violation cycle: 1", text)
            self.assertIn("cycle 1*: busy_o=1 start_i=0", text)

    def test_pick_trace_prefers_complete_over_truncated(self):
        from gen.formal import _pick_trace
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "engine_0").mkdir(); (out / "engine_1").mkdir()
            (out / "engine_0" / "trace.vcd").write_text(
                "$enddefinitions $end\n#0\nb1 n0\n#10\n#20\n")
            (out / "engine_1" / "trace.vcd").write_text(
                "$enddefinitions $end\n#0\nb1 n0\n#10\nb0 n0\n"
                "#20\nb1 n0\n")
            self.assertIn("engine_1", _pick_trace(out))

    def test_repair_prompts_state_audit(self):
        prompt = formal_repair_prompt("formal:checker_suspect")
        self.assertIn("weakening audit", prompt)
        self.assertIn("env_property", formal_repair_prompt(
            "formal:env_assumption"))


class FormalF2AuditTests(unittest.TestCase):
    """F2: assumption audit, spec mapping, immediate extraction."""

    def _audit(self, assumptions, **kw):
        from gen.formal import audit_assumptions
        return audit_assumptions(
            assumptions, dut_inputs={"clk", "rst_n", "en_i"},
            dut_outputs={"count_o", "overflow_o"},
            internal_signals={"hold_q"}, **kw)

    def test_harness_reset_assumption_passes(self):
        r = self._audit([{"id": "asm_reset_initial", "kind": "reset",
                          "statement": "initial assume(!rst_n)",
                          "source": "harness"}])
        self.assertTrue(r["ok"], r)

    def test_assuming_output_rejected(self):
        r = self._audit([{"id": "a1", "source": "spec",
                          "spec_ref": "semantics.reset",
                          "expr": "count_o == 8'd0"}])
        self.assertFalse(r["ok"])
        self.assertEqual(r["violations"][0]["kind"],
                         "assumes_dut_output")

    def test_assuming_internal_rejected(self):
        r = self._audit([{"id": "a1", "source": "human",
                          "approver": "alen", "expr": "!hold_q"}])
        self.assertFalse(r["ok"])
        self.assertEqual(r["violations"][0]["kind"],
                         "assumes_internal_signal")

    def test_undeclared_source_and_missing_refs_rejected(self):
        r = self._audit([
            {"id": "a1", "source": "model", "expr": "en_i"},
            {"id": "a2", "source": "spec", "expr": "en_i"},
            {"id": "a3", "source": "human", "expr": "en_i"}])
        kinds = {v["kind"] for v in r["violations"]}
        self.assertEqual(kinds, {"undeclared_source",
                                 "spec_assumption_without_ref",
                                 "human_assumption_without_waiver"})

    def test_assumption_matching_consequent_rejected(self):
        r = self._audit(
            [{"id": "a1", "source": "spec",
              "spec_ref": "semantics.latency", "expr": "en_i"}],
            assertion_consequents=["en_i"])
        self.assertFalse(r["ok"])
        self.assertEqual(r["violations"][0]["kind"],
                         "assumption_matches_consequent")

    def test_undeclared_assume_in_checker_rejected(self):
        r = self._audit([], checker_src="initial assume(en_i);")
        self.assertFalse(r["ok"])

    def test_spec_mapping_coverage_and_violations(self):
        from gen.formal import build_spec_mapping, spec_clauses
        clauses = spec_clauses(SPEC)
        self.assertTrue(any(c["id"].startswith("semantics.")
                            for c in clauses))
        sva = ("module c(input logic clk);\n"
               "  // spec_ref: semantics.reset\n"
               "  a_rst: assert property (@(posedge clk) 1'b1);\n"
               "  // spec_ref: semantics.nope\n"
               "  a_bad: assert property (@(posedge clk) 1'b1);\n"
               "  a_plain: assert property (@(posedge clk) 1'b1);\n"
               "endmodule\n")
        m = build_spec_mapping(SPEC, sva,
                               ["a_rst", "a_bad", "a_plain"])
        self.assertEqual(m["mapping"]["semantics.reset"], ["a_rst"])
        self.assertEqual(m["unannotated_assertions"], ["a_plain"])
        self.assertEqual(m["violations"][0]["kind"],
                         "unknown_spec_ref")
        self.assertIn("semantics.latency", m["unmapped_clauses"])
        self.assertGreater(m["coverage"], 0)
        self.assertLess(m["coverage"], 1)

    def test_env_property_excluded_from_distribution(self):
        sva = SVA.replace(
            "  a_ovf:",
            "  // env_property\n  a_env: assert property "
            "(@(posedge clk) en_i |-> en_i);\n  a_ovf:")
        trans = translate_checker(RTL, sva)
        by_id = {e["id"]: e for e in trans["ledger"]}
        self.assertEqual(by_id["a_env"]["status"], "env_property")
        self.assertNotIn("a_env", trans["checkers"])

    def test_immediate_extraction_clocked_vs_comb(self):
        from gen.formal import (extract_immediate_assertions,
                                single_clock_checker_src)
        sva = ("module c(input logic clk, input logic rst_n,\n"
               "           input logic [7:0] count_o);\n"
               "  logic [7:0] prev_q;\n"
               "  always_ff @(posedge clk or negedge rst_n) begin\n"
               "    if (!rst_n) prev_q <= 8'd0;\n"
               "    else begin\n"
               "      a_step: assert (count_o <= prev_q + 8'd1);\n"
               "      prev_q <= count_o;\n"
               "    end\n"
               "  end\n"
               "  always_comb begin\n"
               "    assert (count_o != 8'hxx);\n"
               "  end\n"
               "endmodule\n")
        entries = extract_immediate_assertions(sva)
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0]["id"], "a_step")
        self.assertEqual(entries[0]["status"], "runnable")
        self.assertEqual(entries[1]["status"], "unsupported")
        src = single_clock_checker_src(sva, 0)
        self.assertIn("@(posedge clk)", src)
        self.assertNotIn("negedge rst_n", src)
        self.assertIn("a_step", src)

    def test_run_formal_audit_rejection_grades_vacuous(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "rtl.sv").write_text(RTL)
            (root / "sva.sv").write_text(SVA)
            block = run_formal(
                spec_id="counter_v1", rtl_path=root / "rtl.sv",
                sva_path=root / "sva.sv", spec_path=None,
                work_dir=root / "work", mode="observe",
                declared_assumptions=[{
                    "id": "cheat", "source": "spec",
                    "spec_ref": "semantics.reset",
                    "expr": "count_o == 8'd0"}])
            self.assertFalse(block["assumption_audit"]["ok"])
            self.assertEqual(
                block["distribution"]["proven_unbounded"], 0)
            self.assertTrue(all(
                a["grade"] in ("vacuous", "unsupported")
                for a in block["assertions"]))
            self.assertIn("spec_mapping", block)
            self.assertIn("immediate_assertions", block)

    def test_coding_rules_carry_spec_ref(self):
        self.assertTrue(any("spec_ref" in r for r in CODING_RULES))



if __name__ == "__main__":
    unittest.main()
