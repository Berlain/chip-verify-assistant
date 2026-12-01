"""Stepwise evidence gathering: follow-up packs for weak lexical-match gaps."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ingest.chunk import Chunk, estimate_tokens
from ingest.pack import DEFAULT_INPUT_BUDGET, pack_context
from ingest.stepwise import (
    DEFAULT_MAX_FOLLOWUPS,
    extract_followup_cues,
    pack_context_stepwise,
    select_followup_queries,
)
from ingest.store import ChunkStore

REPO = Path(__file__).resolve().parents[1]
INDEX = REPO / "data" / "index" / "i2c_chunks.jsonl"


def _chunk(chunk_id: str, path: str, title: str, text: str, source_type: str = "spec", start: int = 1) -> Chunk:
    lines = text.count("\n") + 1
    return Chunk(
        chunk_id=chunk_id,
        source_type=source_type,
        path=path,
        title=title,
        start_line=start,
        end_line=start + lines - 1,
        text=text,
        tokens=estimate_tokens(text),
        symbols=[],
        extras={},
    )


def _citations(items) -> list[str]:
    return [item.citation for item in items]


class TestCueDerivation(unittest.TestCase):
    def test_followup_reaches_weak_lexical_neighbor(self):
        """A first pack that only mentions a register should unlock that register's own slice."""
        interrupt = _chunk(
            "too-irq",
            "doc/theory_of_operation.md",
            "Interrupts > Controller Module",
            "If SCL is stretched longer than [`TIMEOUT_CTRL.VAL`](registers.md#timeout_ctrl) "
            "this will cause the stretch timeout interrupt to be asserted.",
            start=360,
        )
        register = _chunk(
            "timeout-ctrl",
            "doc/registers.md",
            "Registers > TIMEOUT_CTRL",
            "## TIMEOUT_CTRL\nI2C clock stretching and bus timeout control. "
            "Enable the feature with TIMEOUT_CTRL.EN and set TIMEOUT_CTRL.VAL.",
            start=574,
        )
        unrelated = _chunk(
            "fifo",
            "doc/registers.md",
            "Registers > FDATA",
            "## FDATA\nFormat FIFO data write port used to enqueue start and stop indicators.",
            start=200,
        )
        store = ChunkStore()
        store.add([interrupt, register, unrelated])

        query = "cio_scl_i controller FSM"
        first = pack_context(store, query=query, input_budget=DEFAULT_INPUT_BUDGET)
        self.assertTrue(
            any("TIMEOUT_CTRL.VAL" in (it.text or "") or "timeout_ctrl" in (it.text or "") for it in first.items),
            msg="fixture first pack should mention TIMEOUT_CTRL in evidence",
        )
        first_ids = {it.chunk_id for it in first.items}
        self.assertNotIn("timeout-ctrl", first_ids, "register slice must not be stuffed into the first pack")

        stepwise = pack_context_stepwise(store, query=query, input_budget=DEFAULT_INPUT_BUDGET)
        self.assertEqual([it.chunk_id for it in stepwise.first.items], [it.chunk_id for it in first.items])
        self.assertEqual(stepwise.first.retrieved_budget, 20000)
        self.assertEqual(stepwise.first.input_budget, 32000)
        follow_ids = {it.chunk_id for it in stepwise.all_new_followup_items()}
        self.assertIn("timeout-ctrl", follow_ids)
        self.assertTrue(
            any(step.query and "TIMEOUT_CTRL" in step.query.upper() for step in stepwise.steps[1:]),
            msg=f"expected a TIMEOUT_CTRL follow-up, got {[s.query for s in stepwise.steps]}",
        )
        for step in stepwise.steps:
            self.assertEqual(step.packed.retrieved_budget, 20000)
            self.assertLessEqual(step.packed.packed_tokens, step.packed.retrieved_budget)
            for item in step.packed.items:
                loc = f"{item.path}:{item.start_line}-{item.end_line}"
                self.assertIn(loc, item.citation)

    def test_empty_query_rejected(self):
        with self.assertRaises(ValueError):
            pack_context_stepwise(ChunkStore(), query="")


