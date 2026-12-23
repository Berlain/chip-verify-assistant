"""B1 generation pipeline tests (design-gen-design.md section 3/8)."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gen import GenError, gen_gate, gen_register, parse_spec_text  # noqa: E402
from gen.pipeline import load_spec  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SPEC = (ROOT / "specs" / "counter_v1.md").read_text()


def make_root(tmp: Path) -> Path:
    (tmp / "specs").mkdir(parents=True)
    (tmp / "specs" / "counter_v1.md").write_text(SPEC)
    (tmp / "configs").mkdir()
    shutil.copy(ROOT / "configs" / "verdict_tbs.toml",
                tmp / "configs" / "verdict_tbs.toml")
    shutil.copytree(ROOT / "gen" / "counter_v1",
                    tmp / "gen" / "counter_v1")
    tb = tmp / "examples" / "simrun" / "counter" / "tb"
    tb.mkdir(parents=True)
    shutil.copy(ROOT / "examples" / "simrun" / "counter" / "tb"
                / "tb_counter.sv", tb / "tb_counter.sv")
    return tmp


class SpecTest(unittest.TestCase):
    def test_example_spec_parses(self):
        spec = parse_spec_text(SPEC)
        self.assertEqual(spec.module, "counter")
        self.assertEqual(len(spec.interface), 5)

    def test_missing_semantics_rejected(self):
        bad = SPEC.replace("  overflow:", "  spill:")
        with self.assertRaises(GenError):
            parse_spec_text(bad)

    def test_unknown_field_rejected(self):
        bad = SPEC.replace("module: counter",
                           "module: counter\nsurprise: 1")
        with self.assertRaises(GenError):
            parse_spec_text(bad)

    def test_unregistered_spec_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(GenError):
                load_spec(Path(tmp), "nope_v1")


@unittest.skipUnless(shutil.which("yosys") and shutil.which("verilator")
                     and shutil.which("iverilog"),
                     "EDA tools required (sim_doctor check first)")
class GateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_static_gate_passes_without_verdict(self):
        out = gen_gate(self.root, "counter_v1")
        self.assertEqual(out["status"], "static_pass", out)
        self.assertFalse(out["counts_as_pass"])

    def test_missing_tb_gate_fails_not_static_pass(self):
        (self.root / "gen" / "counter_v1" / "tb"
         / "counter_tb.sv").unlink()
        out = gen_gate(self.root, "counter_v1")
        self.assertEqual(out["status"], "fail", out)
        self.assertFalse(out["counts_as_pass"])
        primary = out["classification"]["primary"]
        self.assertEqual(primary["failure_class"],
                         "tb_quality:missing")
        self.assertEqual(out["classification"]["route"],
                         "tb_repair")
        self.assertEqual(out["stages"][-1]["stage"], "tb_compile")

    def test_gold_verdict_passes_and_registers(self):
        out = gen_gate(self.root, "counter_v1",
                       verdict_source="gold_tb",
                       verdict_tb_id="counter_gold_tb")
        self.assertEqual(out["status"], "pass", out)
        self.assertTrue(out["counts_as_pass"])
        audit = gen_register(self.root, "counter_v1",
                             verdict_source="gold_tb",
                             verdict_tb_id="counter_gold_tb")
        self.assertTrue(audit["counts_as_pass"])
        self.assertTrue((self.root / audit["audit"]).is_file())

    def test_generated_tb_verdict_refused(self):
        with self.assertRaises(GenError):
            gen_register(self.root, "counter_v1",
                         verdict_source="gold_tb",
                         verdict_tb_id="counter_tb")

    def test_degraded_never_counts_as_pass(self):
        out = gen_gate(self.root, "counter_v1",
                       verdict_source="degraded",
                       verdict_tb_id="counter_gold_tb")
        self.assertEqual(out["status"], "pass", out)
        self.assertFalse(out["counts_as_pass"])

    def test_scan_rejects_finish_in_rtl_before_tools(self):
        rtl = self.root / "gen" / "counter_v1" / "rtl" / "counter.sv"
        rtl.write_text(rtl.read_text() + "\ninitial $finish;\n")
        out = gen_gate(self.root, "counter_v1")
        self.assertEqual(out["status"], "fail")
        scan = [x for x in out["stages"] if x["stage"] == "scan"]
        self.assertEqual(scan[0]["status"], "fail")

    def test_scan_ignores_denied_words_in_comments_and_strings(self):
        # B2 regression: prose like "no bind" / "after reset release"
        # and $error strings must not trip the denylist scan.
        rtl = self.root / "gen" / "counter_v1" / "rtl" / "counter.sv"
        rtl.write_text(rtl.read_text() +
                       "\n// no bind, no force; after reset release\n"
                       "/* defparam $finish SIMRUN */\n")
        tb = self.root / "gen" / "counter_v1" / "tb" / "counter_tb.sv"
        tb.write_text(tb.read_text() +
                      '\n// checker uses no bind\n'
                      'initial $error("did not force outputs");\n')
        out = gen_gate(self.root, "counter_v1")
        scan = [s for s in out["stages"] if s["stage"] == "scan"]
        self.assertEqual(scan[0]["status"], "pass", out)

    def test_scan_still_rejects_real_force_and_bind(self):
        rtl = self.root / "gen" / "counter_v1" / "rtl" / "counter.sv"
        rtl.write_text(rtl.read_text() +
                       "\ninitial force count_o = 8'd0;\n")
        out = gen_gate(self.root, "counter_v1")
        self.assertEqual(out["status"], "fail")
        scan = [x for x in out["stages"] if x["stage"] == "scan"]
        self.assertEqual(scan[0]["status"], "fail")
        rtl.write_text(rtl.read_text().replace(
            "initial force count_o = 8'd0;",
            "bind counter counter_sva u_sva (.*);"))
        out = gen_gate(self.root, "counter_v1")
        self.assertEqual(out["status"], "fail")
        scan = [x for x in out["stages"] if x["stage"] == "scan"]
        self.assertEqual(scan[0]["status"], "fail")

    def test_whitelist_rejects_extra_artifact(self):
        extra = self.root / "gen" / "counter_v1" / "rtl" / "evil.sv"
        extra.write_text("module evil; endmodule\n")
        out = gen_gate(self.root, "counter_v1")
        self.assertEqual(out["status"], "fail")
        wl = [x for x in out["stages"] if x["stage"] == "whitelist"]
        self.assertEqual(wl[0]["status"], "fail")

    def test_interface_mismatch_classified(self):
        rtl = self.root / "gen" / "counter_v1" / "rtl" / "counter.sv"
        rtl.write_text(rtl.read_text().replace("[7:0] count_o",
                                              "[3:0] count_o"))
        out = gen_gate(self.root, "counter_v1")
        self.assertEqual(out["status"], "fail", out)
        failed = [s for s in out["stages"] if s["status"] == "fail"]
        self.assertEqual(failed[0]["stage"], "interface")
        diff = failed[0]["data"]["evidence"]["diff"]
        self.assertTrue(any(d["kind"] == "width"
                            and d["port"] == "count_o" for d in diff))


if __name__ == "__main__":
    unittest.main()


class NormalizeAndLimitsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_normalize_fixes_format_and_archives_diff(self):
        from gen import normalize_artifacts
        from gen.pipeline import load_spec as ls
        rtl = self.root / "gen" / "counter_v1" / "rtl" / "counter.sv"
        rtl.write_text("\t" + rtl.read_text().rstrip("\n") + "   ")
        stage = normalize_artifacts(self.root, ls(self.root, "counter_v1"))
        self.assertEqual(stage.status, "pass")
        self.assertFalse(stage.data["counts_repair_round"])
        text = rtl.read_text()
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\t", text.splitlines()[0][:2])
        self.assertTrue((self.root / "data" / "gen"
                         / "counter_v1.normalize.json").is_file())

    def test_tb_over_soft_limit_warns_not_fails(self):
        tb = self.root / "gen" / "counter_v1" / "tb" / "counter_tb.sv"
        tb.write_text(tb.read_text() + "// filler\n" * 700)
        out = gen_gate(self.root, "counter_v1")
        wl = [x for x in out["stages"] if x["stage"] == "whitelist"][0]
        self.assertEqual(wl["status"], "pass", out)
        self.assertTrue(wl["data"]["soft_warnings"])

    def test_rtl_over_hard_limit_fails(self):
        rtl = self.root / "gen" / "counter_v1" / "rtl" / "counter.sv"
        rtl.write_text(rtl.read_text() + "// filler\n" * 500)
        out = gen_gate(self.root, "counter_v1")
        self.assertEqual(out["status"], "fail")

    def test_generation_rules_carry_interface_and_rules(self):
        from gen import generation_rules
        from gen.pipeline import load_spec as ls
        text = generation_rules(ls(self.root, "counter_v1"))
        self.assertIn("count_o", text)
        self.assertIn("explicit widths", text)
        self.assertIn("no lint waiver", text)


class DeterministicInterfaceRepairTest(unittest.TestCase):
    """crc_packet_parser smoke case: int'(MAX_PAYLOAD) elaboration
    syntax error must be repaired deterministically, verified by
    re-elaboration, without a model repair round."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    @unittest.skipUnless(shutil.which("yosys"),
                         "yosys required for interface elaboration")
    def test_int_cast_stripped_and_gate_passes(self):
        rtl = self.root / "gen" / "counter_v1" / "rtl" / "counter.sv"
        text = rtl.read_text()
        # Inject the crc shape into the counter fixture.
        text = text.replace("endmodule",
                            "  logic [7:0] shadow_q;\n"
                            "  always_ff @(posedge clk) begin\n"
                            "    for (int i = 0; i < int'(8); i++) begin\n"
                            "      shadow_q <= count_o;\n"
                            "    end\n  end\nendmodule")
        rtl.write_text(text)
        # Force the elaboration-failure path deterministically: newer
        # Yosys accepts int'(...) casts and elaborates cleanly (no
        # repair triggered), older Yosys (0.33) rejects them. Mock
        # only the first elaboration to fail with the observed error
        # shape; repair verification re-elaborates for real.
        from gen import pipeline as gen_pipeline
        real_elaborate = gen_pipeline._elaborate_ports
        calls = {"n": 0}

        def flaky_elaborate(rtl_path, spec, timeout_s):
            calls["n"] += 1
            if calls["n"] == 1:
                return None, ("counter.sv:42: ERROR: syntax error, "
                              "unexpected TOK_ID, expecting ')'")
            return real_elaborate(rtl_path, spec, timeout_s)

        with mock.patch.object(gen_pipeline, "_elaborate_ports",
                               side_effect=flaky_elaborate):
            out = gen_gate(self.root, "counter_v1")
        iface = [s for s in out["stages"] if s["stage"] == "interface"][0]
        self.assertEqual(iface["status"], "pass", out)
        repair = iface["data"]["deterministic_repair"]
        self.assertFalse(repair["counts_repair_round"])
        self.assertNotIn("int'(", rtl.read_text())
        self.assertTrue((self.root / "data" / "gen"
                         / "counter_v1.interface-repair.json").is_file())

    def test_port_rename_single_missing_extra(self):
        from gen import deterministic_interface_repair
        evidence = {"type": "interface_diff", "diff": [
            {"kind": "missing_port", "port": "count_o",
             "expected": {"dir": "output", "width": 8}, "actual": None},
            {"kind": "extra_port", "port": "cnt_o",
             "expected": None,
             "actual": {"dir": "output", "width": 8}}]}
        fix = deterministic_interface_repair(
            "module m(output logic [7:0] cnt_o); assign cnt_o = 0; "
            "endmodule\n", evidence)
        self.assertTrue(fix["changed"])
        self.assertIn("count_o", fix["text"])
        self.assertNotIn("cnt_o", fix["text"])

    def test_width_mismatch_not_auto_repaired(self):
        from gen import deterministic_interface_repair
        evidence = {"type": "interface_diff", "diff": [
            {"kind": "width", "port": "count_o",
             "expected": 8, "actual": 4}]}
        fix = deterministic_interface_repair("module m; endmodule\n",
                                             evidence)
        self.assertFalse(fix["changed"])
        self.assertEqual(fix["actions"], [])



