"""B3c fault-injection tests: long step / dead heartbeat / output cap.

Also metering/budget hard enforcement (B3e lessons): cache read
single-listed, token hard cap at the metering point, heartbeat hard
stop, subprocess watchdog kill. Defaults unchanged: legacy post-hoc
step classification, token_basis="total".
"""
import sys
import tempfile
import time
import unittest
from pathlib import Path

from src.gen.loop import LoopError
from src.gen.stepbudget import (
    StepBudget, StepRunner, TokenBudgetExceeded, TokenMeter,
    check_landing)
from src.ingest.budget_config import BudgetConfigError, resolve_stop_limits
from src.ingest.tasks import (
    StopLimits, TaskError, TaskStore, evaluate_stop, harness_usage_split,
    token_basis_value, usage_summary)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def runner(clock):
    return StepRunner(StepBudget(max_output_tokens=1000,
                                 max_wall_seconds=600,
                                 heartbeat_interval_seconds=30,
                                 heartbeat_stale_seconds=120),
                      clock=clock)


class StepBudgetFaultTest(unittest.TestCase):
    def test_ok_step_gate_eligible(self):
        clock = FakeClock()

        def fn(beat):
            for _ in range(5):
                clock.advance(30)
                beat()
            return 500, ["rtl/counter.sv"]

        rec = runner(clock).run("rtl", fn)
        self.assertEqual(rec.status, "ok")
        self.assertTrue(rec.gate_eligible)
        self.assertEqual(rec.landed, ["rtl/counter.sv"])

    def test_dead_step_no_heartbeat(self):
        clock = FakeClock()

        def fn(beat):
            clock.advance(900)  # UART-style silent long step
            return 500, ["rtl/uart.sv"]

        rec = runner(clock).run("rtl", fn)
        self.assertEqual(rec.status, "runtime:step_timeout")
        self.assertTrue(rec.dead)
        self.assertFalse(rec.gate_eligible)
        self.assertEqual(rec.quarantined, ["rtl/uart.sv"])
        self.assertEqual(rec.landed, [])

    def test_slow_step_heartbeats_alive_over_wall_cap(self):
        clock = FakeClock()

        def fn(beat):
            for _ in range(30):
                clock.advance(30)
                beat()
            return 500, ["tb/uart_tb.sv"]

        rec = runner(clock).run("tb", fn)
        self.assertEqual(rec.status, "runtime:step_timeout")
        self.assertFalse(rec.dead)
        self.assertFalse(rec.gate_eligible)

    def test_output_budget_exceeded(self):
        clock = FakeClock()

        def fn(beat):
            clock.advance(60)
            beat()
            return 88855, ["rtl/uart.sv"]

        rec = runner(clock).run("rtl", fn)
        self.assertEqual(rec.status, "runtime:output_budget")
        self.assertFalse(rec.gate_eligible)
        self.assertEqual(rec.quarantined, ["rtl/uart.sv"])

    def test_unknown_step_rejected(self):
        with self.assertRaises(LoopError):
            runner(FakeClock()).run("synth", lambda beat: (0, []))

    def test_budget_validation(self):
        with self.assertRaises(LoopError):
            StepBudget(heartbeat_interval_seconds=120,
                       heartbeat_stale_seconds=120)


class LandingCheckTest(unittest.TestCase):
    def test_scope_and_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "rtl").mkdir()
            (root / "rtl" / "counter.sv").write_text("module counter; endmodule\n")
            hashes = check_landing("rtl", root, ["rtl/counter.sv"])
            self.assertEqual(len(hashes["rtl/counter.sv"]), 64)

    def test_out_of_scope_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tb").mkdir()
            (root / "tb" / "x_tb.sv").write_text("module x_tb; endmodule\n")
            with self.assertRaises(LoopError):
                check_landing("rtl", root, ["tb/x_tb.sv"])

    def test_missing_or_empty_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "rtl").mkdir()
            (root / "rtl" / "empty.sv").write_text("")
            with self.assertRaises(LoopError):
                check_landing("rtl", root, ["rtl/empty.sv"])
            with self.assertRaises(LoopError):
                check_landing("rtl", root, ["rtl/nope.sv"])
            with self.assertRaises(LoopError):
                check_landing("rtl", root, [])


class TokenMeterTest(unittest.TestCase):
    def test_cache_read_excluded_from_basis_but_recorded(self):
        meter = TokenMeter(cap=400_000)
        meter.add(input_tokens=10_000, output_tokens=5_000,
                  cache_read_tokens=900_000, cache_write_tokens=1_000)
        self.assertEqual(meter.total_tokens, 916_000)
        self.assertEqual(meter.budget_basis, 16_000)
        rec = meter.record()
        self.assertEqual(rec["cache_read_tokens"], 900_000)
        self.assertGreater(rec["cache_read_share"], 0.98)

    def test_hard_cap_raises_at_metering_point(self):
        meter = TokenMeter(cap=100)
        meter.add(input_tokens=60, cache_read_tokens=10_000)
        with self.assertRaises(TokenBudgetExceeded):
            meter.add(output_tokens=40)
        self.assertEqual(meter.budget_basis, 100)

    def test_no_cap_never_raises_and_bad_values_rejected(self):
        meter = TokenMeter()
        meter.add(input_tokens=10**9)
        with self.assertRaises(LoopError):
            meter.add(output_tokens=-1)
        with self.assertRaises(LoopError):
            TokenMeter(cap=0)


