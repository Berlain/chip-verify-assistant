"""B3c fault-injection tests: long step / dead heartbeat / output cap."""
import tempfile
import unittest
from pathlib import Path

from src.gen.loop import LoopError
from src.gen.stepbudget import StepBudget, StepRunner, check_landing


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


if __name__ == "__main__":
    unittest.main()
