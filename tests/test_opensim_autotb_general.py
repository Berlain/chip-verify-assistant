"""Generality and extra stability tests for the auto-TB mechanism.

No DashScope API required. Does not write data/memory/verif_memory.jsonl.
Does not replace the I2C golden suite.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from opensim.autotb import (  # noqa: E402
    autotb_prompt,
    generate_and_smoke,
    infer_clock_name,
    infer_reset_name,
    parse_dut,
    profile_for,
    render_template,
    run_autotb,
)
from opensim.paths import dut_path  # noqa: E402
from opensim.run import require_verilator  # noqa: E402
from opensim.tbnormalize import (  # noqa: E402
    default_header_dirs,
    normalize_includes,
    required_identifiers_for_header,
)

FIXTURES = ROOT / "tests" / "fixtures" / "opensim"
I2C_DUT = dut_path(ROOT)
BYTE_REG_DUT = ROOT / "sim" / "rtl" / "byte_reg.sv"
DEFAULT_MEMORY = ROOT / "data" / "memory" / "verif_memory.jsonl"
DEFAULT_MTIME = DEFAULT_MEMORY.stat().st_mtime if DEFAULT_MEMORY.is_file() else None


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class TestHeaderContracts(unittest.TestCase):
    def test_i2c_header_uses_assumes_comment(self) -> None:
        text = (ROOT / "sim" / "tb" / "i2c_lite_bfm.svh").read_text(encoding="utf-8")
        required, source = required_identifiers_for_header(text)
        self.assertEqual(source, "assumes-comment")
        self.assertEqual(
            required,
            ("clk", "rst_n", "scl_i", "sda_i", "sda_oe", "stretch_o"),
        )

    def test_byte_reg_header_uses_clk_i_not_clk(self) -> None:
        text = (ROOT / "sim" / "tb" / "byte_reg_bfm.svh").read_text(encoding="utf-8")
        required, source = required_identifiers_for_header(text)
        self.assertEqual(source, "assumes-comment")
        self.assertEqual(required, ("clk_i", "rst_ni", "we_i", "wdata_i", "rdata_o"))
        self.assertNotIn("clk", required)
        self.assertNotIn("rst_n", required)

    def test_infers_pclk_presetn_without_assumes_comment(self) -> None:
        text = _fixture("apb_like_bfm.svh")
        required, source = required_identifiers_for_header(text)
        self.assertEqual(source, "inferred")
        self.assertEqual(required, ("pclk", "presetn"))


class TestIncludeVariants(unittest.TestCase):
    def test_include_before_only_some_declarations(self) -> None:
        well = render_template(parse_dut(I2C_DUT))
        # Move the include to sit after `logic clk` only.
        lines = well.splitlines()
        include = '  `include "i2c_lite_bfm.svh"'
        lines = [ln for ln in lines if "i2c_lite_bfm.svh" not in ln]
        out: list[str] = []
        inserted = False
        for ln in lines:
            out.append(ln)
            if (not inserted) and ln.strip() == "logic clk;":
                out.append(include)
                inserted = True
        self.assertTrue(inserted)
        premature = "\n".join(out) + "\n"
        result = normalize_includes(premature, header_dirs=default_header_dirs(ROOT))
        self.assertTrue(result.changed, result.reason)
        inc = result.text.index('`include "i2c_lite_bfm.svh"')
        self.assertLess(result.text.index("logic rst_n"), inc)
        self.assertLess(result.text.index("logic sda_oe"), inc)
        self.assertEqual(result.text.count('`include "i2c_lite_bfm.svh"'), 1)

    def test_duplicate_includes_are_collapsed_after_decls(self) -> None:
        well = render_template(parse_dut(I2C_DUT))
        well = well.replace(
            '  `include "i2c_lite_bfm.svh"',
            '  `include "i2c_lite_bfm.svh"\n  `include "i2c_lite_bfm.svh"',
            1,
        )
        result = normalize_includes(well, header_dirs=default_header_dirs(ROOT))
        self.assertTrue(result.changed, result.reason)
        self.assertEqual(result.text.count('`include "i2c_lite_bfm.svh"'), 1)
        inc = result.text.index('`include "i2c_lite_bfm.svh"')
        self.assertLess(result.text.index("logic clk"), inc)
        self.assertIn("collapsed duplicate", result.reason)

    def test_no_include_is_not_rewritten(self) -> None:
        text = _fixture("autotb_byte_reg_no_include.sv")
        result = normalize_includes(text, header_dirs=default_header_dirs(ROOT))
        self.assertFalse(result.changed, result.reason)
        self.assertNotIn("i2c_lite_bfm.svh", result.text)
        self.assertNotIn("`include", result.text)


class TestAutoTbGeneral(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        require_verilator()
        cls.default_mtime = DEFAULT_MTIME

    @classmethod
    def tearDownClass(cls) -> None:
        if DEFAULT_MEMORY.is_file() and cls.default_mtime is not None:
            if DEFAULT_MEMORY.stat().st_mtime != cls.default_mtime:
                raise AssertionError("data/memory/verif_memory.jsonl was modified")

    def test_parse_dut_keeps_widths_and_profiles(self) -> None:
        i2c = parse_dut(I2C_DUT)
        self.assertEqual(i2c.name, "i2c_lite_target")
        self.assertEqual(profile_for(i2c), "i2c_lite")
        self.assertEqual(i2c.port_widths.get("last_byte_o"), "[7:0]")
        self.assertEqual(infer_clock_name(i2c), "clk")
        self.assertEqual(infer_reset_name(i2c), "rst_n")
        br = parse_dut(BYTE_REG_DUT)
        self.assertEqual(br.name, "byte_reg")
        self.assertEqual(profile_for(br), "byte_reg")
        self.assertEqual(br.port_widths.get("wdata_i"), "[7:0]")
        self.assertEqual(br.port_widths.get("rdata_o"), "[7:0]")
        self.assertEqual(infer_clock_name(br), "clk_i")
        self.assertEqual(infer_reset_name(br), "rst_ni")

    def test_prompts_are_profile_specific(self) -> None:
        i2c_p = autotb_prompt(parse_dut(I2C_DUT), ROOT)
        self.assertIn("declare clk, rst_n", i2c_p)
        self.assertIn("i2c_lite_bfm.svh", i2c_p)
        self.assertIn("i2c_sample_ack", i2c_p)
        self.assertNotIn("SEED_BUG", i2c_p)
        self.assertNotIn("byte_reg_bfm.svh", i2c_p)
        br_p = autotb_prompt(parse_dut(BYTE_REG_DUT), ROOT)
        self.assertIn("declare clk_i, rst_ni", br_p)
        self.assertIn("byte_reg_bfm.svh", br_p)
        self.assertIn("write_byte", br_p)
        self.assertNotIn("i2c_lite_bfm.svh", br_p)
        self.assertNotIn("i2c_start", br_p)
        self.assertNotIn("SEED_BUG", br_p)

    def test_live_i2c_tbs_still_normalize_compile_and_pass(self) -> None:
        for name in (
            "autotb_live_opensim_loop.sv",
            "autotb_live_opensim_loop_clean.sv",
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory(prefix="gen-i2c-") as td:
                run = run_autotb(
                    dut=I2C_DUT,
                    out_dir=Path(td) / "out",
                    work_dir=Path(td) / "work",
                    root=ROOT,
                    model_reply=_fixture(name),
                    allow_llm_repair=False,
                )
                self.assertEqual(run.method, "llm-normalized", run.normalize_reason)
                self.assertEqual(run.profile, "i2c_lite")
                self.assertIsNotNone(run.sim)
                self.assertTrue(run.sim.passed, run.sim.log_text if run.sim else "no sim")
                self.assertNotIn("template", run.method)
                self.assertNotIn("fallback", run.method)

    def test_well_structured_i2c_tb_used_as_is(self) -> None:
        well = render_template(parse_dut(I2C_DUT))
        with tempfile.TemporaryDirectory(prefix="gen-well-") as td:
            run = run_autotb(
                dut=I2C_DUT,
                out_dir=Path(td) / "out",
                work_dir=Path(td) / "work",
                root=ROOT,
                model_reply=well,
                allow_llm_repair=False,
            )
            self.assertEqual(run.method, "llm")
            self.assertTrue(run.sim and run.sim.passed, run.sim.log_text if run.sim else "no sim")
            self.assertEqual(run.path.read_text(encoding="utf-8").strip(), well.strip())

    def test_byte_reg_template_compiles_and_passes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gen-br-tpl-") as td:
            sim, method, path = generate_and_smoke(
                dut=BYTE_REG_DUT,
                out_dir=Path(td) / "out",
                use_llm=False,
                work_dir=Path(td) / "work",
                root=ROOT,
            )
            self.assertEqual(method, "template")
            self.assertTrue(sim.passed, sim.log_text)
            used = path.read_text(encoding="utf-8")
            self.assertIn("byte_reg_bfm.svh", used)
            self.assertIn("clk_i", used)
            self.assertNotIn("i2c_start", used)
            self.assertNotIn("i2c_lite_bfm.svh", used)

    def test_byte_reg_premature_include_normalizes_compiles_and_passes(self) -> None:
        raw = _fixture("autotb_byte_reg_include_before_module.sv")
        self.assertIn('`include "byte_reg_bfm.svh"', raw.split("module")[0])
        with tempfile.TemporaryDirectory(prefix="gen-br-prem-") as td:
            run = run_autotb(
                dut=BYTE_REG_DUT,
                out_dir=Path(td) / "out",
                work_dir=Path(td) / "work",
                root=ROOT,
                model_reply=raw,
                allow_llm_repair=False,
            )
            self.assertEqual(run.method, "llm-normalized", run.normalize_reason)
            self.assertEqual(run.profile, "byte_reg")
            self.assertTrue(run.sim and run.sim.passed, run.sim.log_text if run.sim else "no sim")
            self.assertNotIn("template", run.method)
            used = run.path.read_text(encoding="utf-8")
            inc = used.index('`include "byte_reg_bfm.svh"')
            self.assertLess(used.index("module "), inc)
            self.assertIn("clk_i", used[:inc])
            self.assertNotIn("i2c_lite_bfm.svh", used)

    def test_no_bfm_include_compiles_and_is_not_rewritten_to_i2c(self) -> None:
        raw = _fixture("autotb_byte_reg_no_include.sv")
        with tempfile.TemporaryDirectory(prefix="gen-br-none-") as td:
            run = run_autotb(
                dut=BYTE_REG_DUT,
                out_dir=Path(td) / "out",
                work_dir=Path(td) / "work",
                root=ROOT,
                model_reply=raw,
                allow_llm_repair=False,
            )
            self.assertEqual(run.method, "llm", run.normalize_reason)
            self.assertTrue(run.sim and run.sim.passed, run.sim.log_text if run.sim else "no sim")
            used = run.path.read_text(encoding="utf-8")
            self.assertNotIn("`include", used)
            self.assertNotIn("i2c_lite", used)
            self.assertNotIn("i2c_start", used)
            self.assertIn("clk_i", used)

    def test_template_fallback_is_recorded_as_fallback_for_both_duts(self) -> None:
        broken = (
            "`timescale 1ns/1ps\n"
            "module tb_generated_smoke;\n"
            "  initial begin\n"
            '    $display("[OPENSIM] FAIL test_generated_smoke");\n'
            "  end\n"
            "endmdoule\n"
        )
        cases = [
            (I2C_DUT, "i2c_lite_bfm.svh", "i2c_start"),
            (BYTE_REG_DUT, "byte_reg_bfm.svh", "write_byte"),
        ]
        for dut, header, stim in cases:
            with self.subTest(dut=str(dut.name)), tempfile.TemporaryDirectory(prefix="gen-fb-") as td:
                run = run_autotb(
                    dut=dut,
                    out_dir=Path(td) / "out",
                    work_dir=Path(td) / "work",
                    root=ROOT,
                    model_reply=broken,
                    allow_llm_repair=False,
                )
                self.assertEqual(run.method, "llm-compile-fail-fallback-template")
                self.assertNotEqual(run.method, "llm")
                self.assertNotIn("llm-normalized", run.method)
                self.assertTrue(run.sim and run.sim.passed, run.sim.log_text if run.sim else "no sim")
                used = run.path.read_text(encoding="utf-8")
                self.assertIn(header, used)
                self.assertIn(stim, used)
                if dut == BYTE_REG_DUT:
                    self.assertNotIn("i2c_lite_bfm.svh", used)


if __name__ == "__main__":
    unittest.main()