class HardHeartbeatTest(unittest.TestCase):
    def _runner(self, clock):
        return StepRunner(StepBudget(max_wall_seconds=60,
                                     heartbeat_interval_seconds=10,
                                     heartbeat_stale_seconds=30),
                          clock=clock)

    def test_hard_stops_slow_step_at_cap(self):
        now = [0.0]
        def fn(beat):
            for _ in range(100):
                now[0] += 10
                beat()
            return 0, []
        rec = self._runner(lambda: now[0]).run("rtl", fn, hard=True)
        self.assertEqual(rec.status, "runtime:step_timeout")
        self.assertFalse(rec.dead)
        self.assertLessEqual(rec.elapsed_seconds, 70)
        self.assertFalse(rec.gate_eligible)

    def test_hard_dead_gap_and_legacy_default_unchanged(self):
        now = [0.0]
        def fn(beat):
            now[0] += 100
            beat()
            return 0, []
        rec = self._runner(lambda: now[0]).run("rtl", fn, hard=True)
        self.assertTrue(rec.dead)
        # legacy default: callable runs to completion, classified after
        # (beat lands at the end, so post-hoc it reads slow, not dead)
        now[0] = 0.0
        rec = self._runner(lambda: now[0]).run("rtl", fn)
        self.assertEqual(rec.status, "runtime:step_timeout")
        self.assertFalse(rec.dead)


class WatchdogKillTest(unittest.TestCase):
    def test_wall_cap_kills_process_group(self):
        runner = StepRunner(StepBudget(
            max_wall_seconds=0.6, heartbeat_interval_seconds=0.1,
            heartbeat_stale_seconds=5))
        start = time.monotonic()
        rec = runner.run_subprocess(
            "rtl", [sys.executable, "-c", "import time; time.sleep(60)"],
            poll_seconds=0.05, kill_grace_seconds=1)
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(rec.status, "runtime:step_timeout")
        self.assertTrue(rec.killed)
        self.assertFalse(rec.gate_eligible)

    def test_stale_heartbeat_kills_as_dead(self):
        with tempfile.TemporaryDirectory() as tmp:
            beat = Path(tmp) / "beat"
            beat.touch()
            runner = StepRunner(StepBudget(
                max_wall_seconds=60, heartbeat_interval_seconds=0.1,
                heartbeat_stale_seconds=0.6))
            rec = runner.run_subprocess(
                "rtl",
                [sys.executable, "-c", "import time; time.sleep(60)"],
                heartbeat_file=beat, poll_seconds=0.05,
                kill_grace_seconds=1)
            self.assertTrue(rec.killed)
            self.assertTrue(rec.dead)

    def test_clean_exit_ok_and_nonzero_is_tool_error(self):
        runner = StepRunner(StepBudget(
            max_wall_seconds=30, heartbeat_interval_seconds=1,
            heartbeat_stale_seconds=10))
        rec = runner.run_subprocess(
            "rtl", [sys.executable, "-c", "pass"], poll_seconds=0.05)
        self.assertEqual(rec.status, "ok")
        self.assertEqual(rec.returncode, 0)
        rec = runner.run_subprocess(
            "rtl", [sys.executable, "-c", "raise SystemExit(3)"],
            poll_seconds=0.05)
        self.assertEqual(rec.status, "tool:error")
        self.assertEqual(rec.returncode, 3)


class SplitLedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tasks = TaskStore(Path(self.tmp.name) / "tasks",
                               stop_limits=StopLimits(enabled=False))
        self.tasks.create("g", tier="debug", task_id="t1")

    def tearDown(self):
        self.tmp.cleanup()

    def test_split_write_and_basis(self):
        state = self.tasks.write_harness_usage(
            "t1", input_tokens=10_000, output_tokens=5_000,
            cache_read_tokens=900_000)
        self.assertEqual(state["harness_ledger"]["total_tokens"], 915_000)
        self.assertEqual(harness_usage_split(state)["cache_read_tokens"],
                         900_000)
        self.assertEqual(token_basis_value(state, StopLimits()), 915_000)
        self.assertEqual(
            token_basis_value(state, StopLimits(token_basis="non_cache")),
            15_000)
        usage = usage_summary(state, StopLimits(token_basis="non_cache"))
        self.assertGreater(usage["cache_read_share"], 0.98)
        self.assertEqual(usage["token_basis_value"], 15_000)

    def test_non_cache_basis_changes_stop_only_when_opted_in(self):
        state = self.tasks.write_harness_usage(
            "t1", input_tokens=10_000, output_tokens=5_000,
            cache_read_tokens=900_000)
        legacy = evaluate_stop(state, StopLimits(total_tokens=400_000))
        self.assertEqual(legacy.action, "stop")
        opted = evaluate_stop(
            state, StopLimits(total_tokens=400_000,
                              token_basis="non_cache"))
        self.assertEqual(opted.action, "continue")

    def test_legacy_total_only_ledger_falls_back(self):
        state = self.tasks.write_harness_total("t1", 500_000)
        self.assertIsNone(harness_usage_split(state))
        self.assertEqual(
            token_basis_value(state, StopLimits(token_basis="non_cache")),
            500_000)

    def test_bad_split_and_basis_rejected(self):
        with self.assertRaises(TaskError):
            self.tasks.write_harness_usage(
                "t1", input_tokens=-1, output_tokens=0)
        with self.assertRaises(TaskError):
            StopLimits(token_basis="billable")


class TokenBasisConfigTest(unittest.TestCase):
    def _limits(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "budget.toml"
            path.write_text(text)
            return resolve_stop_limits(environ={}, config_path=path)

    def test_config_token_basis(self):
        self.assertEqual(self._limits("[stop]\n").token_basis, "total")
        self.assertEqual(
            self._limits('[stop]\ntoken_basis = "non_cache"\n').token_basis,
            "non_cache")
        with self.assertRaises(BudgetConfigError):
            self._limits('[stop]\ntoken_basis = "billable"\n')



if __name__ == "__main__":
    unittest.main()