class TestI2CPackRecallGaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not INDEX.is_file():
            raise unittest.SkipTest(f"chunk index not found: {INDEX}")
        cls.store = ChunkStore.load(INDEX)

    def _stepwise(self, query: str):
        return pack_context_stepwise(
            self.store,
            query=query,
            input_budget=DEFAULT_INPUT_BUDGET,
            memory_store=None,
        )

    def _first_ids(self, stepwise) -> set[str]:
        return {item.chunk_id for item in stepwise.first.items}

    def test_first_pack_matches_single_shot_and_keeps_budget(self):
        query = "cio_scl_i controller FSM"
        single = pack_context(self.store, query=query, input_budget=DEFAULT_INPUT_BUDGET)
        stepwise = self._stepwise(query)
        self.assertEqual(single.input_budget, 32000)
        self.assertEqual(single.retrieved_budget, 20000)
        self.assertEqual(stepwise.first.input_budget, single.input_budget)
        self.assertEqual(stepwise.first.retrieved_budget, single.retrieved_budget)
        self.assertEqual(stepwise.first.packed_tokens, single.packed_tokens)
        self.assertEqual(
            [item.chunk_id for item in stepwise.first.items],
            [item.chunk_id for item in single.items],
        )
        self.assertEqual(stepwise.steps[0].query, query)
        self.assertEqual(stepwise.steps[0].reason, "original query")
        self.assertLessEqual(len(stepwise.steps) - 1, DEFAULT_MAX_FOLLOWUPS)
        for step in stepwise.steps:
            self.assertEqual(step.packed.retrieved_budget, 20000)
            self.assertEqual(step.packed.input_budget, 32000)
            self.assertLessEqual(step.packed.packed_tokens, 20000)
            self.assertEqual(step.packed.reserved_memory_tokens, 6000)
            self.assertEqual(step.packed.reserved_instruction_tokens, 6000)

    def test_task2_gaps_reached_on_followup_not_stuffed_into_first(self):
        query = "cio_scl_i controller FSM"
        stepwise = self._stepwise(query)
        first_cites = _citations(stepwise.first.items)
        first_joined = "\n".join(first_cites)

        def in_first(pred) -> bool:
            return any(pred(item) for item in stepwise.first.items)

        def in_followups(pred) -> list[str]:
            hits = []
            for step in stepwise.steps[1:]:
                for item in step.new_items:
                    if pred(item):
                        hits.append(f"step {step.step} ({step.query}): {item.citation}")
            return hits

        stretch_vseq = lambda it: "i2c_host_stretch_timeout_vseq" in it.citation
        timing_algo = lambda it: "Timing Parameter Tuning" in it.citation
        timeout_ctrl = lambda it: (
            "TIMEOUT_CTRL" in it.citation
            and "registers.md" in it.path
            and "HOST_TIMEOUT" not in it.citation
            and "TARGET_TIMEOUT" not in it.citation
            and "NACK_HANDLER" not in it.citation
        )

        self.assertFalse(in_first(stretch_vseq), f"stretch vseq stuffed into first pack:\n{first_joined}")
        self.assertFalse(in_first(timing_algo), f"timing algorithm stuffed into first pack:\n{first_joined}")
        self.assertFalse(in_first(timeout_ctrl), f"TIMEOUT_CTRL block stuffed into first pack:\n{first_joined}")

        self.assertTrue(in_followups(stretch_vseq), f"stretch vseq not reached on a follow-up:\n{stepwise.summary()}")
        self.assertTrue(in_followups(timing_algo), f"timing algorithm not reached on a follow-up:\n{self._trail(stepwise)}")
        self.assertTrue(in_followups(timeout_ctrl), f"TIMEOUT_CTRL block not reached on a follow-up:\n{self._trail(stepwise)}")

        # Real index citations, including the field block and vseq body.
        follow_cites = [item.citation for item in stepwise.all_new_followup_items()]
        self.assertTrue(
            any("i2c_host_stretch_timeout_vseq.sv" in c for c in follow_cites),
            follow_cites,
        )
        self.assertTrue(
            any("programmers_guide.md:" in c and "Timing Parameter Tuning" in c for c in follow_cites),
            follow_cites,
        )
        self.assertTrue(
            any("registers.md:" in c and "TIMEOUT_CTRL" in c for c in follow_cites),
            follow_cites,
        )
        self._assert_trail(stepwise)

    def test_task3_writing_reading_bytes_reached_on_followup_not_stuffed(self):
        query = "controller NACK handling"
        stepwise = self._stepwise(query)
        first_cites = "\n".join(_citations(stepwise.first.items))

        def writing(it) -> bool:
            return it.path.endswith("programmers_guide.md") and it.start_line <= 127 and it.end_line >= 116

        def reading(it) -> bool:
            return it.path.endswith("programmers_guide.md") and it.start_line <= 145 and it.end_line >= 129

        self.assertFalse(any(writing(it) for it in stepwise.first.items), first_cites)
        self.assertFalse(any(reading(it) for it in stepwise.first.items), first_cites)

        writing_hits = [
            item.citation
            for step in stepwise.steps[1:]
            for item in step.new_items
            if writing(item)
        ]
        reading_hits = [
            item.citation
            for step in stepwise.steps[1:]
            for item in step.new_items
            if reading(item)
        ]
        self.assertTrue(writing_hits, f"Writing n bytes not reached:\n{self._trail(stepwise)}")
        self.assertTrue(reading_hits, f"Reading n bytes not reached:\n{self._trail(stepwise)}")
        self.assertTrue(any("programmers_guide.md:116-127" in c for c in writing_hits), writing_hits)
        self.assertTrue(any("programmers_guide.md:129-145" in c for c in reading_hits), reading_hits)
        # Follow-up should be derived from CONTROLLER_HALT / controller_halt in first evidence.
        follow_queries = " ".join(step.query for step in stepwise.steps[1:])
        self.assertIn("HALT", follow_queries.upper(), follow_queries)
        self._assert_trail(stepwise)

    def test_followup_items_are_deduplicated(self):
        stepwise = self._stepwise("cio_scl_i controller FSM")
        first_ids = self._first_ids(stepwise)
        seen = set(first_ids)
        for step in stepwise.steps[1:]:
            new_ids = [item.chunk_id for item in step.new_items]
            overlap = set(new_ids) & seen
            self.assertFalse(overlap, f"step {step.step} repeated {overlap}")
            seen.update(new_ids)

    def test_task2_cues_include_documented_terms(self):
        first = pack_context(
            self.store,
            query="cio_scl_i controller FSM",
            input_budget=DEFAULT_INPUT_BUDGET,
        )
        cues = extract_followup_cues(first, "cio_scl_i controller FSM")
        selected = select_followup_queries(cues)
        queries = " ".join(cue.query for cue in selected).upper()
        self.assertIn("TIMEOUT_CTRL", queries)
        self.assertTrue("TIMING0" in queries or "TIMING" in queries, queries)
        # Sources must point back at first-pack citations, not invented docs.
        first_cites = set(_citations(first.items))
        for cue in selected:
            self.assertTrue(cue.sources, cue)
            self.assertTrue(set(cue.sources) <= first_cites, cue.sources)

    def _trail(self, stepwise) -> str:
        lines = [f"original: {stepwise.original_query}"]
        for step in stepwise.steps:
            lines.append(f"step {step.step}: {step.query} ({step.reason})")
            for item in step.new_items[:8]:
                lines.append(f"  + {item.citation}")
            if len(step.new_items) > 8:
                lines.append(f"  ... {len(step.new_items) - 8} more new items")
        return "\n".join(lines)

    def _assert_trail(self, stepwise) -> None:
        trail = stepwise.trail()
        self.assertGreaterEqual(len(trail), 2)
        self.assertEqual(trail[0]["query"], stepwise.original_query)
        self.assertEqual(trail[0]["step"], 1)
        for row in trail:
            self.assertIn("query", row)
            self.assertIn("citations", row)
            self.assertIn("new_citations", row)
            self.assertIn("reason", row)
            for cite in row["citations"] + row["new_citations"]:
                self.assertIn(":", cite)
                self.assertRegex(cite, r":\d+-\d+")