class PyslangFallbackTest(unittest.TestCase):
    """pyslang fallback interface evidence: record-only enrichment
    on Yosys elaboration failure; never gates, never triggers or
    blocks deterministic repair, degrades gracefully without
    pyslang (CI has none)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(Path(self.tmp.name))
        self.rtl = (self.root / "gen" / "counter_v1" / "rtl"
                    / "counter.sv")
        from gen.pipeline import load_spec as ls
        self.spec = ls(self.root, "counter_v1")

    def tearDown(self):
        self.tmp.cleanup()

    def test_unavailable_degrades_without_exception(self):
        from gen import pipeline as gen_pipeline
        with mock.patch.dict(sys.modules, {"pyslang": None}):
            ev = gen_pipeline._pyslang_fallback_evidence(
                self.rtl, self.spec)
        self.assertFalse(ev["available"])
        self.assertTrue(ev["record_only"])

    @unittest.skipUnless(
        __import__("importlib.util", fromlist=["util"])
        .find_spec("pyslang"),
        "pyslang not installed (optional dependency)")
    def test_extraction_reports_port_diff(self):
        from gen import pipeline as gen_pipeline
        self.rtl.write_text(
            "module counter (input logic clk, input logic rst_n,\n"
            "  input logic en_i, output logic [3:0] count_o,\n"
            "  output logic overflow_o);\n"
            "  always_comb count_o = int'(8);\nendmodule\n")
        ev = gen_pipeline._pyslang_fallback_evidence(
            self.rtl, self.spec)
        self.assertTrue(ev["available"], ev)
        self.assertEqual(ev["ports"]["count_o"]["width"], 4)
        self.assertTrue(any(d["kind"] == "width"
                            and d["port"] == "count_o"
                            for d in ev["diff"]), ev)

    def test_elaboration_failure_still_fails_with_evidence(self):
        # Record-only: fallback evidence must not turn a Yosys
        # elaboration failure into a pass, with or without pyslang.
        from gen import pipeline as gen_pipeline
        with mock.patch.object(gen_pipeline.shutil, "which",
                               return_value="/usr/bin/yosys"), \
                mock.patch.object(
                    gen_pipeline, "_elaborate_ports",
                    return_value=(None, "counter.sv:1: ERROR: boom")):
            stage = gen_pipeline._interface_stage(
                self.root, self.spec, 10.0)
        self.assertEqual(stage.status, "fail")
        fallback = stage.data["evidence"]["pyslang_fallback"]
        self.assertTrue(fallback["record_only"])
        self.assertIn("available", fallback)


class TbCompileStageTest(unittest.TestCase):
    """tb_compile precheck (2026-12-22 decomposition): generated
    TB compiles inside the gate with the kill-measurement
    command; first error is evidence; tool abort is tool_crash.
    Tool outcomes are mocked so tests are deterministic across
    iverilog versions (newer releases accept constructs 12.0
    rejects -- presence/version must not decide the test)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(Path(self.tmp.name))
        from gen.pipeline import load_spec as ls
        self.spec = ls(self.root, "counter_v1")
        self.tb = (self.root / "gen" / "counter_v1" / "tb"
                   / "counter_tb.sv")

    def tearDown(self):
        self.tmp.cleanup()

    def test_compile_failure_first_error_evidence(self):
        from gen import pipeline as gen_pipeline
        self.tb.write_text(
            "module counter_tb;\n"
            "  assert property (@(posedge clk) 1);\nendmodule\n")
        with mock.patch.object(gen_pipeline.shutil, "which",
                               return_value="/usr/bin/iverilog"), \
                mock.patch.object(
                    gen_pipeline, "_run_tool",
                    return_value=(1, "counter_tb.sv:2: syntax error")):
            stage = gen_pipeline._tb_compile_stage(
                self.root, self.spec, 10.0)
        self.assertEqual(stage.status, "fail")
        ev = stage.data["evidence"]
        self.assertEqual(ev["construct"], "concurrent_assertion")
        self.assertEqual(ev["line"], 2)
        self.assertIn("syntax error", ev["first_error"])
        self.assertNotIn("/", ev["file"])

    def test_syntax_error_evidence_carries_source_context(self):
        from gen import pipeline as gen_pipeline
        self.tb.write_text(
            "module counter_tb;\n  logic clk;\n"
            "  initial begin clk = ; end\n"
            "  logic rst_n;\nendmodule\n")
        with mock.patch.object(gen_pipeline.shutil, "which",
                               return_value="/usr/bin/iverilog"), \
                mock.patch.object(
                    gen_pipeline, "_run_tool",
                    return_value=(1, "counter_tb.sv:3: syntax error")):
            stage = gen_pipeline._tb_compile_stage(
                self.root, self.spec, 10.0)
        ev = stage.data["evidence"]
        self.assertEqual(ev["construct"], "syntax")
        self.assertIn("counter_tb.sv:3:", ev["source_context"])
        self.assertIn("clk = ;", ev["source_context"])
        self.assertLessEqual(len(ev["source_context"]), 800)

    def test_tool_abort_is_tool_crash_not_tb_verdict(self):
        from gen import pipeline as gen_pipeline
        for rc in (134, -6):
            with mock.patch.object(gen_pipeline.shutil, "which",
                                   return_value="/usr/bin/iverilog"), \
                    mock.patch.object(gen_pipeline, "_run_tool",
                                      return_value=(rc, "abort")):
                stage = gen_pipeline._tb_compile_stage(
                    self.root, self.spec, 10.0)
            self.assertEqual(stage.status, "error", rc)
            self.assertEqual(stage.data["evidence"]["type"],
                             "tool_crash")

    def test_missing_tb_fails_and_missing_tool_error(self):
        # 2026-12-23: missing TB was "skipped", which terminated
        # the gate as static_pass with failure_class None and a
        # repair prompt that forbade writing the TB.
        from gen import pipeline as gen_pipeline
        self.tb.unlink()
        stage = gen_pipeline._tb_compile_stage(
            self.root, self.spec, 10.0)
        self.assertEqual(stage.status, "fail")
        ev = stage.data["evidence"]
        self.assertEqual(ev["type"], "tb_missing")
        self.assertEqual(ev["expected"],
                         "gen/counter_v1/tb/counter_tb.sv")
        self.assertNotIn(str(self.root), stage.detail)
        self.assertTrue(any(p.endswith("rtl/counter.sv")
                            for p in ev["present"]))
        self.tb.write_text("module counter_tb; endmodule\n")
        with mock.patch.object(gen_pipeline.shutil, "which",
                               return_value=None):
            stage = gen_pipeline._tb_compile_stage(
                self.root, self.spec, 10.0)
        self.assertEqual(stage.status, "error")
        self.assertIn("not available", stage.detail)

    @unittest.skipUnless(shutil.which("iverilog"),
                         "iverilog required for real TB compile")
    def test_fixture_tb_compiles_for_real(self):
        from gen import pipeline as gen_pipeline
        stage = gen_pipeline._tb_compile_stage(
            self.root, self.spec, 30.0)
        self.assertEqual(stage.status, "pass", stage.detail)


