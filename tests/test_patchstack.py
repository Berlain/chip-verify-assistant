"""M5 patch-stack atomicity + M7 opensim migration registration tests."""
import sys, tempfile, unittest, warnings
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from simrun.patchstack import PatchError, PatchStack  # noqa: E402
from simrun.registry import load_registry  # noqa: E402

BASE = {"sim/rtl/dut.sv": "module dut; assign y = a & b; endmodule\n"}
ALLOWED = {"sim/rtl/dut.sv"}
GOOD = {"sim/rtl/dut.sv": "module dut; assign y = a | b; endmodule\n"}

class PatchStackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "stack.json"
    def tearDown(self): self.tmp.cleanup()
    def test_accept_persist_replay(self):
        st = PatchStack.load(self.path)
        st.accept(GOOD, round_no=1, baseline=BASE, allowed_paths=ALLOWED)
        again = PatchStack.load(self.path)
        self.assertEqual(again.overlay(), GOOD)
        self.assertEqual(again.summary()["patch_stack_rounds"], [1])
        self.assertIn("a | b", again.entries[0].diff)
    def test_failed_candidate_discarded_whole(self):
        st = PatchStack.load(self.path)
        with self.assertRaises(PatchError):
            st.try_candidate({"sim/tb/tb_dut.sv": "module tb; endmodule\n"},
                             baseline=BASE, allowed_paths=ALLOWED)
        self.assertEqual(st.entries, [])
        self.assertFalse(self.path.exists())
    def test_caps_and_whitelist(self):
        st = PatchStack.load(self.path)
        with self.assertRaises(PatchError):  # >3 files
            st.validate({f"sim/rtl/f{i}.sv": "x\n" for i in range(4)},
                        baseline=BASE, allowed_paths=ALLOWED)
        with self.assertRaises(PatchError):  # non-RTL
            st.validate({"configs/regress.toml": "x\n"},
                        baseline=BASE, allowed_paths=ALLOWED)
        big = {"sim/rtl/dut.sv": "\n".join(f"// {i}" for i in range(300)) + "\n"}
        with self.assertRaises(PatchError):  # >200 changed lines
            st.validate(big, baseline=BASE, allowed_paths=ALLOWED)
    def test_noop_rejected(self):
        st = PatchStack.load(self.path)
        with self.assertRaises(PatchError):
            st.validate(BASE, baseline=BASE, allowed_paths=ALLOWED)

class OpensimMigrationTests(unittest.TestCase):
    def test_i2c_lite_registered(self):
        reg = load_registry(ROOT / "configs/regress.toml", ROOT)
        for name in ("test_addr_ack", "test_nack_unknown_addr",
                     "test_clock_stretch", "test_stretch_timeout"):
            spec = reg.tests[("i2c_lite", name)]
            self.assertEqual(spec.tool, "verilator")
            self.assertIn("sim/rtl/i2c_lite_target.sv", spec.sources)
    def test_tbs_expose_counters(self):
        for tb in (ROOT / "sim/tb").glob("tb_*.sv"):
            text = tb.read_text()
            self.assertIn("simrun_checks", text, tb.name)
            self.assertIn("simrun_errors", text, tb.name)
    def test_closed_loop_frozen_warning(self):
        sys.modules.pop("opensim.closed_loop", None)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            import opensim.closed_loop  # noqa: F401
        self.assertTrue(any(issubclass(w.category, DeprecationWarning)
                            for w in caught))

if __name__ == "__main__":
    unittest.main()
