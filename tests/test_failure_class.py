"""C2 preparation: classify sample logs and recall similar failures.

This is not C2. Fixtures are in-repo samples or clearly marked synthetic
public-format hooks, not desensitized real company logs, and must not be
treated as a substitute for C2 calibration.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ingest.logs import (
    classify_parsed_log,
    detect_kind,
    ingest_log,
    parse_log,
    search_similar_failures,
)
from ingest.memory import MemoryStore, reject_waveform
from ingest.pack import DEFAULT_INPUT_BUDGET, MAX_INPUT_BUDGET, pack_context, resolve_budgets
from ingest.store import ChunkStore

REPO = Path(__file__).resolve().parents[1]
SAMPLES = REPO / "data" / "memory" / "samples"
COMPILE_LOG = SAMPLES / "compile" / "vcs_compile_i2c.log"
SIM_LOG = SAMPLES / "sim" / "i2c_target_stretch_timeout.log"
VERDI_LOG = SAMPLES / "verdi" / "i2c_stretch_timeout.failure.txt"
SYNTHETIC_COMPILE = SAMPLES / "compile" / "vcs_compile_error_code.synthetic.log"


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


def _ingest_samples(mem_path: Path, *, include_synthetic: bool = False) -> MemoryStore:
    store = MemoryStore(mem_path)
    paths = [COMPILE_LOG, SIM_LOG, VERDI_LOG]
    if include_synthetic:
        paths.append(SYNTHETIC_COMPILE)
    for path in paths:
        ingest_log(store, path)
    return store


def _is_sim(item) -> bool:
    return "i2c_target_stretch_timeout.log" in item.path


def _is_verdi(item) -> bool:
    return "i2c_stretch_timeout.failure.txt" in item.path or item.path.endswith(
        "i2c_controller_fsm.sv"
    )


def _is_compile_sample(item) -> bool:
    return "vcs_compile_i2c.log" in item.path


class TestFailureClassification(unittest.TestCase):
    def test_samples_get_stable_classes_and_stay_labeled_sample(self):
        sim = classify_parsed_log(parse_log(SIM_LOG))
        verdi = classify_parsed_log(parse_log(VERDI_LOG))
        compile_cls = classify_parsed_log(parse_log(COMPILE_LOG))

        self.assertTrue(sim.sample)
        self.assertTrue(verdi.sample)
        self.assertTrue(compile_cls.sample)
        self.assertEqual(sim.schema, "c2prep.v1")
        self.assertEqual(sim.phase, "sim")
        self.assertEqual(verdi.phase, "debug")
        self.assertEqual(compile_cls.phase, "compile")

        self.assertEqual(sim.test_name, "i2c_target_stretch_timeout")
        self.assertEqual(verdi.test_name, "i2c_target_stretch_timeout")
        self.assertIn("STRETCH_TIMEOUT", sim.event_ids)
        self.assertIn("NACK", sim.event_ids)
        self.assertIn("stretch-timeout", sim.classes)
        self.assertIn("stretch-timeout", verdi.classes)
        self.assertIn("compile-success", compile_cls.classes)
        self.assertNotIn("stretch-timeout", compile_cls.classes)
        self.assertTrue(sim.fingerprint)
        self.assertTrue(verdi.fingerprint)
        self.assertNotEqual(sim.fingerprint, compile_cls.fingerprint)
        self.assertIn("test=i2c_target_stretch_timeout", sim.fingerprint)
        self.assertIn("test=i2c_target_stretch_timeout", verdi.fingerprint)

    def test_ingest_stores_fingerprint_on_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _ingest_samples(Path(tmp) / "c2_prep_fixture_memory.jsonl")
            self.assertGreaterEqual(len(store.items), 3)
            for item in store.items:
                self.assertTrue(item.extras.get("sample"), msg=item.title)
                klass = item.extras.get("failure_class") or {}
                self.assertTrue(klass.get("fingerprint"), msg=item.title)
                self.assertEqual(item.extras.get("failure_fingerprint"), klass["fingerprint"])
                self.assertTrue(klass.get("sample"))
                self.assertTrue(_has_path_line_citation(item), msg=item.citation())


class TestSimilarFailureRecall(unittest.TestCase):
    def test_sim_and_verdi_recall_each_other_compile_is_not_top(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _ingest_samples(Path(tmp) / "c2_prep_fixture_memory.jsonl")

            sim_hits = search_similar_failures(store, path=SIM_LOG, k=8)
            self.assertTrue(sim_hits, "sim log recalled no similar failures")
            for score, item in sim_hits:
                self.assertTrue(_has_path_line_citation(item), msg=item.citation())
                self.assertGreater(score, 0)
            self.assertTrue(
                any(_is_verdi(item) for _, item in sim_hits),
                msg=[item.citation() for _, item in sim_hits],
            )
            self.assertFalse(_is_compile_sample(sim_hits[0][1]), msg=sim_hits[0][1].citation())
            if any(_is_compile_sample(item) for _, item in sim_hits):
                compile_score = max(score for score, item in sim_hits if _is_compile_sample(item))
                verdi_score = max(score for score, item in sim_hits if _is_verdi(item))
                self.assertLess(compile_score, verdi_score)

            verdi_hits = search_similar_failures(store, path=VERDI_LOG, k=8)
            self.assertTrue(verdi_hits, "verdi export recalled no similar failures")
            for _, item in verdi_hits:
                self.assertTrue(_has_path_line_citation(item), msg=item.citation())
            self.assertTrue(
                any(_is_sim(item) for _, item in verdi_hits),
                msg=[item.citation() for _, item in verdi_hits],
            )
            self.assertFalse(_is_compile_sample(verdi_hits[0][1]), msg=verdi_hits[0][1].citation())

            # Query path (no new log) should also prefer the stretch-timeout pair.
            q_hits = store.search_similar("i2c_target_stretch_timeout", k=8)
            self.assertTrue(q_hits)
            paths = " ".join(item.path for _, item in q_hits)
            self.assertIn("i2c_target_stretch_timeout.log", paths)
            self.assertTrue(
                "i2c_stretch_timeout.failure.txt" in paths or "i2c_controller_fsm.sv" in paths,
                msg=paths,
            )
            self.assertFalse(_is_compile_sample(q_hits[0][1]))
            for _, item in q_hits:
                self.assertTrue(_has_path_line_citation(item), msg=item.citation())

    def test_waveform_still_rejected_for_similar_recall(self):
        with tempfile.TemporaryDirectory() as tmp:
            fsdb = Path(tmp) / "dump.fsdb"
            fsdb.write_text("not a real waveform", encoding="utf-8")
            store = MemoryStore(Path(tmp) / "mem.jsonl")
            with self.assertRaises(ValueError) as ctx:
                search_similar_failures(store, path=fsdb)
            self.assertRegex(str(ctx.exception).lower(), r"waveform|\.fsdb")
            with self.assertRaises(ValueError):
                reject_waveform(Path(tmp) / "sim.vpd")


class TestSyntheticCompileHook(unittest.TestCase):
    def test_error_code_and_comma_line_hook_is_synthetic_not_c2(self):
        self.assertTrue(SYNTHETIC_COMPILE.is_file())
        text = SYNTHETIC_COMPILE.read_text(encoding="utf-8")
        self.assertIn("SAMPLE FIXTURE", text)
        self.assertIn("Not C2", text)
        self.assertIn("Error-[INDVAL]", text)
        self.assertIn('"rtl/i2c.sv", line 42', text)

        parsed = parse_log(SYNTHETIC_COMPILE)
        self.assertEqual(detect_kind(text, SYNTHETIC_COMPILE), "vcs_compile")
        self.assertEqual(parsed.kind, "vcs_compile")
        self.assertTrue(parsed.sample_fixture)
        self.assertEqual(parsed.status, "failed")
        self.assertTrue(any(ev.event_id == "INDVAL" for ev in parsed.events))
        locs = [c.loc() for c in parsed.source_citations]
        self.assertTrue(
            any(loc.startswith("rtl/i2c.sv:42") for loc in locs),
            msg=locs,
        )

        klass = classify_parsed_log(parsed)
        self.assertTrue(klass.sample)
        self.assertEqual(klass.phase, "compile")
        self.assertIn("INDVAL", klass.event_ids)
        self.assertIn("compile-error", klass.classes)
        self.assertNotIn("stretch-timeout", klass.classes)

        with tempfile.TemporaryDirectory() as tmp:
            store = _ingest_samples(Path(tmp) / "mem.jsonl", include_synthetic=True)
            written = [it for it in store.items if "vcs_compile_error_code.synthetic.log" in it.path
                       or it.path.endswith("i2c.sv")]
            self.assertTrue(written)
            for item in written:
                self.assertTrue(item.extras.get("sample"))
                self.assertTrue(_has_path_line_citation(item), msg=item.citation())
                rec = item.extras.get("failure_class") or {}
                self.assertEqual(rec.get("schema"), "c2prep.v1")
                self.assertTrue(rec.get("sample"))

            # The synthetic compile hook must not outrank verdi for a stretch-timeout sim.
            hits = search_similar_failures(store, path=SIM_LOG, k=8)
            self.assertTrue(any(_is_verdi(item) for _, item in hits), msg=[i.citation() for _, i in hits])
            self.assertFalse(_is_compile_sample(hits[0][1]) if hits else True)
            self.assertFalse(
                any("vcs_compile_error_code.synthetic.log" in item.path for _, item in hits)
                and hits
                and "vcs_compile_error_code.synthetic.log" in hits[0][1].path
            )


class TestPackSimilarFailures(unittest.TestCase):
    def test_pack_uses_similar_hits_without_raising_budgets(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = _ingest_samples(Path(tmp) / "c2_prep_fixture_memory.jsonl")
            packed = pack_context(
                ChunkStore(),
                query="i2c_target_stretch_timeout",
                memory_store=store,
                memory_k=32,
            )
            input_budget, retrieved, memory, _instruction = resolve_budgets()
            self.assertEqual(input_budget, DEFAULT_INPUT_BUDGET)
            self.assertEqual(DEFAULT_INPUT_BUDGET, 32_000)
            self.assertEqual(MAX_INPUT_BUDGET, 64_000)
            self.assertEqual(packed.input_budget, 32_000)
            self.assertEqual(packed.retrieved_budget, retrieved)
            self.assertEqual(retrieved, 20_000)
            self.assertEqual(packed.reserved_memory_tokens, memory)
            self.assertEqual(memory, 6_000)
            self.assertLessEqual(packed.packed_memory_tokens, memory)
            self.assertGreater(len(packed.memory_items), 0)

            mem_paths = [item.path for item in packed.memory_items]
            self.assertTrue(
                any("i2c_target_stretch_timeout.log" in p for p in mem_paths),
                msg=[item.citation for item in packed.memory_items],
            )
            self.assertTrue(
                any(
                    "i2c_stretch_timeout.failure.txt" in p or p.endswith("i2c_controller_fsm.sv")
                    for p in mem_paths
                ),
                msg=[item.citation for item in packed.memory_items],
            )
            if packed.memory_items and _is_compile_sample(packed.memory_items[0]):
                self.fail(
                    "compile sample was the top packed memory item for a stretch-timeout query: "
                    + packed.memory_items[0].citation
                )
            for item in packed.memory_items:
                self.assertTrue(_has_path_line_citation(item), msg=item.citation)
                loc = f"{item.path}:{item.start_line}-{item.end_line}"
                self.assertIn(loc, packed.memory_text)

    def test_does_not_touch_default_store(self):
        default = REPO / "data" / "memory" / "verif_memory.jsonl"
        before = default.read_bytes() if default.is_file() else None
        with tempfile.TemporaryDirectory() as tmp:
            _ingest_samples(Path(tmp) / "other.jsonl", include_synthetic=True)
        after = default.read_bytes() if default.is_file() else None
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
