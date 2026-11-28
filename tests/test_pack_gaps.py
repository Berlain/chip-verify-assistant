"""B1: testplan/ToO chunking and packing-gap checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ingest.docs import chunk_markdown
from ingest.pack import DEFAULT_INPUT_BUDGET, pack_context
from ingest.store import ChunkStore
from ingest.testplan import chunk_testplan

REPO = Path(__file__).resolve().parents[1]
INDEX = REPO / "data" / "index" / "i2c_chunks.jsonl"
TESTPLAN = REPO / "data" / "opentitan" / "hw" / "ip" / "i2c" / "data" / "i2c_testplan.hjson"
GUIDE = REPO / "data" / "opentitan" / "hw" / "ip" / "i2c" / "doc" / "programmers_guide.md"


class TestChunking(unittest.TestCase):
    def test_testplan_named_entries(self):
        if not TESTPLAN.is_file():
            self.skipTest("OpenTitan I2C testplan not present")
        chunks = chunk_testplan(TESTPLAN, "data/i2c_testplan.hjson")
        points = {c.extras.get("testpoint"): c for c in chunks if c.extras.get("testpoint")}
        self.assertIn("host_mode_clock_stretching", points)
        self.assertIn("host_mode_halt_on_nak", points)
        host = points["host_mode_clock_stretching"]
        self.assertIn("host_mode_clock_stretching", host.title)
        self.assertIn("i2c_host_stretch_timeout", host.title)
        self.assertGreaterEqual(host.start_line, 1)
        self.assertGreaterEqual(host.end_line, host.start_line)
        self.assertIn(f"{host.path}:{host.start_line}-{host.end_line}", host.citation())
        halt = points["host_mode_halt_on_nak"]
        self.assertIn("i2c_host_may_nack", " ".join(halt.symbols))

    def test_skips_heading_only_parent(self):
        if not GUIDE.is_file():
            self.skipTest("programmers_guide.md not present")
        chunks = chunk_markdown(GUIDE, "doc/programmers_guide.md", "spec")
        title_only = [
            c
            for c in chunks
            if c.path.endswith("programmers_guide.md")
            and c.start_line == c.end_line
            and "Controller Module Operations" in c.title
            and "Writing" not in c.title
            and "Reading" not in c.title
        ]
        self.assertFalse(title_only, [c.citation() for c in title_only])
        bodies = [c for c in chunks if "Writing n bytes" in c.title or "Reading n bytes" in c.title]
        self.assertGreaterEqual(len(bodies), 2)
        for c in bodies:
            self.assertGreater(c.tokens, 20)
            self.assertIn("Controller Module Operations", c.title)


class TestPackGaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not INDEX.is_file():
            raise unittest.SkipTest(f"chunk index not found: {INDEX}")
        cls.store = ChunkStore.load(INDEX)

    def _pack(self, query: str):
        return pack_context(self.store, query=query, input_budget=DEFAULT_INPUT_BUDGET)

    def _citations(self, packed) -> list[str]:
        return [item.citation for item in packed.items]

    def test_budgets_unchanged(self):
        packed = self._pack("target clock stretching")
        self.assertEqual(packed.input_budget, 32000)
        self.assertEqual(packed.retrieved_budget, 20000)
        self.assertEqual(packed.reserved_memory_tokens, 6000)
        self.assertEqual(packed.reserved_instruction_tokens, 6000)
        self.assertLessEqual(packed.packed_tokens, packed.retrieved_budget)
        for item in packed.items:
            loc = f"{item.path}:{item.start_line}-{item.end_line}"
            self.assertIn(loc, item.citation)

    def test_stretch_query_includes_too_and_vseq(self):
        packed = self._pack("target clock stretching")
        cites = self._citations(packed)
        joined = "\n".join(cites)
        self.assertTrue(
            any("Bus Timeout or Stretch Timeout" in c for c in cites)
            or any("theory_of_operation.md:315-" in c for c in cites),
            msg=f"ToO Bus/Stretch Timeout still missing:\n{joined}",
        )
        self.assertTrue(
            any("Target Module Stretch Timeout" in c for c in cites)
            or any("theory_of_operation.md:352-" in c for c in cites),
            msg=f"ToO Target Module Stretch Timeout still missing:\n{joined}",
        )
        self.assertTrue(
            any("i2c_host_stretch_timeout_vseq" in c for c in cites),
            msg=f"host stretch timeout vseq still missing:\n{joined}",
        )
        self.assertTrue(
            any("host_mode_clock_stretching" in c for c in cites),
            msg=f"named testplan host_mode_clock_stretching still missing:\n{joined}",
        )

    def test_nack_query_includes_halt_on_nak_testplan(self):
        packed = self._pack("controller NACK handling")
        cites = self._citations(packed)
        joined = "\n".join(cites)
        self.assertTrue(
            any("host_mode_halt_on_nak" in c for c in cites),
            msg=f"named testplan host_mode_halt_on_nak still missing:\n{joined}",
        )
        self.assertTrue(
            any("Controller NACK Handling" in c and "theory_of_operation.md:88-" in c for c in cites),
            msg=f"ToO Controller NACK Handling missing:\n{joined}",
        )


if __name__ == "__main__":
    unittest.main()
