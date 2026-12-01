"""B2: memory stemming and cited NACK conclusion pack-recall."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ingest.memory import MemoryStore, seed_nack_memory, seed_sample_memory
from ingest.pack import pack_context
from ingest.store import ChunkStore
from ingest.tokens import query_terms, stem_token


class TestStemming(unittest.TestCase):
    def test_stretch_variants(self):
        self.assertEqual(stem_token("stretching"), "stretch")
        self.assertEqual(stem_token("stretched"), "stretch")
        self.assertIn("stretch", query_terms("clock stretching"))
        self.assertIn("stretch", query_terms("stretch timeout"))

    def test_memory_search_stretch_vs_stretching(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "mem.jsonl")
            store.write(
                "conclusion",
                "The target may stretch SCL until TIMEOUT_CTRL expires.",
                "doc/theory_of_operation.md",
                315,
                334,
                title="Bus timeout or stretch timeout",
                tags=["controller", "timeout"],
                symbols=["TIMEOUT_CTRL", "stretch_timeout"],
            )
            hits = store.search("clock stretching", k=5)
            self.assertTrue(hits, "search for 'stretching' did not match 'stretch'")
            paths = [item.path for _, item in hits]
            self.assertIn("doc/theory_of_operation.md", paths)
            self.assertTrue(any("315-334" in item.citation() for _, item in hits))


class TestNackMemoryPackRecall(unittest.TestCase):
    def test_pack_recalls_nack_conclusion_with_citation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "nack_fixture.jsonl")
            written = seed_nack_memory(store)
            self.assertEqual(len(written), 1)
            item = written[0]
            self.assertEqual(item.path, "doc/theory_of_operation.md")
            self.assertEqual(item.start_line, 88)
            self.assertEqual(item.end_line, 110)
            self.assertIn("NACK", item.title.upper() + item.text)
            self.assertTrue(item.extras.get("from_spec"))
            self.assertTrue(item.extras.get("not_stretch_timeout_log"))
            self.assertFalse(item.extras.get("confirmed_lab_result"))
            loc = f"{item.path}:{item.start_line}-{item.end_line}"
            self.assertIn(loc, item.citation())

            packed = pack_context(
                ChunkStore(),
                query="controller NACK handling",
                memory_store=store,
            )
            self.assertGreater(len(packed.memory_items), 0)
            cites = [m.citation for m in packed.memory_items]
            self.assertTrue(
                any(
                    m.path == "doc/theory_of_operation.md"
                    and m.start_line == 88
                    and m.end_line == 110
                    and f"{m.path}:{m.start_line}-{m.end_line}" in m.citation
                    for m in packed.memory_items
                ),
                msg=cites,
            )

    def test_stretch_timeout_logs_are_not_the_nack_conclusion(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(Path(tmp) / "mixed.jsonl")
            seed_sample_memory(store)
            packed = pack_context(
                ChunkStore(),
                query="controller NACK handling",
                memory_store=store,
            )
            nack = [
                m
                for m in packed.memory_items
                if m.path == "doc/theory_of_operation.md" and m.start_line == 88
            ]
            self.assertTrue(nack, [m.citation for m in packed.memory_items])
            # The NACK item itself must not be a stretch-timeout sample log.
            for m in nack:
                self.assertNotIn("i2c_target_stretch_timeout.log", m.path)
                self.assertIn("doc/theory_of_operation.md:88-110", m.citation)


if __name__ == "__main__":
    unittest.main()
