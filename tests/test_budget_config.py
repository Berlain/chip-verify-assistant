"""Stage 2 budget tiers + A5 [stop] configuration tests."""

import tempfile
import unittest
from pathlib import Path

from ingest.budget_config import (
    BudgetConfigError,
    check_budget_config,
    load_config_file,
    resolve_budget_config,
    resolve_stop_limits,
)
from ingest.pack import resolve_tier

MISSING = Path("/nonexistent/budget.toml")


def _write(tmp: str, text: str) -> Path:
    path = Path(tmp) / "budget.toml"
    path.write_text(text, encoding="utf-8")
    return path


class PriorityTests(unittest.TestCase):
    def test_no_config_is_legacy_default(self):
        cfg = resolve_budget_config(environ={}, config_path=MISSING)
        self.assertIsNone(cfg.tier)  # bare --budget path stays byte-identical
        self.assertIsNone(cfg.max_tier)
        self.assertEqual(cfg.default_tier, "lookup")
        self.assertEqual(cfg.tier_source, "code")

    def test_file_beats_code_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = resolve_budget_config(
                environ={}, config_path=_write(tmp, 'default_tier = "locate"\n'))
        self.assertEqual((cfg.tier, cfg.tier_source), ("locate", "file"))

    def test_env_beats_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = resolve_budget_config(
                environ={"VERIF_BUDGET_TIER": "debug"},
                config_path=_write(tmp, 'default_tier = "locate"\n'))
        self.assertEqual((cfg.tier, cfg.tier_source), ("debug", "env"))

    def test_parameter_beats_env_and_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = resolve_budget_config(
                "lookup",
                environ={"VERIF_BUDGET_TIER": "debug"},
                config_path=_write(tmp, 'default_tier = "locate"\n'))
        self.assertEqual((cfg.tier, cfg.tier_source), ("lookup", "parameter"))

    def test_max_tier_env_beats_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = resolve_budget_config(
                environ={"VERIF_BUDGET_MAX_TIER": "lookup"},
                config_path=_write(tmp, 'max_tier = "locate"\n'))
        self.assertEqual((cfg.max_tier, cfg.max_tier_source), ("lookup", "env"))


class InvalidConfigTests(unittest.TestCase):
    def test_unknown_env_tier_errors(self):
        with self.assertRaises(BudgetConfigError):
            resolve_budget_config(
                environ={"VERIF_BUDGET_TIER": "huge"}, config_path=MISSING)

    def test_unknown_file_field_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(BudgetConfigError):
                load_config_file(_write(tmp, 'retrieved_budget = 99000\n'))

    def test_wrong_type_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(BudgetConfigError):
                load_config_file(_write(tmp, "default_tier = 128000\n"))

    def test_unparsable_file_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(BudgetConfigError):
                load_config_file(_write(tmp, "default_tier = [\n"))

    def test_commented_sample_parses_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, '# default_tier = "debug"\n')
            self.assertEqual(load_config_file(path), {})


class CapTests(unittest.TestCase):
    def test_env_max_tier_downgrades_with_marker(self):
        cfg = resolve_budget_config(
            "debug",
            environ={"VERIF_BUDGET_MAX_TIER": "locate"},
            config_path=MISSING)
        resolution = resolve_tier(cfg.tier, max_tier=cfg.max_tier)
        self.assertEqual(resolution.tier, "locate")
        self.assertTrue(resolution.tier_capped)
        self.assertEqual(resolution.input_budget, 64_000)


class StopConfigTests(unittest.TestCase):
    """A5: thresholds are config, not code (design section 5)."""

    def test_defaults_are_reference_values_enabled(self):
        limits = resolve_stop_limits(environ={}, config_path=MISSING)
        self.assertTrue(limits.enabled)
        self.assertEqual(
            (limits.debug_rounds, limits.locate_rounds,
             limits.no_progress_rounds, limits.total_tokens,
             limits.sim_consecutive_timeouts),
            (20, 10, 3, 2_000_000, 3))
        self.assertIsNone(limits.lookup_rounds)

    def test_file_thresholds_override_without_code_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, "[stop]\ndebug_rounds = 5\n"
                               "total_tokens = 500000\n"
                               "lookup_rounds = 0\n")
            limits = resolve_stop_limits(environ={}, config_path=path)
        self.assertEqual(limits.debug_rounds, 5)
        self.assertEqual(limits.total_tokens, 500_000)
        self.assertIsNone(limits.lookup_rounds)  # 0 disables dimension
        self.assertEqual(limits.locate_rounds, 10)  # untouched default

    def test_disable_switch_file_and_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, "[stop]\nenabled = false\n")
            self.assertFalse(resolve_stop_limits(
                environ={}, config_path=path).enabled)
            # Env wins over the file (calibration escape hatch).
            self.assertTrue(resolve_stop_limits(
                environ={"VERIF_STOP_ENABLED": "on"},
                config_path=path).enabled)
        self.assertFalse(resolve_stop_limits(
            environ={"VERIF_STOP_ENABLED": "off"},
            config_path=MISSING).enabled)

    def test_invalid_stop_config_names_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            for text in ("[stop]\ndebug_rounds = -1\n",
                         "[stop]\ndebug_rounds = \"many\"\n",
                         "[stop]\nenabled = \"yes\"\n",
                         "[stop]\nbogus = 1\n",
                         "[bogus]\nx = 1\n"):
                with self.assertRaises(BudgetConfigError, msg=text):
                    resolve_stop_limits(
                        environ={}, config_path=_write(tmp, text))
        with self.assertRaises(BudgetConfigError):
            resolve_stop_limits(
                environ={"VERIF_STOP_ENABLED": "maybe"},
                config_path=MISSING)

    def test_toml_fallback_parser_stop_table(self):
        # Python < 3.11 path: [stop] bool/number values parse, junk
        # lines error instead of being guessed.
        from ingest.budget_config import _parse_toml_fallback
        data = _parse_toml_fallback(
            'default_tier = "locate"\n[stop]\nenabled = false\n'
            "debug_rounds = 5\nsim_seconds_total = 900.5\n",
            Path("budget.toml"))
        self.assertEqual(data["default_tier"], "locate")
        self.assertEqual(data["stop"], {"enabled": False,
                                        "debug_rounds": 5,
                                        "sim_seconds_total": 900.5})
        with self.assertRaises(BudgetConfigError):
            _parse_toml_fallback("[stop]\ndebug_rounds = [5]\n",
                                 Path("budget.toml"))

    def test_tier_fields_still_parse_with_stop_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write(tmp, 'default_tier = "locate"\n'
                               "[stop]\ndebug_rounds = 5\n")
            self.assertEqual(load_config_file(path),
                             {"default_tier": "locate"})
            cfg = resolve_budget_config(environ={}, config_path=path)
            self.assertEqual(cfg.tier, "locate")


class CheckOfflineLogicTests(unittest.TestCase):
    def test_check_ok_without_config(self):
        ok, lines = check_budget_config(environ={}, config_path=MISSING)
        self.assertTrue(ok)
        self.assertTrue(any("default tier=lookup" in line for line in lines))

    def test_check_fails_on_bad_env(self):
        ok, lines = check_budget_config(
            environ={"VERIF_BUDGET_MAX_TIER": "huge"}, config_path=MISSING)
        self.assertFalse(ok)
        self.assertTrue(lines[0].startswith("FAIL"))


if __name__ == "__main__":
    unittest.main()
