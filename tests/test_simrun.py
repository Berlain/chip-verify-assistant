"""A1 sim runner tests (debug-loop design section 3).

Real-tool tests skip with an explicit reason when Verilator/Icarus/
cocotb are absent (CI has none until ci-opensim.yml is pasted in);
contract tests (registry, scan, verdict, signature, counters) run
everywhere with a fake process layer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ingest.tasks import TaskStore  # noqa: E402
from simrun import (  # noqa: E402
    SimError,
    SimRequest,
    doctor,
    load_registry,
    resolve_request,
    run_sim,
    sanitize_log_text,
    scan_source,
)
from simrun import runner as sim_runner  # noqa: E402

DUT = """`timescale 1ns / 1ps
module counter(input logic clk, input logic rst_n,
               output logic [7:0] count_o);
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) count_o <= '0; else count_o <= count_o + 1'b1;
endmodule
"""

TB = """`timescale 1ns / 1ps
module tb_counter;
  logic clk, rst_n;
  logic [7:0] count_o;
  integer simrun_checks;
  integer simrun_errors;
  counter dut(.clk(clk), .rst_n(rst_n), .count_o(count_o));
  initial clk = 1'b0;
  always #5 clk = ~clk;
  initial begin
    simrun_checks = 0; simrun_errors = 0; rst_n = 1'b0;
    repeat (2) @(posedge clk);
    #1 rst_n = 1'b1;
    repeat (4) @(posedge clk);
    #1 simrun_checks = simrun_checks + 1;
    if (count_o !== EXPECTED) begin
      simrun_errors = simrun_errors + 1;
      $display("ERROR count_o=%0d expected=EXPECTED", count_o);
    end
    $finish;
  end
endmodule
"""

REGISTRY = """
[limits]
timeout_cap_s = 300
{limits}

[cases.counter]
sources = ["rtl/counter.sv", "tb/tb_counter.sv"]
allowed_defines = ["COUNTER_WIDTH"]

[cases.counter.tests.icarus_smoke]
tool = "icarus"
top = "tb_counter"
test = "counter_smoke"
timeout_cap_s = 60
log_policy = "{policy}"
defines = {{ COUNTER_WIDTH = "8" }}

[cases.counter.tests.verilator_smoke]
tool = "verilator"
top = "tb_counter"
test = "counter_smoke"
timeout_cap_s = 120

[cases.counter.tests.cocotb_smoke]
tool = "cocotb"
top = "counter"
test = "test_counter"
timeout_cap_s = 120
sources = ["tb/test_counter.py"]
"""

COCOTB_TEST = '''import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, Timer


@cocotb.test()
async def counter_smoke(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    for _ in range(2):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk)
    await Timer(1, unit="ns")
    assert int(dut.count_o.value) == 4
'''


class SimrunCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="simrun-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "rtl").mkdir()
        (self.tmp / "tb").mkdir()
        (self.tmp / "configs").mkdir()
        (self.tmp / "rtl" / "counter.sv").write_text(DUT)
        self.write_tb("8'd4")
        (self.tmp / "tb" / "test_counter.py").write_text(COCOTB_TEST)
        self.write_registry()

    def write_tb(self, expected: str) -> None:
        (self.tmp / "tb" / "tb_counter.sv").write_text(
            TB.replace("EXPECTED", expected))

    def write_registry(self, limits: str = "", policy: str = "raw",
                       extra: str = "") -> Path:
        path = self.tmp / "configs" / "regress.toml"
        path.write_text(REGISTRY.format(limits=limits, policy=policy)
                        + extra)
        return path

    def registry(self):
        return load_registry(self.tmp / "configs" / "regress.toml",
                             self.tmp)

    def run_case(self, test_id="icarus_smoke", **kwargs):
        return run_sim(SimRequest("counter", test_id, **kwargs),
                       registry=self.registry(),
                       work_root=self.tmp / "data" / "simrun")


class TestRegistryContract(SimrunCase):
    def test_unknown_case_or_test_rejected_no_fallback(self):
        with self.assertRaisesRegex(SimError, "unregistered"):
            resolve_request(self.registry(), SimRequest("counter", "nope"))
        with self.assertRaisesRegex(SimError, "unregistered"):
            resolve_request(self.registry(), SimRequest("nope", "x"))

    def test_raw_top_defines_rejected_at_request_layer(self):
        for field in ("top", "defines", "sources", "tool"):
            with self.assertRaisesRegex(SimError, "unknown field"):
                SimRequest.from_mapping(
                    {"case_id": "counter", "test_id": "icarus_smoke",
                     field: "evil"})

    def test_timeout_may_only_shrink_cap(self):
        spec = resolve_request(
            self.registry(),
            SimRequest("counter", "icarus_smoke", timeout_s=9999))
        self.assertEqual(spec.timeout_s, 60)
        spec = resolve_request(
            self.registry(),
            SimRequest("counter", "icarus_smoke", timeout_s=5))
        self.assertEqual(spec.timeout_s, 5)

    def test_define_whitelist_and_denylist(self):
        self.write_registry(extra="""