class TestStepwiseMemoryOptional(unittest.TestCase):
    def test_memory_hits_can_seed_followup_cues(self):
        from ingest.memory import MemoryStore

        spec = _chunk(
            "nack-too",
            "doc/theory_of_operation.md",
            "Target NACK Handling",
            "If the 9th bit is a NACK, software should inspect the NACK handling status.",
            start=88,
        )
        guide = _chunk(
            "write-n",
            "doc/programmers_guide.md",
            "Controller Module Operations > Writing n bytes to a device:",
            "### Writing n bytes\nIf INTR_STATE.CONTROLLER_HALT is 1, check CONTROLLER_EVENTS "
            "and reset the FMT FIFO.",
            start=116,
        )
        store = ChunkStore()
        store.add([spec, guide])
        with tempfile.TemporaryDirectory() as tmp:
            mem = MemoryStore(Path(tmp) / "mem.jsonl")
            mem.write(
                "conclusion",
                "Clear the halt by writing CONTROLLER_EVENTS after a NACK; see CONTROLLER_HALT.",
                "doc/theory_of_operation.md",
                88,
                110,
                title="Software recovers from controller_halt via CONTROLLER_EVENTS",
                tags=["nack"],
                symbols=["CONTROLLER_HALT", "CONTROLLER_EVENTS"],
            )
            first = pack_context(
                store,
                query="NACK handling status",
                memory_store=mem,
            )
            self.assertTrue(first.memory_items)
            self.assertFalse(any(it.chunk_id == "write-n" for it in first.items))
            stepwise = pack_context_stepwise(
                store,
                query="NACK handling status",
                memory_store=mem,
            )
            follow_ids = {it.chunk_id for it in stepwise.all_new_followup_items()}
            self.assertIn("write-n", follow_ids)
            self.assertFalse(any(it.chunk_id == "write-n" for it in stepwise.first.items))


if __name__ == "__main__":
    unittest.main()
