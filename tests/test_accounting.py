"""Stage 5 observe-only accounting tests (docs/budget-tiers-design.md)."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ingest.accounting import (
    AccountingConfigError,
    accounting_enabled,
    format_report,
    load_records,
    summarize_records,
)
from ingest.chunk import Chunk
from ingest.pack import pack_context
from ingest.store import ChunkStore

SIM_LOG = (
    "UVM_ERROR @ 850000: scoreboard [STRETCH_TIMEOUT] cio_scl_i still 0\n"
    "Test i2c_target_stretch_timeout FAILED\n"
)


def _store() -> ChunkStore:
    store = ChunkStore()
    store.add([Chunk(
        chunk_id="c1", source_type="spec", path="doc/i2c.md",
        title="Stretch", start_line=1, end_line=3,
        text="target clock stretching holds SCL low", tokens=6,
    )])
    return store


class AccountingTests(unittest.TestCase):
    def setUp(self):
        # Isolate from the caller's shell accounting settings.
        env = {k: v for k, v in os.environ.items()
               if k not in ("VERIF_ACCOUNTING", "VERIF_ACCOUNTING_PATH")}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pack_appends_record_counts_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "acct" / "pack_usage.jsonl"
            result = pack_context(
                _store(), query="clock stretching secret-question",
                tier="debug", log_sources=[{"text": SIM_LOG, "kind": "vcs_sim"}],
                entrypoint="cli", accounting_path=path,
            )
            self.assertTrue(result.accounting_recorded)
            self.assertIsNone(result.accounting_warning)
            raw = path.read_text(encoding="utf-8")
            records, malformed = load_records(path)
        self.assertEqual(malformed, 0)
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["entrypoint"], "cli")
        self.assertEqual(rec["tier"], "debug")
        self.assertEqual(rec["requested_tier"], "debug")
        self.assertFalse(rec["tier_capped"])
        self.assertFalse(rec["budget_clamped"])
        self.assertEqual(rec["input_budget"], 128_000)
        self.assertIn("ts", rec)
        for bucket in ("retrieved", "memory", "instruction", "log"):
            self.assertIn("budget", rec["buckets"][bucket])
            self.assertIn("used", rec["buckets"][bucket])
        self.assertGreater(rec["buckets"]["log"]["used"], 0)
        self.assertEqual(
            rec["packed_total_tokens"],
            rec["buckets"]["retrieved"]["used"]
            + rec["buckets"]["memory"]["used"]
            + rec["buckets"]["log"]["used"],
        )
        # No content copies: question and log text never enter the record.
        self.assertNotIn("secret-question", raw)
        self.assertNotIn("STRETCH_TIMEOUT", raw)
        self.assertNotIn("clock stretching holds", raw)

    def test_disabled_by_parameter_and_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pack_usage.jsonl"
            result = pack_context(
                _store(), query="clock stretching",
                accounting=False, accounting_path=path,
            )
            self.assertFalse(result.accounting_recorded)
            self.assertFalse(path.exists())
            with mock.patch.dict(os.environ, {"VERIF_ACCOUNTING": "off"}):
                result = pack_context(
                    _store(), query="clock stretching", accounting_path=path)
            self.assertFalse(result.accounting_recorded)
            self.assertFalse(path.exists())

    def test_invalid_env_value_is_loud(self):
        with self.assertRaises(AccountingConfigError) as ctx:
            accounting_enabled(environ={"VERIF_ACCOUNTING": "maybe"})
        self.assertIn("VERIF_ACCOUNTING", str(ctx.exception))
        with mock.patch.dict(os.environ, {"VERIF_ACCOUNTING": "maybe"}):
            with self.assertRaises(AccountingConfigError):
                pack_context(_store(), query="clock stretching")

    def test_write_failure_degrades_to_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "blocker"
            blocker.write_text("not a directory", encoding="utf-8")
            result = pack_context(
                _store(), query="clock stretching",
                accounting_path=blocker / "pack_usage.jsonl",
            )
        self.assertFalse(result.accounting_recorded)
        self.assertIn("accounting write failed", result.accounting_warning)
        self.assertIn("accounting write failed", result.summary()["accounting_warning"])
        self.assertTrue(result.items)  # pack itself unaffected

    def test_pack_result_identical_accounting_on_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pack_usage.jsonl"
            on = pack_context(_store(), query="clock stretching",
                              tier="locate", accounting_path=path)
            off = pack_context(_store(), query="clock stretching",
                               tier="locate", accounting=False)
        self.assertEqual(on.text, off.text)
        self.assertEqual(on.memory_text, off.memory_text)
        on_summary, off_summary = on.summary(), off.summary()
        for key in ("accounting_recorded", "accounting_warning"):
            on_summary.pop(key); off_summary.pop(key)
        self.assertEqual(on_summary, off_summary)

    def test_capped_and_clamped_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pack_usage.jsonl"
            pack_context(_store(), query="clock stretching", tier="debug",
                         max_tier="locate", accounting_path=path)
            pack_context(_store(), query="clock stretching",
                         input_budget=200_000, accounting_path=path)
            records, _ = load_records(path)
        self.assertTrue(records[0]["tier_capped"])
        self.assertEqual(records[0]["tier"], "locate")
        self.assertEqual(records[0]["requested_tier"], "debug")
        self.assertTrue(records[1]["budget_clamped"])

    def test_summary_statistics_and_report(self):
        records = [
            {"ts": "2026-12-16T01:00:00+00:00", "entrypoint": "mcp",
             "tier": "lookup", "input_budget": 32000, "packed_total_tokens": 16000,
             "tier_capped": False, "budget_clamped": False,
             "buckets": {"log": {"budget": 0, "used": 0, "truncated": False}}},
            {"ts": "2026-12-16T02:00:00+00:00", "entrypoint": "cli",
             "tier": "debug", "input_budget": 128000, "packed_total_tokens": 64000,
             "tier_capped": True, "budget_clamped": False,
             "buckets": {"log": {"budget": 32000, "used": 32000, "truncated": True}}},
            {"ts": "2026-12-17T02:00:00+00:00", "entrypoint": "mcp",
             "tier": "debug", "input_budget": 128000, "packed_total_tokens": 32000,
             "tier_capped": False, "budget_clamped": True,
             "buckets": {"log": {"budget": 32000, "used": 100, "truncated": False}}},
        ]
        s = summarize_records(records)
        self.assertEqual(s["total_packs"], 3)
        self.assertEqual(s["by_tier"]["debug"]["packs"], 2)
        self.assertEqual(s["by_tier"]["debug"]["peak_packed_tokens"], 64000)
        self.assertEqual(s["by_tier"]["debug"]["mean_packed_tokens"], 48000.0)
        self.assertEqual(s["by_tier"]["lookup"]["share"], round(1 / 3, 4))
        self.assertEqual(s["tier_capped"], 1)
        self.assertEqual(s["budget_clamped"], 1)
        self.assertEqual(s["log_bucket_packs"], 2)
        self.assertEqual(s["log_truncation_rate"], 0.5)
        self.assertEqual(s["by_day"]["2026-12-16"]["packs"], 2)
        self.assertEqual(s["by_entrypoint"], {"cli": 1, "mcp": 2})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pack_usage.jsonl"
            path.write_text(
                "\n".join(json.dumps(r) for r in records) + "\nnot json\n",
                encoding="utf-8")
            report = format_report(path)
        self.assertIn("packs: 3", report)
        self.assertIn("malformed lines skipped: 1", report)
        self.assertIn("debug: 2 packs", report)

    def test_empty_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = format_report(Path(tmp) / "missing.jsonl")
        self.assertIn("packs: 0", report)
        self.assertIn("no records yet", report)


if __name__ == "__main__":
    unittest.main()