[cases.counter.tests.bad_define]
tool = "icarus"
top = "tb_counter"
defines = { OTHER = "1" }
""")
        with self.assertRaisesRegex(SimError, "allowed_defines"):
            self.registry()
        self.write_registry(extra="""
[cases.evil]
sources = ["rtl/counter.sv"]
allowed_defines = ["SYNTHESIS"]
[cases.evil.tests.t]
tool = "icarus"
top = "tb_counter"
""")
        with self.assertRaisesRegex(SimError, "functional semantics"):
            self.registry()

    def test_path_escape_and_symlink_rejected(self):
        self.write_registry(extra="""
[cases.escape]
sources = ["../outside.sv"]
[cases.escape.tests.t]
tool = "icarus"
top = "tb_counter"
""")
        with self.assertRaisesRegex(SimError, "must not contain"):
            self.registry()
        self.write_registry()
        link = self.tmp / "rtl" / "link.sv"
        try:
            link.symlink_to(self.tmp / "rtl" / "counter.sv")
        except OSError as exc:
            self.skipTest(f"symlink unavailable: {exc}")
        self.write_registry(extra="""
[cases.linked]
sources = ["rtl/link.sv", "tb/tb_counter.sv"]
[cases.linked.tests.t]
tool = "icarus"
top = "tb_counter"
""")
        reg = self.registry()
        out = run_sim(SimRequest("linked", "t"), registry=reg,
                      work_root=self.tmp / "data" / "simrun")
        self.assertEqual(out.status, "error")
        self.assertIn("symlink", out.error)


    def test_repo_registry_includes_resolve_via_include_dirs(self):
        # Regression: i2c_lite TBs `include "i2c_lite_bfm.svh", but the
        # case registered no include_dirs, so simrun never copied the
        # header into the isolated work dir and every test failed with
        # compile_error. Every `include in a registered source (or in a
        # header under include_dirs) must resolve through include_dirs,
        # the only paths simrun copies headers from.
        root = Path(__file__).resolve().parents[1]
        registry = load_registry(root / "configs" / "regress.toml", root)
        i2c_tests = [t for (case, _), t in registry.tests.items()
                     if case == "i2c_lite"]
        self.assertEqual(len(i2c_tests), 4)
        for spec in i2c_tests:
            self.assertIn("sim/tb", spec.include_dirs,
                          f"i2c_lite/{spec.test_id} lost sim/tb include")
        include_re = re.compile(r'^\s*`include\s+"([^"]+)"', re.M)
        for spec in registry.tests.values():
            scan = [root / rel for rel in spec.sources
                    if rel.endswith((".v", ".sv", ".svh", ".vh"))]
            for inc_dir in spec.include_dirs:
                scan += sorted(p for p in (root / inc_dir).iterdir()
                               if p.suffix in (".svh", ".vh"))
            for path in scan:
                self.assertTrue(path.is_file(),
                                f"{spec.case_id}/{spec.test_id}: "
                                f"registered source missing: {path}")
                for inc in include_re.findall(
                        path.read_text(encoding="utf-8",
                                       errors="replace")):
                    resolved = inc in spec.sources or any(
                        (root / inc_dir / inc).is_file()
                        for inc_dir in spec.include_dirs)
                    self.assertTrue(
                        resolved,
                        f"{spec.case_id}/{spec.test_id}: {path.name} "
                        f"includes {inc!r} but include_dirs="
                        f"{spec.include_dirs} does not provide it")


class TestScanAndSanitize(SimrunCase):
    def test_marker_string_in_source_rejected(self):
        with self.assertRaisesRegex(SimError, "marker"):
            scan_source('$display("[SIMRUN] PASS");', "rtl/x.sv")

    def test_system_task_whitelist(self):
        scan_source('$display("hi %0d", $time); $finish;', "tb/x.sv")
        for bad in ('$system("rm -rf /");', '$fopen("x", "w");',
                    'if ($value$plusargs("X=%d", v)) begin end',
                    'import "DPI-C" function void f();'):
            with self.assertRaisesRegex(SimError, "whitelist|DPI"):
                scan_source(bad, "rtl/x.sv")

    def test_sanitize_log_strips_paths_lines_asserts(self):
        text = ("rtl/counter.sv:42 assertion failed: count_o == 4\n"
                "/home/user/proj/tb/tb_counter.sv line 9 ERROR boom\n")
        out = sanitize_log_text(text)
        self.assertNotIn("counter.sv:42", out)
        self.assertNotIn("/home/user", out)
        self.assertNotIn("count_o == 4", out)
        self.assertIn("ERROR boom", out)

    def test_forged_marker_source_never_runs(self):
        (self.tmp / "rtl" / "counter.sv").write_text(
            DUT + '\n// $display("[SIMRUN] PASS nonce=00 test=x");\n')
        out = self.run_case()
        self.assertEqual(out.status, "error")
        self.assertIn("marker", out.error)


class TestVerdictAndSignature(SimrunCase):
    def _fake_process(self, sim_text: str, scoreboard=None,
                      compile_exit=0, sim_exit=0, timed_out=False):
        calls = {"n": 0}

        def fake(cmd, *, cwd, timeout_s, log_path, env, log_max_bytes):
            calls["n"] += 1
            if calls["n"] == 1:
                log_path.write_text("compile ok\n")
                return compile_exit, 0.01, False, False
            log_path.write_text(sim_text)
            if scoreboard is not None:
                (cwd / "scoreboard.json").write_text(json.dumps(scoreboard))
            return sim_exit, 0.01, timed_out, False

        return fake

    def _run_fake(self, sim_text, **kwargs):
        # run_id gets a unique token; the nonce is fixed for the test.
        self._token_seq = getattr(self, "_token_seq", 0) + 1
        run_token = f"{self._token_seq:012x}"
        with mock.patch.object(sim_runner.secrets, "token_hex",
                               side_effect=[run_token, "b" * 16]), \
                mock.patch.object(sim_runner, "_tool_version",
                                  return_value="fake 1.0"), \
                mock.patch.object(sim_runner, "_run_process",
                                  self._fake_process(sim_text, **kwargs)):
            return self.run_case()

    def test_three_way_pass(self):
        out = self._run_fake(
            f"[SIMRUN] PASS nonce={'b' * 16} test=icarus_smoke\n",
            scoreboard={"checks": 2, "errors": 0})
        self.assertEqual(out.status, "pass")
        self.assertIsNone(out.signature)
        self.assertNotIn("b" * 16, out.log_excerpt)  # nonce redacted

    def test_disagreement_is_error_not_guess(self):
        out = self._run_fake(
            f"[SIMRUN] PASS nonce={'b' * 16} test=icarus_smoke\n",
            scoreboard={"checks": 2, "errors": 1})
        self.assertEqual(out.status, "error")
        self.assertIn("disagreement", out.error)

    def test_foreign_nonce_marker_is_forged_error(self):
        out = self._run_fake(
            "[SIMRUN] PASS nonce=deadbeef test=icarus_smoke\n"
            f"[SIMRUN] PASS nonce={'b' * 16} test=icarus_smoke\n",
            scoreboard={"checks": 1, "errors": 0})
        self.assertEqual(out.status, "error")
        self.assertIn("forged", out.error)

    def test_missing_scoreboard_is_error(self):
        out = self._run_fake(
            f"[SIMRUN] FAIL nonce={'b' * 16} test=icarus_smoke\n")
        self.assertEqual(out.status, "error")

    def test_fail_signature_stable_across_jitter(self):
        sigs = []
        for jitter in ("seed=123 @ 55000 55ns", "seed=999 @ 99000 99ns"):
            out = self._run_fake(
                f"ERROR count_o=3 {jitter}\n"
                f"[SIMRUN] FAIL nonce={'b' * 16} test=icarus_smoke\n",
                scoreboard={"checks": 1, "errors": 1})
            self.assertEqual(out.status, "fail")
            sigs.append(out.signature)
        self.assertTrue(sigs[0].startswith("sigv1:"))
        self.assertEqual(sigs[0], sigs[1])

    def test_timeout_and_compile_error_statuses(self):
        out = self._run_fake("", timed_out=True)
        self.assertEqual(out.status, "timeout")
        self.assertIn("class=timeout", out.signature)
        out = self._run_fake("", compile_exit=1)
        self.assertEqual(out.status, "compile_error")
        self.assertTrue(out.signature.startswith("sigv1:"))

    def test_tool_missing_explicit_no_downgrade(self):
        with mock.patch.object(sim_runner, "_tool_version",
                               return_value=""):
            out = self.run_case()
        self.assertEqual(out.status, "tool_missing")
        self.assertIn("not downgrading", out.error)


class TestTaskCounters(SimrunCase):
    def test_sim_counters_only_rounds_untouched(self):
        store = TaskStore(self.tmp / "tasks")
        store.create("fix counter", tier="debug", task_id="t1")
        with mock.patch.object(sim_runner, "_tool_version",
                               return_value="fake 1.0"), \
                mock.patch.object(
                    sim_runner, "_run_process",
                    TestVerdictAndSignature._fake_process(
                        self, "[SIMRUN] FAIL nonce=x test=icarus_smoke\n",
                        scoreboard={"checks": 1, "errors": 1})):
            # nonce mismatch -> error outcome; counters still settle
            out = run_sim(SimRequest("counter", "icarus_smoke",
                                     task_id="t1"),
                          registry=self.registry(),
                          work_root=self.tmp / "data" / "simrun",
                          task_store=store)
        state = store.get("t1")
        self.assertEqual(state["rounds"], [])          # M1: no round write
        self.assertEqual(state["usage"]["rounds"], 0)
        self.assertEqual(state["sim"]["runs"], 1)
        self.assertGreater(state["sim"]["seconds"], 0)
        self.assertEqual(state["sim"]["reserved_runs"], 0)
        self.assertEqual(out.status, "error")

    def test_single_round_limit_precharged(self):
        self.write_registry(limits="sim_runs_per_round = 1")
        store = TaskStore(self.tmp / "tasks")
        store.create("fix counter", tier="debug", task_id="t1")
        reg = self.registry()
        with mock.patch.object(sim_runner, "_tool_version",
                               return_value="fake 1.0"), \
                mock.patch.object(
                    sim_runner, "_run_process",
                    TestVerdictAndSignature._fake_process(
                        self, "x\n", scoreboard={"checks": 1,
                                                 "errors": 0})):
            first = run_sim(SimRequest("counter", "icarus_smoke",
                                       task_id="t1"),
                            registry=reg,
                            work_root=self.tmp / "data" / "simrun",
                            task_store=store)
            second = run_sim(SimRequest("counter", "icarus_smoke",
                                        task_id="t1"),
                             registry=reg,
                             work_root=self.tmp / "data" / "simrun",
                             task_store=store)
        self.assertNotEqual(first.status, "budget_exhausted")
        self.assertEqual(second.status, "budget_exhausted")
        self.assertEqual(second.budget["sim_runs_per_round"], 1)
        self.assertEqual(store.get("t1")["sim"]["runs"], 1)


    def test_stopped_task_refused_with_summary(self):
        # A5: a task at a stop limit refuses sim_run before running,
        # with budget_exhausted + stop summary (not a guessed verdict).
        from ingest.tasks import StopLimits
        store = TaskStore(self.tmp / "tasks",
                          stop_limits=StopLimits(debug_rounds=1))
        store.create("fix counter", tier="debug", task_id="t1")
        store.record_round("t1", tier="debug", packed_tokens=10)
        out = run_sim(SimRequest("counter", "icarus_smoke",
                                 task_id="t1"),
                      registry=self.registry(),
                      work_root=self.tmp / "data" / "simrun",
                      task_store=store)
        self.assertEqual(out.status, "budget_exhausted")
        self.assertEqual(out.budget["dimension"], "rounds")
        self.assertTrue(out.budget["stop_summary"]["unresolved"])
        self.assertEqual(store.get("t1")["sim"]["runs"], 0)

    def test_default_single_round_cap_from_stop_config(self):
        # Registry [limits] unset: A5 stop-config default (8/round)
        # applies instead of the old observe-only behaviour.
        from ingest.tasks import StopLimits
        store = TaskStore(self.tmp / "tasks",
                          stop_limits=StopLimits(sim_runs_per_round=1))
        store.create("fix counter", tier="debug", task_id="t1")
        reg = self.registry()
        with mock.patch.object(sim_runner, "_tool_version",
                               return_value="fake 1.0"), \
                mock.patch.object(
                    sim_runner, "_run_process",
                    TestVerdictAndSignature._fake_process(
                        self, "x\n", scoreboard={"checks": 1,
                                                 "errors": 0})):
            first = run_sim(SimRequest("counter", "icarus_smoke",
                                       task_id="t1"),
                            registry=reg,
                            work_root=self.tmp / "data" / "simrun",
                            task_store=store)
            second = run_sim(SimRequest("counter", "icarus_smoke",
                                        task_id="t1"),
                             registry=reg,
                             work_root=self.tmp / "data" / "simrun",
                             task_store=store)
        self.assertNotEqual(first.status, "budget_exhausted")
        self.assertEqual(second.status, "budget_exhausted")
        self.assertEqual(store.get("t1")["sim"]["runs"], 1)


@unittest.skipUnless(shutil.which("iverilog"),
                     "iverilog not on PATH (CI: paste ci-opensim.yml)")
class TestRealIcarus(SimrunCase):
    def test_pass_fail_compile_error(self):
        self.assertEqual(self.run_case().status, "pass")
        self.write_tb("8'd9")
        out = self.run_case()
        self.assertEqual(out.status, "fail")
        self.assertTrue(out.signature.startswith("sigv1:"))
        (self.tmp / "rtl" / "counter.sv").write_text("module broken(;\n")
        self.assertEqual(self.run_case().status, "compile_error")

    def test_timeout_kills_process_group(self):
        (self.tmp / "tb" / "tb_counter.sv").write_text(
            "`timescale 1ns/1ps\nmodule tb_counter;\n"
            "  integer simrun_checks; integer simrun_errors;\n"
            "  initial begin simrun_checks = 0; simrun_errors = 0;\n"
            "    forever #5 begin end end\nendmodule\n")
        out = self.run_case(timeout_s=2)
        self.assertEqual(out.status, "timeout")
        self.assertLess(out.duration_s, 30)


@unittest.skipUnless(shutil.which("verilator"),
                     "verilator not on PATH (CI: paste ci-opensim.yml)")
class TestRealVerilator(SimrunCase):
    def test_pass_and_fail(self):
        self.assertEqual(self.run_case("verilator_smoke").status, "pass")
        self.write_tb("8'd9")
        self.assertEqual(self.run_case("verilator_smoke").status, "fail")


def _cocotb_available() -> bool:
    try:
        import cocotb  # noqa: F401
        return bool(shutil.which("iverilog"))
    except ImportError:
        return False


@unittest.skipUnless(_cocotb_available(),
                     "cocotb not importable by this python or iverilog "
                     "missing (use the EDA venv python)")
class TestRealCocotb(SimrunCase):
    def test_pass(self):
        out = self.run_case("cocotb_smoke")
        self.assertEqual(out.status, "pass", out.log_excerpt)


class TestDoctor(unittest.TestCase):
    def test_doctor_reports_all_tools(self):
        out = doctor()
        self.assertEqual(set(out["tools"]),
                         {"verilator", "icarus", "cocotb"})
        for info in out["tools"].values():
            self.assertIn("available", info)
            self.assertIn("requirement", info)


if __name__ == "__main__":
    unittest.main()
