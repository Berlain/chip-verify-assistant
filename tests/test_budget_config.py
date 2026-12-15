"""Stage 2 budget-tier configuration tests (docs/budget-tiers-design.md)."""

import tempfile
import unittest
from pathlib import Path

from ingest.budget_config import (
    BudgetConfigError,
    check_budget_config,
    load_config_file,
    resolve_budget_config,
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
