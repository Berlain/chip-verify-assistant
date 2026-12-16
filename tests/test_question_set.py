"""A2 injected-bug question set tests (design section 4).

Static contract tests run everywhere; the validity gate (golden
pass, mutant fail twice with a stable signature) runs for real when
Icarus is present and skips with an explicit reason otherwise (CI
has no EDA tools until ci-opensim.yml is pasted in).
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from simrun import SimError  # noqa: E402
from simrun.questions import (  # noqa: E402
    check_completeness,
    load_question_set,
    materialize,
    validate_set,
)

ROOT = Path(__file__).resolve().parents[1]


class QuestionSetStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qset = load_question_set(ROOT)

    def test_counts_and_levels(self):
        check_completeness(self.qset)
        self.assertEqual(len(self.qset.questions), 18)
        for level in (1, 2, 3):
            self.assertEqual(len(self.qset.by_level(level)), 6)
        modules = {q.module for q in self.qset.questions}
        self.assertEqual(modules, {"prog_counter", "sync_fifo", "uart"})

    def test_log_policy_contract(self):
        for question in self.qset.questions:
            if question.level >= 2:
                self.assertEqual(question.log_policy, "sanitized",
                                 question.id)
            else:
                self.assertIn(question.log_policy,
                              ("raw", "sanitized"), question.id)

    def test_mutation_kinds_cover_design_list(self):
        kinds = {self.qset.mutations[q.mutation].kind
                 for q in self.qset.questions}
        for expected in ("off_by_one", "missing_clear", "priority",
                         "width_truncation", "handshake",
                         "pointer_wrap", "bit_order", "missing_check"):
            self.assertIn(expected, kinds)

    def test_materialize_never_copies_evaluator_files(self):
        question = self.qset.questions[0]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "work"
            materialize(self.qset, question, dest, mutated=True)
            copied = {str(p.relative_to(dest))
                      for p in dest.rglob("*") if p.is_file()}
            self.assertNotIn("questions/manifest.toml", copied)
            self.assertNotIn("questions/mutations.toml", copied)
            module = self.qset.modules[question.module]
            self.assertIn(module.spec, copied)
            self.assertIn(module.rtl, copied)
            self.assertIn(module.tb, copied)
            mutated = (dest / module.rtl).read_text(encoding="utf-8")
            golden = (ROOT / module.rtl).read_text(encoding="utf-8")
            self.assertNotEqual(mutated, golden)

    def _broken_set(self, mutate_manifest=None, mutate_mutations=None):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        root = Path(tmp)
        shutil.copytree(ROOT / "questions", root / "questions")
        if mutate_manifest:
            path = root / "questions" / "manifest.toml"
            path.write_text(mutate_manifest(
                path.read_text(encoding="utf-8")), encoding="utf-8")
        if mutate_mutations:
            path = root / "questions" / "mutations.toml"
            path.write_text(mutate_mutations(
                path.read_text(encoding="utf-8")), encoding="utf-8")
        return root

    def test_l2_raw_log_policy_rejected(self):
        root = self._broken_set(mutate_manifest=lambda text: text.replace(
            'id = "counter-l2-prescale-late"\nmodule = "prog_counter"\n'
            'level = 2\nlog_policy = "sanitized"',
            'id = "counter-l2-prescale-late"\nmodule = "prog_counter"\n'
            'level = 2\nlog_policy = "raw"', 1))
        with self.assertRaisesRegex(SimError, "sanitized"):
            load_question_set(root)

    def test_missing_log_policy_rejected(self):
        root = self._broken_set(mutate_manifest=lambda text: text.replace(
            'level = 1\nlog_policy = "raw"\nmutation = '
            '"counter-overflow-compare-fe"',
            'level = 1\nmutation = "counter-overflow-compare-fe"', 1))
        with self.assertRaisesRegex(SimError, "log_policy"):
            load_question_set(root)

    def test_unknown_mutation_rejected(self):
        root = self._broken_set(mutate_manifest=lambda text: text.replace(
            'mutation = "counter-overflow-compare-fe"',
            'mutation = "no-such-mutation"', 1))
        with self.assertRaisesRegex(SimError, "unknown mutation"):
            load_question_set(root)

    def test_non_unique_find_rejected(self):
        root = self._broken_set(mutate_mutations=lambda text: text.replace(
            'find = "count_o == 4\'d8"', 'find = "count_o"', 1))
        with self.assertRaisesRegex(SimError, "exactly 1"):
            load_question_set(root)

    def test_leak_word_in_spec_rejected(self):
        root = self._broken_set()
        spec = root / "questions" / "uart" / "spec.md"
        spec.write_text(spec.read_text(encoding="utf-8")
                        + "\nThe mutation is in the TX path.\n",
                        encoding="utf-8")
        with self.assertRaisesRegex(SimError, "leak"):
            load_question_set(root)


@unittest.skipUnless(shutil.which("iverilog"),
                     "iverilog not on PATH; validity gate not run "
                     "(CI gets EDA tools via ci-opensim.yml)")
class QuestionSetValidityGateTests(unittest.TestCase):
    def test_all_questions_valid(self):
        qset = load_question_set(ROOT)
        with tempfile.TemporaryDirectory() as tmp:
            report = validate_set(qset, Path(tmp) / "work",
                                  tool="icarus")
        self.assertEqual(report["total"], 18)
        bad = [q["id"] for q in report["questions"] if not q["ok"]]
        self.assertEqual(bad, [], f"invalid questions: {bad}")
        for level in ("L1", "L2", "L3"):
            self.assertEqual(report["by_level"][level],
                             {"total": 6, "ok": 6})


if __name__ == "__main__":
    unittest.main()
