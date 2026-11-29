"""Guards for model auto-TB compile failures and messy patch formats.

Uses exact live model outputs saved under tests/fixtures/opensim/. Does not
call the DashScope API. Does not write data/memory/verif_memory.jsonl.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from opensim.autotb import (  # noqa: E402
    autotb_prompt,
    generate_and_smoke,
    parse_dut,
    render_template,
    run_autotb,
)
from opensim.closed_loop import seed_compare_bug  # noqa: E402
from opensim.patchutil import apply_model_patch  # noqa: E402
from opensim.paths import dut_path  # noqa: E402
from opensim.run import require_verilator, run_test  # noqa: E402
from opensim.tbnormalize import normalize_bfm_include  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "opensim"
DEFAULT_MEMORY = ROOT / "data" / "memory" / "verif_memory.jsonl"
DEFAULT_MTIME = DEFAULT_MEMORY.stat().st_mtime if DEFAULT_MEMORY.is_file() else None
GOLDEN = dut_path(ROOT)


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _seeded_work(td: str) -> tuple[Path, Path]:
    work = Path(td)
    target = work / "i2c_lite_target.sv"
    seed_compare_bug(GOLDEN, target)
    return work, target


def _assert_fixed(target: Path) -> None:
    text = target.read_text(encoding="utf-8")
    if "addr_match  = (shreg[7:1] == expect_addr);" not in text:
        raise AssertionError("seeded != compare was not flipped to ==")
    if "addr_match  = (shreg[7:1] != expect_addr);" in text:
        raise AssertionError("buggy != compare is still present")


class TestAutoTbGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        require_verilator()
        cls.default_mtime = DEFAULT_MTIME

    @classmethod
    def tearDownClass(cls) -> None:
        if DEFAULT_MEMORY.is_file() and cls.default_mtime is not None:
            if DEFAULT_MEMORY.stat().st_mtime != cls.default_mtime:
                raise AssertionError("data/memory/verif_memory.jsonl was modified")

    def test_prompt_has_skeleton_and_omits_seed_hook(self) -> None:
        prompt = autotb_prompt(parse_dut(GOLDEN))
        self.assertIn("module tb_generated_smoke", prompt)
        self.assertIn('`include "i2c_lite_bfm.svh"', prompt)
        self.assertIn("apply_reset", prompt)
        self.assertIn("i2c_sample_ack", prompt)
        self.assertIn("declare clk, rst_n", prompt)
        self.assertNotIn("SEED_BUG", prompt)
        self.assertIn("AFTER declarations", prompt)
        self.assertIn("Do not invent ports", prompt)

    def test_live_failing_tbs_normalize_compile_and_pass(self) -> None:
        """Exact live TBs that failed with 'Can't find definition of variable: clk'."""
        for name in (
            "autotb_live_opensim_loop.sv",
            "autotb_live_opensim_loop_clean.sv",
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory(prefix="autotb-live-") as td:
                raw = _fixture(name)
                self.assertIn('`include "i2c_lite_bfm.svh"', raw.split("module")[0])
                run = run_autotb(
                    dut=GOLDEN,
                    out_dir=Path(td) / "out",
                    work_dir=Path(td) / "work",
                    root=ROOT,
                    model_reply=raw,
                    allow_llm_repair=False,
                )
                self.assertEqual(run.method, "llm-normalized", run.normalize_reason)
                self.assertIsNotNone(run.sim)
                self.assertTrue(run.sim.passed, run.sim.log_text if run.sim else "no sim")
                self.assertIn("[OPENSIM] PASS test_generated_smoke", run.sim.log_text)
                # Not silently counted as a template success.
                self.assertNotIn("template", run.method)
                self.assertNotIn("fallback", run.method)
                used = run.path.read_text(encoding="utf-8")
                inc = used.index('`include "i2c_lite_bfm.svh"')
                self.assertLess(used.index("module "), inc)
                self.assertIn("clk", used[:inc])

    def test_well_structured_model_tb_used_as_is(self) -> None:
        well = render_template(parse_dut(GOLDEN))
        norm = normalize_bfm_include(well)
        self.assertFalse(norm.changed, norm.reason)
        with tempfile.TemporaryDirectory(prefix="autotb-well-") as td:
            run = run_autotb(
                dut=GOLDEN,
                out_dir=Path(td) / "out",
                work_dir=Path(td) / "work",
                root=ROOT,
                model_reply=well,
                allow_llm_repair=False,
            )
            self.assertEqual(run.method, "llm")
            self.assertNotIn("template", run.method)
            self.assertIsNotNone(run.sim)
            self.assertTrue(run.sim.passed, run.sim.log_text if run.sim else "no sim")
            # Do not overwrite a good model TB with the template text wrapper comments only
            # if they already match; the used file should still be the model TB.
            self.assertEqual(
                run.path.read_text(encoding="utf-8").strip(),
                well.strip(),
            )

    def test_compile_error_repair_retry_is_not_a_template_success(self) -> None:
        # A TB with declarations and include in the right order, but a typo that
        # normalize cannot fix. The injected repair is a valid well-structured TB.
        broken = (
            "`timescale 1ns/1ps\n"
            "module tb_generated_smoke;\n"
            "  logic clk, rst_n, scl_i, sda_i, sda_oe, stretch_o;\n"
            "  logic timeout_o, busy_o, ack_ok_o, acked;\n"
            "  logic [7:0] last_byte_o;\n"
            "  i2c_lite_target dut (\n"
            "    .clk(clk), .rst_n(rst_n), .scl_i(scl_i), .sda_i(sda_i),\n"
            "    .sda_oe(sda_oe), .stretch_o(stretch_o), .timeout_o(timeout_o),\n"
            "    .busy_o(busy_o), .last_byte_o(last_byte_o), .ack_ok_o(ack_ok_o)\n"
            "  );\n"
            "  initial clk = 1'b0;\n"
            "  always #5 clk = ~clk;\n"
            "  `include \"i2c_lite_bfm.svh\"\n"
            "  initial begin\n"
            "    $dumpfile(\"trace.vcd\");\n"
            "    $dumpvars(0, tb_generated_smoke);\n"
            "    apply_reset();\n"
            "    i2c_start();\n"
            "    i2c_write_byte(addr_byte(7'h42, 1'b0));\n"
            "    i2c_sample_ack(acked);\n"
            "    if (!acked) $display(\"[OPENSIM] FAIL test_generated_smoke\");\n"
            "    else $display(\"[OPENSIM] PASS test_generated_smoke\");\n"
            "    $finish;\n"
            "  end\n"
            "endmdoule\n"  # typo: compile error
        )
        repair = render_template(parse_dut(GOLDEN))
        with tempfile.TemporaryDirectory(prefix="autotb-repair-") as td:
            run = run_autotb(
                dut=GOLDEN,
                out_dir=Path(td) / "out",
                work_dir=Path(td) / "work",
                root=ROOT,
                model_reply=broken,
                repair_reply=repair,
                allow_llm_repair=True,
            )
            self.assertEqual(run.method, "llm-repaired", run.method)
            self.assertNotIn("template", run.method)
            self.assertIsNotNone(run.sim)
            self.assertTrue(run.sim.passed, run.sim.log_text if run.sim else "no sim")
            self.assertIsNotNone(run.repair_prompt)
            self.assertIn("failed to compile", run.repair_prompt.lower())

    def test_generate_and_smoke_template_path_unchanged(self) -> None:
        with tempfile.TemporaryDirectory(prefix="autotb-tpl-") as td:
            sim, method, path = generate_and_smoke(
                dut=GOLDEN,
                out_dir=Path(td) / "out",
                use_llm=False,
                work_dir=Path(td) / "work",
                root=ROOT,
            )
            self.assertEqual(method, "template")
            self.assertTrue(sim.passed, sim.log_text)


class TestPatchGuards(unittest.TestCase):
    def _apply(self, reply: str) -> Path:
        self._td = tempfile.TemporaryDirectory(prefix="patch-guard-")
        self.addCleanup(self._td.cleanup)
        work, target = _seeded_work(self._td.name)
        result = apply_model_patch(reply, work_dir=work, target=target)
        self.assertTrue(result.applied, result.reason)
        self.assertIn(result.method, {"search-replace", "unified-diff", "full-file"})
        _assert_fixed(target)
        # Golden DUT is not this work copy.
        golden = GOLDEN.read_text(encoding="utf-8")
        self.assertIn("addr_match  = (shreg[7:1] == expect_addr);", golden)
        return target

    def test_exact_live_rejected_replies_apply(self) -> None:
        for name in (
            "patch_live_opensim_loop.txt",
            "patch_live_opensim_loop_clean_attempt1.txt",
            "patch_live_opensim_loop_clean.txt",
        ):
            with self.subTest(name=name):
                self._apply(_fixture(name))

    def test_four_dashes_and_extra_markdown(self) -> None:
        reply = (
            "Here is a minimal fix, please apply it carefully.\n\n"
            "```text\nnot a patch, just notes\n```\n\n"
            "---- SEARCH ----\n"
            "        addr_match  = (shreg[7:1] != expect_addr);\n"
            "---- REPLACE ----\n"
            "        addr_match  = (shreg[7:1] == expect_addr);\n"
            "---- END ----\n"
        )
        self._apply(reply)

    def test_fenced_search_with_extra_language_tags(self) -> None:
        reply = (
            "```search sv\n"
            "        addr_match  = (shreg[7:1] != expect_addr);\n"
            "```\n"
            "```replace systemverilog\n"
            "        addr_match  = (shreg[7:1] == expect_addr);\n"
            "```\n"
        )
        self._apply(reply)

    def test_wrong_fence_names_and_prose_labels(self) -> None:
        reply = (
            "Search:\n"
            "```sv\n"
            "        addr_match  = (shreg[7:1] != expect_addr);\n"
            "```\n"
            "Replace:\n"
            "```sv\n"
            "        addr_match  = (shreg[7:1] == expect_addr);\n"
            "```\n"
        )
        self._apply(reply)
        reply2 = (
            "```search-block\n"
            "        addr_match  = (shreg[7:1] != expect_addr);\n"
            "```\n"
            "```replace-block\n"
            "        addr_match  = (shreg[7:1] == expect_addr);\n"
            "```\n"
        )
        self._apply(reply2)

    def test_begin_end_patch_and_unified_diff_fence(self) -> None:
        begin = (
            "BEGIN PATCH\n"
            "--- SEARCH\n"
            "        addr_match  = (shreg[7:1] != expect_addr);\n"
            "--- REPLACE\n"
            "        addr_match  = (shreg[7:1] == expect_addr);\n"
            "END PATCH\n"
        )
        self._apply(begin)
        diff = (
            "I would change the compare as follows:\n\n"
            "```diff\n"
            "--- a/i2c_lite_target.sv\n"
            "+++ b/i2c_lite_target.sv\n"
            "@@ -63,1 +63,1 @@\n"
            "-        addr_match  = (shreg[7:1] != expect_addr);\n"
            "+        addr_match  = (shreg[7:1] == expect_addr);\n"
            "```\n"
        )
        self._apply(diff)

    def test_star_begin_patch_hunk(self) -> None:
        reply = (
            "*** Begin Patch\n"
            "*** Update File: i2c_lite_target.sv\n"
            "@@\n"
            "         expect_addr = SEED_BUG_INVERT_ADDR ? ~ADDR : ADDR;\n"
            "-        addr_match  = (shreg[7:1] != expect_addr);\n"
            "+        addr_match  = (shreg[7:1] == expect_addr);\n"
            "     end\n"
            "*** End Patch\n"
        )
        self._apply(reply)

    def test_whitespace_flexible_and_multiple_candidates(self) -> None:
        # First candidate does not match; second one does (with messy whitespace).
        reply = (
            "```search\n"
            "        addr_match  = (shreg[7:1] != 8'h00);\n"
            "```\n"
            "```replace\n"
            "        addr_match  = (shreg[7:1] == 8'h00);\n"
            "```\n\n"
            "```search\n"
            "addr_match=(shreg[7:1]  !=   expect_addr);\n"
            "```\n"
            "```replace\n"
            "        addr_match  = (shreg[7:1] == expect_addr);\n"
            "```\n"
        )
        self._apply(reply)

    def test_negative_non_matching_and_destructive_and_escape(self) -> None:
        with tempfile.TemporaryDirectory(prefix="patch-neg-") as td:
            work, target = _seeded_work(td)
            before = target.read_text(encoding="utf-8")
            miss = apply_model_patch(
                "```search\nthis string is not in the DUT at all\n```\n"
                "```replace\nmodule gone;\n```\n",
                work_dir=work,
                target=target,
            )
            self.assertFalse(miss.applied)
            self.assertEqual(target.read_text(encoding="utf-8"), before)

            # Would delete the module if applied as a unique (too broad) replace
            # of almost the whole file — refuse if module disappears.
            destructive = apply_model_patch(
                "--- SEARCH\n"
                + before.rstrip("\n")
                + "\n--- REPLACE\n// wiped\n",
                work_dir=work,
                target=target,
            )
            self.assertFalse(destructive.applied)
            self.assertIn("destructive", destructive.reason)
            self.assertEqual(target.read_text(encoding="utf-8"), before)

            outside = Path(td).resolve().parent / "opensim-escape-dut.sv"
            try:
                escaped = apply_model_patch(
                    "```search\n        addr_match  = (shreg[7:1] != expect_addr);\n```\n"
                    "```replace\n        addr_match  = (shreg[7:1] == expect_addr);\n```\n",
                    work_dir=work,
                    target=outside,
                )
                self.assertFalse(escaped.applied)
                self.assertIn("work copy", escaped.reason)
                self.assertFalse(outside.exists())
            finally:
                if outside.exists():
                    outside.unlink()

            # Golden unchanged throughout.
            self.assertIn(
                "addr_match  = (shreg[7:1] == expect_addr);",
                GOLDEN.read_text(encoding="utf-8"),
            )


if __name__ == "__main__":
    unittest.main()
