"""Closed-loop helpers and deterministic closed-loop path (no DashScope required)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ingest.memory import reject_waveform  # noqa: E402
from opensim.closed_loop import run_closed_loop, scripted_compare_repair, seed_compare_bug  # noqa: E402
from opensim.failpack import pack_failure_context  # noqa: E402
from opensim.llm import DEFAULT_MODEL, redact, resolve_model  # noqa: E402
from opensim.patchutil import apply_model_patch  # noqa: E402
from opensim.paths import dut_path  # noqa: E402
from opensim.run import run_test  # noqa: E402

DEFAULT_MEMORY = ROOT / "data" / "memory" / "verif_memory.jsonl"
DEFAULT_MTIME = DEFAULT_MEMORY.stat().st_mtime if DEFAULT_MEMORY.is_file() else None


def _assert_no_key_leak(*texts: str) -> None:
    key = (os.environ.get("DASHSCOPE_API_KEY") or "").strip()
    for text in texts:
        if key and key in (text or ""):
            raise AssertionError("API key leaked in text")


class TestModelDefaults(unittest.TestCase):
    def test_default_model_is_qwen38_27b(self) -> None:
        """Frozen historical DashScope stand-in. Not the offline target (qwen4-35b-A3B)."""
        self.assertEqual(DEFAULT_MODEL, "qwen3.8-27b")
        # resolve_model uses env override; do not assume DASHSCOPE_MODEL is unset.
        saved = os.environ.get("DASHSCOPE_MODEL")
        try:
            os.environ.pop("DASHSCOPE_MODEL", None)
            self.assertEqual(resolve_model(), "qwen3.8-27b")
            os.environ["DASHSCOPE_MODEL"] = "other-model"
            self.assertEqual(resolve_model(), "other-model")
            self.assertEqual(resolve_model("explicit"), "explicit")
        finally:
            if saved is None:
                os.environ.pop("DASHSCOPE_MODEL", None)
            else:
                os.environ["DASHSCOPE_MODEL"] = saved

    def test_redact_strips_key_and_bearer(self) -> None:
        saved = os.environ.get("DASHSCOPE_API_KEY")
        try:
            os.environ["DASHSCOPE_API_KEY"] = "secret-test-token-xyz"
            self.assertEqual(redact("token secret-test-token-xyz here"), "token ***REDACTED*** here")
            self.assertIn("***REDACTED***", redact("Authorization: Bearer secret-test-token-xyz"))
            self.assertNotIn("secret-test-token-xyz", redact("Authorization: Bearer secret-test-token-xyz"))
        finally:
            if saved is None:
                os.environ.pop("DASHSCOPE_API_KEY", None)
            else:
                os.environ["DASHSCOPE_API_KEY"] = saved


class TestPatchAndPack(unittest.TestCase):
    def test_seed_and_scripted_compare_repair(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "i2c_lite_target.sv"
            seed_compare_bug(dut_path(ROOT), dest)
            text = dest.read_text(encoding="utf-8")
            self.assertIn("!= expect_addr", text)
            self.assertNotIn("== expect_addr", text)
            self.assertTrue(scripted_compare_repair(dest))
            self.assertIn("== expect_addr", dest.read_text(encoding="utf-8"))

    def test_search_replace_and_diff_apply_only_in_work_copy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            target = work / "i2c_lite_target.sv"
            seed_compare_bug(dut_path(ROOT), target)
            reply = (
                "```\n"
                "<<<<<<< SEARCH\n"
                "addr_match  = (shreg[7:1] != expect_addr);\n"
                "=======\n"
                "addr_match  = (shreg[7:1] == expect_addr);\n"
                ">>>>>>> REPLACE\n"
                "```\n"
            )
            result = apply_model_patch(reply, work_dir=work, target=target)
            self.assertTrue(result.applied, result.reason)
            self.assertEqual(result.method, "search-replace")
            self.assertIn("== expect_addr", target.read_text(encoding="utf-8"))

            # Escape attempt: path outside work_dir must be refused.
            outside = Path(td).resolve().parent / "escape.sv"
            try:
                bad = apply_model_patch(
                    "module i2c_lite_target; endmodule\n",
                    work_dir=work,
                    target=outside,
                )
                self.assertFalse(bad.applied)
            finally:
                if outside.exists():
                    outside.unlink()

    def test_live_search_replace_dashes_format(self) -> None:
        """The live qwen3.8-27b reply used --- SEARCH / --- REPLACE, not a unified diff."""
        reply = (
            "``` \n"
            "--- SEARCH\n"
            "    always_comb begin\n"
            "        expect_addr = SEED_BUG_INVERT_ADDR ? ~ADDR : ADDR;\n"
            "        addr_match  = (shreg[7:1] != expect_addr);\n"
            "    end\n"
            "--- REPLACE\n"
            "    always_comb begin\n"
            "        expect_addr = SEED_BUG_INVERT_ADDR ? ~ADDR : ADDR;\n"
            "        addr_match  = (shreg[7:1] == expect_addr);\n"
            "    end\n"
            "```\n"
        )
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            target = work / "i2c_lite_target.sv"
            seed_compare_bug(dut_path(ROOT), target)
            result = apply_model_patch(reply, work_dir=work, target=target)
            self.assertTrue(result.applied, result.reason)
            self.assertEqual(result.method, "search-replace")
            self.assertIn("== expect_addr", target.read_text(encoding="utf-8"))
            self.assertNotIn("!= expect_addr", target.read_text(encoding="utf-8"))

    def test_live_fenced_search_replace_blocks(self) -> None:
        """Clean-run qwen3.8-27b reply used fenced ```search / ```replace blocks."""
        reply = (
            "The address-match predicate is inverted: it currently treats a "
            "non-matching address as a match. Flip `!=` to `==`.\n"
            "\n"
            "```search\n"
            "    always_comb begin\n"
            "        expect_addr = SEED_BUG_INVERT_ADDR ? ~ADDR : ADDR;\n"
            "        addr_match  = (shreg[7:1] != expect_addr);\n"
            "    end\n"
            "```\n"
            "\n"
            "```replace\n"
            "    always_comb begin\n"
            "        expect_addr = SEED_BUG_INVERT_ADDR ? ~ADDR : ADDR;\n"
            "        addr_match  = (shreg[7:1] == expect_addr);\n"
            "    end\n"
            "```\n"
        )
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            target = work / "i2c_lite_target.sv"
            seed_compare_bug(dut_path(ROOT), target)
            result = apply_model_patch(reply, work_dir=work, target=target)
            self.assertTrue(result.applied, result.reason)
            self.assertEqual(result.method, "search-replace")
            self.assertIn("== expect_addr", target.read_text(encoding="utf-8"))
            self.assertNotIn("!= expect_addr", target.read_text(encoding="utf-8"))

    def test_pack_failure_has_citations_and_excludes_vcd(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            seeded = seed_compare_bug(dut_path(ROOT), work / "i2c_lite_target.sv")
            result = run_test(
                "test_addr_ack",
                dut=seeded,
                work_dir=work / "run",
                root=ROOT,
                trace=True,
                extract_wave=True,
            )
            self.assertFalse(result.passed, result.log_text)
            self.assertIsNotNone(result.vcd_path)
            packed, text = pack_failure_context(
                results=[result],
                dut=seeded,
                root=ROOT,
                input_budget=32000,
                retrieved_budget=20000,
            )
            self.assertEqual(packed.input_budget, 32000)
            self.assertEqual(packed.retrieved_budget, 20000)
            self.assertLessEqual(packed.packed_tokens, 20000)
            self.assertTrue(packed.items)
            for item in packed.items:
                self.assertRegex(item.citation, r":\d+-\d+")
            self.assertTrue(any("sim.log" in (it.citation or "") or it.source_type == "log" for it in packed.items))
            self.assertTrue(any(it.source_type == "rtl" for it in packed.items))
            # Wave text may be packed; the raw VCD body must not.
            vcd_bytes = result.vcd_path.read_bytes()
            # The extract path can be mentioned, but not the binary/raw dumpvars body dumped in.
            self.assertNotIn("$dumpvars", text)
            self.assertNotIn(vcd_bytes[:40].decode("latin-1"), text)
            self.assertIn("raw waveforms are not included", text.lower())
            with self.assertRaises(ValueError):
                reject_waveform(result.vcd_path)
            if DEFAULT_MEMORY.is_file() and DEFAULT_MTIME is not None:
                self.assertEqual(DEFAULT_MEMORY.stat().st_mtime, DEFAULT_MTIME)


class TestClosedLoopDeterministic(unittest.TestCase):
    def test_no_llm_reports_fail_then_still_fail_and_pack(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            artifacts = Path(td) / "artifacts"
            report = run_closed_loop(
                use_llm=False,
                fallback_scripted=False,
                artifacts_dir=artifacts,
                work_dir=Path(td) / "work",
                tests=["test_addr_ack"],
                root=ROOT,
                seed=True,
            )
            _assert_no_key_leak(report.summary_text())
            if report.summary_path:
                _assert_no_key_leak(report.summary_path.read_text(encoding="utf-8"))
            self.assertFalse(report.llm_invoked)
            self.assertEqual(report.stage("autotb").status, "pass")
            self.assertEqual(report.stage("regress_before").status, "fail")
            self.assertEqual(report.stage("pack").status, "pass")
            pack_text = (artifacts / "03_pack.txt").read_text(encoding="utf-8")
            self.assertRegex(pack_text, r":\d+-\d+")
            self.assertIn("citation:", pack_text.lower())
            self.assertEqual(report.stage("model_patch").status, "skipped")
            self.assertEqual(report.stage("regress_after").status, "fail")
            self.assertIs(report.fail_then_pass, False)
            meta = json.loads((artifacts / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["outcome"], "fail-then-still-fail")
            self.assertFalse(meta["llm_invoked"])
            if DEFAULT_MEMORY.is_file() and DEFAULT_MTIME is not None:
                self.assertEqual(DEFAULT_MEMORY.stat().st_mtime, DEFAULT_MTIME)

    def test_no_llm_scripted_fallback_is_not_called_a_model_success(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            report = run_closed_loop(
                use_llm=False,
                fallback_scripted=True,
                artifacts_dir=Path(td) / "artifacts",
                work_dir=Path(td) / "work",
                tests=["test_addr_ack"],
                root=ROOT,
                seed=True,
            )
            self.assertFalse(report.llm_invoked)
            self.assertEqual(report.stage("model_patch").status, "skipped")
            self.assertIn("scripted", report.stage("model_patch").method or "")
            self.assertEqual(report.stage("regress_after").status, "pass")
            self.assertIs(report.fail_then_pass, True)
            summary = (Path(td) / "artifacts" / "summary.json").read_text(encoding="utf-8")
            self.assertNotIn("model success", summary.lower())
            _assert_no_key_leak(summary, report.summary_text())
            if DEFAULT_MEMORY.is_file() and DEFAULT_MTIME is not None:
                self.assertEqual(DEFAULT_MEMORY.stat().st_mtime, DEFAULT_MTIME)


if __name__ == "__main__":
    unittest.main()
