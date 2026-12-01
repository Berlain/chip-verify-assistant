"""C1: ingest sample VCS/Verdi text logs and recall them from pack_context."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ingest.logs import detect_kind, ingest_log, parse_log
from ingest.memory import MemoryStore, reject_waveform
from ingest.pack import pack_context
from ingest.store import ChunkStore

REPO = Path(__file__).resolve().parents[1]
SAMPLES = REPO / "data" / "memory" / "samples"
COMPILE_LOG = SAMPLES / "compile" / "vcs_compile_i2c.log"
SIM_LOG = SAMPLES / "sim" / "i2c_target_stretch_timeout.log"
VERDI_LOG = SAMPLES / "verdi" / "i2c_stretch_timeout.failure.txt"


def _has_path_line_citation(item) -> bool:
    path = getattr(item, "path", "") or (item.get("path") if isinstance(item, dict) else "")
    start = getattr(item, "start_line", None)
    end = getattr(item, "end_line", None)
    if isinstance(item, dict):
        start = item.get("start_line")
        end = item.get("end_line")
    citation = getattr(item, "citation", None)
    if callable(citation):
        citation = citation()
    elif isinstance(item, dict):
        citation = item.get("citation") or ""
    if not path or start is None or end is None:
        return False
    if int(start) < 1 or int(end) < int(start):
        return False
    loc = f"{path}:{start}-{end}"
    return loc in (citation or "")


class TestParseSampleLogs(unittest.TestCase):
    def test_detect_three_sample_kinds(self):
        self.assertEqual(parse_log(COMPILE_LOG).kind, "vcs_compile")
        self.assertEqual(parse_log(SIM_LOG).kind, "vcs_sim")
        self.assertEqual(parse_log(VERDI_LOG).kind, "verdi_text")
        self.assertEqual(detect_kind(COMPILE_LOG.read_text(), COMPILE_LOG), "vcs_compile")

    def test_compile_cites_log_when_no_source_line(self):
        parsed = parse_log(COMPILE_LOG)
        self.assertEqual(parsed.tool_name, "vcs compile")
        self.assertTrue(parsed.sample_fixture)
        self.assertIn("i2c_controller_fsm", " ".join(parsed.mentioned_paths + parsed.symbols))
        self.assertTrue(parsed.log_citation)
        self.assertIn("vcs_compile_i2c.log", parsed.log_citation.path)
        self.assertGreaterEqual(parsed.log_citation.start_line, 1)
        self.assertGreaterEqual(parsed.log_citation.end_line, parsed.log_citation.start_line)
        # The sample has module paths but no file:line; do not invent line numbers.
        self.assertEqual(parsed.source_citations, [])

    def test_sim_extracts_test_and_errors(self):
        parsed = parse_log(SIM_LOG)
        self.assertEqual(parsed.tool_name, "vcs sim")
        self.assertEqual(parsed.test_name, "i2c_target_stretch_timeout")
        self.assertEqual(parsed.status, "FAILED")
        self.assertTrue(parsed.sample_fixture)
        ids = {ev.event_id for ev in parsed.events}
        self.assertIn("STRETCH_TIMEOUT", ids)
        self.assertIn("NACK", ids)
        self.assertGreaterEqual(parsed.log_citation.start_line, 6)
        self.assertLessEqual(parsed.log_citation.start_line, 7)

    def test_verdi_extracts_source_window(self):
        parsed = parse_log(VERDI_LOG)
        self.assertEqual(parsed.tool_name, "verdi text")
        self.assertEqual(parsed.test_name, "i2c_target_stretch_timeout")
        self.assertTrue(parsed.sample_fixture)
        locs = [c.loc() for c in parsed.source_citations]
        self.assertIn("rtl/i2c_controller_fsm.sv:160-181", locs)
        self.assertIn("cio_scl_i", parsed.symbols)


class TestWaveformRejection(unittest.TestCase):
    def test_reject_fsdb_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            fsdb = Path(tmp) / "dump.fsdb"
            fsdb.write_text("not a real waveform", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                parse_log(fsdb)
            self.assertRegex(str(ctx.exception).lower(), r"waveform|\.fsdb")
            store = MemoryStore(Path(tmp) / "mem.jsonl")
            with self.assertRaises(ValueError):
                ingest_log(store, fsdb)
            with self.assertRaises(ValueError):
                reject_waveform(Path(tmp) / "sim.vpd")
            with self.assertRaises(ValueError):
                store.write("tool_result", "no", "waves/top.vcd", 1, 1)


class TestIngestAndPackRecall(unittest.TestCase):
    """C1 pass bar: after ingest, pack for the same failure recalls cited log entries."""

    def _ingest_samples(self, mem_path: Path) -> MemoryStore:
        store = MemoryStore(mem_path)
        written = []
        for path in (COMPILE_LOG, SIM_LOG, VERDI_LOG):
            written.extend(ingest_log(store, path))
        self.assertGreaterEqual(len(written), 3)
        for item in written:
            self.assertEqual(item.memory_type, "tool_result")
            self.assertTrue(item.extras.get("sample"), msg=item.title)
            self.assertTrue(_has_path_line_citation(item), msg=item.citation())
        return store

    def test_search_and_pack_recall_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = self._ingest_samples(Path(tmp) / "c1_fixture_memory.jsonl")

            hits = store.search("i2c_target_stretch_timeout", k=8)
            self.assertTrue(hits, "memory_search returned no hits for the test name")
            hit_paths = " ".join(item.path for _, item in hits)
            self.assertIn("i2c_target_stretch_timeout.log", hit_paths)
            self.assertTrue(
                "i2c_stretch_timeout.failure.txt" in hit_paths
                or "i2c_controller_fsm.sv" in hit_paths,
                msg=hit_paths,
            )
            for _, item in hits:
                self.assertTrue(_has_path_line_citation(item), msg=item.citation())

            packed = pack_context(
                ChunkStore(),
                query="i2c_target_stretch_timeout",
                memory_store=store,
                memory_k=32,
            )
            self.assertGreater(len(packed.memory_items), 0, "packed memory bucket was empty")
            mem_paths = [item.path for item in packed.memory_items]
            mem_cites = [item.citation for item in packed.memory_items]
            self.assertTrue(
                any("i2c_target_stretch_timeout.log" in p for p in mem_paths),
                msg=f"sim log not recalled in pack memory bucket: {mem_cites}",
            )
            self.assertTrue(
                any(
                    "i2c_stretch_timeout.failure.txt" in p or p.endswith("i2c_controller_fsm.sv")
                    for p in mem_paths
                ),
                msg=f"verdi log/source window not recalled in pack memory bucket: {mem_cites}",
            )
            for item in packed.memory_items:
                self.assertTrue(
                    _has_path_line_citation(item),
                    msg=f"packed memory item missing path:line citation: {item}",
                )
                loc = f"{item.path}:{item.start_line}-{item.end_line}"
                self.assertIn(loc, packed.memory_text)

            # A second relevant query used in the plan (stretch timeout) must also pack cites.
            packed2 = pack_context(
                ChunkStore(),
                query="stretch timeout",
                memory_store=store,
                memory_k=32,
            )
            self.assertGreater(len(packed2.memory_items), 0)
            self.assertTrue(
                any("i2c_target_stretch_timeout.log" in it.path for it in packed2.memory_items)
                or any("stretch" in it.citation.lower() for it in packed2.memory_items),
                msg=[it.citation for it in packed2.memory_items],
            )
            for item in packed2.memory_items:
                self.assertTrue(_has_path_line_citation(item), msg=item.citation)

            compile_hits = store.search("i2c_controller_fsm compile", k=8)
            self.assertTrue(
                any("vcs_compile_i2c.log" in item.path for _, item in compile_hits),
                msg=[item.citation() for _, item in compile_hits],
            )

    def test_does_not_touch_default_store(self):
        default = REPO / "data" / "memory" / "verif_memory.jsonl"
        before = default.read_bytes() if default.is_file() else None
        with tempfile.TemporaryDirectory() as tmp:
            self._ingest_samples(Path(tmp) / "other.jsonl")
        after = default.read_bytes() if default.is_file() else None
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