class TbConstructBlacklistTest(unittest.TestCase):
    """Scan blacklist: Icarus-12-rejected TB constructs are
    deterministic evidence with alternatives; comments/strings
    and ordinary function returns must not trip it."""

    def hits(self, text):
        from gen.pipeline import (_strip_comments_and_strings,
                                  _tb_construct_hits)
        code, _ = _strip_comments_and_strings(text)
        return _tb_construct_hits(code, "m_tb.sv")

    def test_each_construct_flagged_with_alternative(self):
        text = (
            "module m_tb;\n"
            "  assert property (@(posedge clk) a);\n"
            "  typedef struct { int x; } item_t;\n"
            "  item_t q [$][$];\n"
            "  logic [7:0] mem [4] = '{default: 8'd0};\n"
            "  m_sva u_sva (.*);\n"
            "  task automatic expect(input int v);\n"
            "    if (v) return;\n"
            "    while (1) begin break; end\n"
            "  endtask\nendmodule\n")
        constructs = {h["construct"] for h in self.hits(text)}
        self.assertEqual(constructs, {
            "concurrent_assertion", "struct_type", "nested_queue",
            "array_default_init", "sva_instantiation",
            "reserved_identifier", "task_return", "break"})
        for hit in self.hits(text):
            self.assertTrue(hit["alternative"])
            self.assertGreaterEqual(hit["line"], 1)

    def test_no_false_positives(self):
        text = (
            "// assert property struct queue break return expect\n"
            "module m_tb;\n"
            "  function automatic logic [7:0] next_val"
            "(input logic [7:0] v);\n"
            "    return v + 8'd1;\n"
            "  endfunction\n"
            "  logic [7:0] ref_mem [$];\n"
            "  initial $error(\"break return struct\");\n"
            "endmodule\n")
        self.assertEqual(self.hits(text), [])

    def test_scan_stage_carries_blacklist_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(Path(tmp))
            tb = root / "gen" / "counter_v1" / "tb" / "counter_tb.sv"
            tb.write_text(tb.read_text().replace(
                "endmodule",
                "  counter_sva u_sva (.*);\nendmodule"))
            out = gen_gate(root, "counter_v1")
            scan = [s for s in out["stages"]
                    if s["stage"] == "scan"][0]
            self.assertEqual(scan["status"], "fail", out)
            hits = scan["data"]["evidence"]["hits"]
            self.assertEqual(hits[0]["construct"],
                             "sva_instantiation")
            self.assertEqual(
                out["classification"]["primary"]["failure_class"],
                "scan:denied_construct")

    def test_generation_rules_declare_tb_subset(self):
        from gen import generation_rules
        from gen.pipeline import load_spec as ls
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(Path(tmp))
            text = generation_rules(ls(root, "counter_v1"))
        self.assertIn("Icarus Verilog 12", text)
        self.assertIn("must not instantiate the SVA", text)
        self.assertIn("reserved words", text)
