"""Stage 1 budget-tier resolution tests (docs/budget-tiers-design.md)."""

import unittest

from ingest.pack import (
    DEFAULT_INPUT_BUDGET,
    HARD_MAX_INPUT_BUDGET,
    INSTRUCTION_BUDGET_FLOOR,
    MAX_INPUT_BUDGET,
    TIERS,
    pack_context,
    resolve_budgets,
    resolve_tier,
)
from ingest.store import ChunkStore


class TierTableTests(unittest.TestCase):
    def test_tier_table_matches_design(self):
        lookup = TIERS["lookup"]
        self.assertEqual(
            (lookup.input_budget, lookup.retrieved_budget,
             lookup.memory_budget, lookup.instruction_budget,
             lookup.log_budget, lookup.output_reserve_tokens),
            (32_000, 20_000, 6_000, 6_000, 0, 8_000),
        )
        locate = TIERS["locate"]
        self.assertEqual(
            (locate.input_budget, locate.retrieved_budget,
             locate.memory_budget, locate.instruction_budget,
             locate.log_budget, locate.output_reserve_tokens),
            (64_000, 44_000, 10_000, 10_000, 0, 8_000),
        )
        debug = TIERS["debug"]
        self.assertEqual(
            (debug.input_budget, debug.retrieved_budget,
             debug.memory_budget, debug.instruction_budget,
             debug.log_budget, debug.output_reserve_tokens),
            (128_000, 64_000, 16_000, 16_000, 32_000, 16_000),
        )

    def test_default_tier_is_lookup_and_unchanged(self):
        r = resolve_tier()
        self.assertEqual(r.tier, "lookup")
        self.assertEqual(r.input_budget, DEFAULT_INPUT_BUDGET)
        self.assertEqual(
            (r.retrieved_budget, r.memory_budget, r.instruction_budget),
            (20_000, 6_000, 6_000),
        )
        self.assertFalse(r.tier_capped)
        self.assertFalse(r.budget_clamped)

    def test_legacy_resolve_budgets_unchanged(self):
        self.assertEqual(resolve_budgets(), (32_000, 20_000, 6_000, 6_000))
        self.assertEqual(MAX_INPUT_BUDGET, 64_000)
        # Bare budget above 64K still clamps to 64K (legacy numbers).
        total, retrieved, memory, instruction = resolve_budgets(200_000)
        self.assertEqual(total, 64_000)
        self.assertEqual((retrieved, memory, instruction), (40_000, 12_000, 12_000))


class TierResolutionTests(unittest.TestCase):
    def test_debug_explicitly_breaks_64k(self):
        r = resolve_tier("debug")
        self.assertEqual(r.input_budget, 128_000)
        self.assertEqual(r.log_budget, 32_000)
        self.assertEqual(r.output_reserve_tokens, 16_000)
        self.assertEqual(
            resolve_budgets(tier="debug"), (128_000, 64_000, 16_000, 16_000)
        )

    def test_budget_above_tier_is_clamped_and_marked(self):
        r = resolve_tier("locate", 200_000)
        self.assertEqual(r.input_budget, 64_000)
        self.assertTrue(r.budget_clamped)
        self.assertEqual(r.requested_input_budget, 200_000)

    def test_hard_top_cannot_be_exceeded(self):
        for tier in TIERS:
            r = resolve_tier(tier, 10_000_000)
            self.assertLessEqual(r.input_budget, HARD_MAX_INPUT_BUDGET)
        self.assertEqual(resolve_tier("debug", 10_000_000).input_budget, 128_000)

    def test_budget_below_tier_scales_with_instruction_floor(self):
        r = resolve_tier("debug", 16_000)
        self.assertEqual(r.input_budget, 16_000)
        self.assertGreaterEqual(r.instruction_budget, INSTRUCTION_BUDGET_FLOOR)
        self.assertEqual(
            r.retrieved_budget + r.memory_budget
            + r.instruction_budget + r.log_budget,
            16_000,
        )

    def test_max_tier_downgrades_and_marks(self):
        r = resolve_tier("debug", max_tier="locate")
        self.assertEqual(r.tier, "locate")
        self.assertEqual(r.requested_tier, "debug")
        self.assertTrue(r.tier_capped)
        self.assertEqual(r.input_budget, 64_000)
        # A request at or below the ceiling is untouched.
        r2 = resolve_tier("lookup", max_tier="locate")
        self.assertEqual(r2.tier, "lookup")
        self.assertFalse(r2.tier_capped)

    def test_unknown_tier_raises(self):
        with self.assertRaises(ValueError):
            resolve_tier("huge")
        with self.assertRaises(ValueError):
            resolve_tier("debug", max_tier="huge")
        with self.assertRaises(ValueError):
            resolve_budgets(tier="huge")

    def test_bucket_overrides_still_apply(self):
        r = resolve_tier("locate", memory_budget=4_000)
        self.assertEqual(r.memory_budget, 4_000)
        self.assertEqual(r.retrieved_budget, 64_000 - 4_000 - 10_000)


class PackSummaryTests(unittest.TestCase):
    def test_bare_budget_clamp_is_marked_in_summary(self):
        packed = pack_context(ChunkStore(), query="i2c", input_budget=200_000)
        summary = packed.summary()
        self.assertEqual(summary["input_budget"], 64_000)
        self.assertTrue(summary["budget_clamped"])
        self.assertEqual(summary["requested_input_budget"], 200_000)
        self.assertEqual(summary["tier"], "lookup")

    def test_default_pack_summary_unchanged_numbers(self):
        packed = pack_context(ChunkStore(), query="i2c")
        summary = packed.summary()
        self.assertEqual(summary["input_budget"], 32_000)
        self.assertEqual(summary["retrieved_budget"], 20_000)
        self.assertFalse(summary["budget_clamped"])
        self.assertFalse(summary["tier_capped"])

    def test_debug_pack_summary(self):
        packed = pack_context(ChunkStore(), query="i2c", tier="debug")
        summary = packed.summary()
        self.assertEqual(summary["tier"], "debug")
        self.assertEqual(summary["input_budget"], 128_000)
        self.assertEqual(summary["reserved_log_tokens"], 32_000)
        self.assertEqual(summary["output_reserve_tokens"], 16_000)


if __name__ == "__main__":
    unittest.main()
