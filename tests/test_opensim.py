"""Opensim prototype: four Verilator flows, no DashScope required."""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
import sys

sys.path.insert(0, str(SRC))

from ingest.memory import MemoryStore, reject_waveform  # noqa: E402
from opensim.autofix import run_autofix, seed_bug  # noqa: E402
from opensim.autotb import generate_and_smoke, parse_dut  # noqa: E402
from opensim.llm import api_key_configured  # noqa: E402
from opensim.paths import dut_path, repo_root  # noqa: E402
from opensim.regress import run_regress  # noqa: E402
from opensim.run import require_verilator, run_test, verilator_version  # noqa: E402
from opensim.wave import extract_wave_text, ingest_wave_text  # noqa: E402

DEFAULT_MEMORY = ROOT / "data" / "memory" / "verif_memory.jsonl"
DEFAULT_MTIME = DEFAULT_MEMORY.stat().st_mtime if DEFAULT_MEMORY.is_file() else None


def _assert_no_key_leak(text: str) -> None:
    key = (os.environ.get("DASHSCOPE_API_KEY") or "").strip()
    if key and key in (text or ""):
        raise AssertionError("API key leaked in command output")


class TestOpensimFlows(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        require_verilator()
        cls.tmpdir = tempfile.TemporaryDirectory(prefix="opensim-test-")
        cls.work = Path(cls.tmpdir.name)
        cls.default_mtime = DEFAULT_MTIME

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmpdir.cleanup()
        if DEFAULT_MEMORY.is_file() and cls.default_mtime is not None:
            if DEFAULT_MEMORY.stat().st_mtime != cls.default_mtime:
                raise AssertionError("data/memory/verif_memory.jsonl was modified by opensim tests")

    def test_verilator_present(self) -> None:
        ver = verilator_version()
        self.assertIn("Verilator", ver)
        self.assertTrue(re.search(r"5\.\d+", ver))

    def test_run_addr_ack_writes_cited_log(self) -> None:
        result = run_test(
            "test_addr_ack",
            work_dir=self.work / "run_ack",
            root=ROOT,
            trace=False,
        )
        _assert_no_key_leak(result.log_text)
        self.assertTrue(result.passed, result.log_text)
        self.assertTrue(result.log_path.is_file())
        self.assertIn("[OPENSIM] PASS test_addr_ack", result.log_text)
        self.assertTrue(result.log_path.read_text(encoding="utf-8"))

    def test_autotb_template_compiles_and_passes(self) -> None:
        info = parse_dut(dut_path(ROOT))
        self.assertEqual(info.name, "i2c_lite_target")
        names = {n for _d, n in info.ports}
        self.assertIn("scl_i", names)
        self.assertIn("sda_oe", names)
        result, method, path = generate_and_smoke(
            dut=dut_path(ROOT),
            out_dir=self.work / "gen_tb",
            use_llm=False,
            work_dir=self.work / "autotb",
            root=ROOT,
        )
        _assert_no_key_leak(result.log_text)
        self.assertEqual(method, "template")
        self.assertTrue(path.is_file())
        self.assertIn("module tb_generated_smoke", path.read_text(encoding="utf-8"))
        self.assertTrue(result.passed, result.log_text)
        self.assertIn("PASS test_generated_smoke", result.log_text)

    def test_regress_golden_all_pass(self) -> None:
        report = run_regress(
            work_dir=self.work / "regress_ok",
            root=ROOT,
            ingest_fails=False,
        )
        self.assertEqual(report.failed, 0, report.summary_text())
        self.assertEqual(report.passed, 4)
        for r in report.results:
            self.assertTrue(r.log_path.is_file())
            self.assertIn("PASS", r.log_text)

    def test_regress_seeded_fail_ingested_with_citation(self) -> None:
        seeded = seed_bug(dut_path(ROOT), self.work / "seeded" / "i2c_lite_target.sv")
        memory = self.work / "mem" / "opensim_fixture_memory.jsonl"
        report = run_regress(
            tests=["test_addr_ack"],
            dut=seeded,
            work_dir=self.work / "regress_fail",
            root=ROOT,
            memory=memory,
            ingest_fails=True,
        )
        self.assertEqual(report.failed, 1, report.summary_text())
        self.assertTrue(report.ingested)
        self.assertRegex(report.ingested[0], r":\d+-\d+")
        # Must not have written the default store.
        if DEFAULT_MEMORY.is_file() and self.default_mtime is not None:
            self.assertEqual(DEFAULT_MEMORY.stat().st_mtime, self.default_mtime)
        store = MemoryStore.load(memory)
        self.assertGreaterEqual(len(store.items), 1)
        item = store.items[0]
        self.assertGreaterEqual(item.start_line, 1)
        self.assertGreaterEqual(item.end_line, item.start_line)
        self.assertIn("expected ACK", item.text)
        self.assertIn("FAIL", item.text)

    def test_autofix_scripted_fail_then_pass_and_wave_text(self) -> None:
        report = run_autofix(
            test="test_addr_ack",
            repair="scripted",
            work_dir=self.work / "autofix",
            root=ROOT,
            trace=True,
        )
        _assert_no_key_leak(report.before.log_text + report.after.log_text)
        self.assertFalse(report.before.passed, report.before.log_text)
        self.assertTrue(report.after.passed, report.after.log_text)
        self.assertEqual(report.repair, "scripted")
        self.assertIn("ERROR @", report.before.log_text)
        # Waveform workflow: VCD exists but only the text extract is ingestible.
        self.assertIsNotNone(report.before.vcd_path)
        self.assertTrue(report.before.vcd_path.is_file())
        self.assertIsNotNone(report.wave_text_path)
        extract = report.wave_text_path.read_text(encoding="utf-8")
        self.assertIn("WAVE TEXT EXTRACT", extract)
        self.assertIn("not a raw waveform", extract)
        self.assertRegex(extract, r"fail_time: \d+")
        self.assertTrue(
            any(sig in extract for sig in ("sda_oe", "scl_i", "sda_i")),
            extract[:1500],
        )
        # Ingest extract into a fixture store; refuse the raw VCD.
        memory = self.work / "mem" / "wave_fixture.jsonl"
        cites = ingest_wave_text(report.wave_text_path, memory, root=ROOT)
        self.assertTrue(cites)
        self.assertRegex(cites[0], r":\d+-\d+")
        with self.assertRaises(ValueError) as ctx:
            reject_waveform(report.before.vcd_path)
        self.assertIn("waveform", str(ctx.exception).lower())
        with self.assertRaises(ValueError):
            ingest_wave_text(report.before.vcd_path, memory, root=ROOT)
        # Default memory still untouched.
        if DEFAULT_MEMORY.is_file() and self.default_mtime is not None:
            self.assertEqual(DEFAULT_MEMORY.stat().st_mtime, self.default_mtime)

    def test_wave_extract_cli_helper_on_existing_vcd(self) -> None:
        # If autofix has not run in this order, make a short traced failing run.
        vcd_dir = self.work / "autofix" / "before" / "out" / "tb_addr_ack"
        vcd = vcd_dir / "trace.vcd"
        if not vcd.is_file():
            seeded = seed_bug(dut_path(ROOT), self.work / "seeded2" / "i2c_lite_target.sv")
            result = run_test(
                "test_addr_ack",
                dut=seeded,
                work_dir=self.work / "wave_only",
                root=ROOT,
                trace=True,
                extract_wave=True,
            )
            self.assertFalse(result.passed)
            vcd = result.vcd_path
            self.assertIsNotNone(vcd)
        out = self.work / "wave_only_extract.txt"
        extract_wave_text(vcd, out, fail_time=575000)
        text = out.read_text(encoding="utf-8")
        self.assertIn("timescale:", text)
        self.assertIn("columns: time  signal  value", text)

    def test_cli_env_mentions_key_status_without_value(self) -> None:
        import subprocess

        env = os.environ.copy()
        env["PYTHONPATH"] = str(SRC)
        proc = subprocess.run(
            [sys.executable, "-m", "opensim.cli", "env"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _assert_no_key_leak(proc.stdout + proc.stderr)
        self.assertIn("Verilator", proc.stdout)
        self.assertRegex(proc.stdout, r"DASHSCOPE_API_KEY configured: (yes|no)")
        # Direct write to the default memory path must be refused.
        from opensim.paths import assert_not_default_memory

        with self.assertRaises(ValueError):
            assert_not_default_memory(DEFAULT_MEMORY, ROOT)


if __name__ == "__main__":
    unittest.main()
