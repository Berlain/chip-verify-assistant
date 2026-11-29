"""VERIF_PACK_DIR export stays off unless set, and does not change pack budgets."""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from ingest.pack import DEFAULT_INPUT_BUDGET, MAX_INPUT_BUDGET
from verif_mcp.pack_export import export_pack, split_parts, wrap_text


class TestPackExport(unittest.TestCase):
    def test_unset_keeps_inline(self) -> None:
        saved = os.environ.pop("VERIF_PACK_DIR", None)
        try:
            self.assertIsNone(
                export_pack(
                    query="target clock stretching",
                    retrieved_text="alpha\n",
                    memory_text="beta\n",
                    retrieved_citations=[],
                    memory_citations=[],
                )
            )
        finally:
            if saved is not None:
                os.environ["VERIF_PACK_DIR"] = saved

    def test_parts_concatenate_to_original_text(self) -> None:
        retrieved = "doc/theory_of_operation.md:567-591\ndo not themselves generate event interrupts\n" * 40
        memory = "sample fixture\n"
        self.assertEqual(wrap_text(retrieved), retrieved)
        with self.subTest("explicit dest"):
            import tempfile

            with tempfile.TemporaryDirectory() as td:
                result = export_pack(
                    query="stall conditions",
                    retrieved_text=retrieved,
                    memory_text=memory,
                    retrieved_citations=[
                        {"path": "doc/theory_of_operation.md", "start_line": 567, "end_line": 591}
                    ],
                    memory_citations=[],
                    dest_root=Path(td),
                )
                self.assertIsNotNone(result)
                assert result is not None
                self.assertFalse(result["retrieved_text_inline"])
                self.assertFalse(result["memory_text_inline"])
                self.assertEqual(
                    result["retrieved_citation_refs"],
                    ["doc/theory_of_operation.md:567-591"],
                )
                parts = [
                    Path(item["path"]).read_text(encoding="utf-8")
                    for item in result["pack_files"]
                    if item["role"] == "retrieved_text"
                ]
                self.assertEqual("".join(parts), retrieved)
                memory_file = next(item for item in result["pack_files"] if item["role"] == "memory_text")
                self.assertEqual(Path(memory_file["path"]).read_text(encoding="utf-8"), memory)
                self.assertIn("same first pack", result["pack_read_instructions"].lower())
                self.assertIn("Do not concatenate stepwise", result["pack_read_instructions"])

    def test_split_matches_wrap_for_a_long_line(self) -> None:
        raw = "word " * 2000
        joined = "".join(split_parts(raw))
        self.assertEqual(joined, wrap_text(raw))
        self.assertNotIn("\n" * 3, joined)

    def test_budgets_unchanged(self) -> None:
        self.assertEqual(DEFAULT_INPUT_BUDGET, 32_000)
        self.assertEqual(MAX_INPUT_BUDGET, 64_000)


if __name__ == "__main__":
    unittest.main()
