"""Injected-bug question set (debug-loop design section 4, step A2).

The set lives in ``questions/``: per-module spec + golden RTL +
self-checking testbench (model-visible material), plus two
evaluator-side files that must never reach the model:

- ``questions/manifest.toml`` -- modules and questions (level,
  ``log_policy``, patch whitelist directory);
- ``questions/mutations.toml`` -- single-point find/replace mutations
  against the golden RTL. Mutated RTL is generated only inside an
  evaluator work copy, never committed.

Validity gate (design 4.2): a question counts only if the golden RTL
passes its testbench and the mutated RTL fails it, with the same
failure signature on two runs (review H6). ``log_policy`` is
mandatory per question and L2/L3 must be ``sanitized`` (review H7);
the loader rejects missing policies and L2/L3 ``raw``.

CLI: ``python -m simrun.questions --validate [--tool icarus]`` runs
the full gate and prints a per-question report (exit 0/1).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .registry import SimError, load_registry, resolve_under_root
from .runner import SimRequest, run_sim

LEVELS = (1, 2, 3)
# Words that would leak the evaluation setup into model-visible text.
_LEAK_WORDS = ("mutation", "mutant", "injected bug", "golden rtl")


@dataclass(frozen=True)
class QuestionModule:
    id: str
    spec: str
    rtl: str
    tb: str
    top: str
    patch_dir: str


@dataclass(frozen=True)
class Mutation:
    id: str
    kind: str
    file: str
    find: str
    replace: str


@dataclass(frozen=True)
class Question:
    id: str
    module: str
    level: int
    log_policy: str
    mutation: str


@dataclass(frozen=True)
class QuestionSet:
    root: Path
    version: int
    modules: Mapping[str, QuestionModule]
    mutations: Mapping[str, Mutation]
    questions: tuple[Question, ...]

    def by_level(self, level: int) -> list[Question]:
        return [q for q in self.questions if q.level == level]


def _toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise SimError(f"question set file not found: {path}")
    try:
        import tomllib
    except ModuleNotFoundError as exc:
        raise SimError(
            "question set needs tomllib (Python 3.11+)") from exc
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SimError(f"{path}: invalid TOML ({exc})") from exc


def _require_str(table: Mapping[str, Any], field_name: str,
                 where: str) -> str:
    value = table.get(field_name)
    if not isinstance(value, str) or not value.strip():
        raise SimError(f"{where}.{field_name}: required non-empty string")
    return value.strip()


def load_question_set(root: Path | str,
                      questions_dir: str = "questions") -> QuestionSet:
    """Load and statically validate manifest + mutations.

    Static checks (no simulation): ids unique, references resolve,
    levels/log_policy per H7, patch whitelist covers the mutated
    file, mutation find occurs exactly once in the golden RTL, and
    model-visible spec/testbench text carries no leak words, mutation
    ids.
    """
    project_root = Path(root).resolve()
    qdir = project_root / questions_dir
    manifest = _toml(qdir / "manifest.toml")
    mutations_doc = _toml(qdir / "mutations.toml")
    version = manifest.get("version")
    if version != 1:
        raise SimError(f"manifest.version: expected 1, got {version!r}")

    modules: dict[str, QuestionModule] = {}
    for raw in manifest.get("modules") or []:
        where = f"manifest.modules[{raw.get('id')!r}]"
        module = QuestionModule(
            id=_require_str(raw, "id", where),
            spec=_require_str(raw, "spec", where),
            rtl=_require_str(raw, "rtl", where),
            tb=_require_str(raw, "tb", where),
            top=_require_str(raw, "top", where),
            patch_dir=_require_str(raw, "patch_dir", where),
        )
        if module.id in modules:
            raise SimError(f"duplicate module id: {module.id}")
        for rel in (module.spec, module.rtl, module.tb):
            path = resolve_under_root(project_root, rel, where)
            if not path.is_file():
                raise SimError(f"{where}: file not found: {rel}")
        rtl_dir = str(Path(module.rtl).parent)
        if module.patch_dir != rtl_dir:
            raise SimError(
                f"{where}.patch_dir {module.patch_dir!r} must be the "
                f"RTL directory {rtl_dir!r} (patch whitelist, H3)")
        modules[module.id] = module
    if not modules:
        raise SimError("manifest: at least one [[modules]] entry required")

    mutations: dict[str, Mutation] = {}
    for raw in mutations_doc.get("mutations") or []:
        where = f"mutations[{raw.get('id')!r}]"
        mutation = Mutation(
            id=_require_str(raw, "id", where),
            kind=_require_str(raw, "kind", where),
            file=_require_str(raw, "file", where),
            find=_require_str(raw, "find", where),
            replace=_require_str(raw, "replace", where),
        )
        if mutation.id in mutations:
            raise SimError(f"duplicate mutation id: {mutation.id}")
        if mutation.find == mutation.replace:
            raise SimError(f"{where}: find and replace are identical")
        mutations[mutation.id] = mutation

    questions: list[Question] = []
    seen: set[str] = set()
    for raw in manifest.get("questions") or []:
        where = f"manifest.questions[{raw.get('id')!r}]"
        qid = _require_str(raw, "id", where)
        if qid in seen:
            raise SimError(f"duplicate question id: {qid}")
        seen.add(qid)
        module_id = _require_str(raw, "module", where)
        if module_id not in modules:
            raise SimError(f"{where}.module: unknown module {module_id!r}")
        level = raw.get("level")
        if level not in LEVELS:
            raise SimError(f"{where}.level: expected one of {LEVELS}, "
                           f"got {level!r}")
        # H7: log_policy is mandatory; L2/L3 must be sanitized.
        log_policy = raw.get("log_policy")
        if log_policy not in ("raw", "sanitized"):
            raise SimError(
                f"{where}.log_policy: required, expected raw|sanitized, "
                f"got {log_policy!r}")
        if level >= 2 and log_policy != "sanitized":
            raise SimError(
                f"{where}.log_policy: L{level} questions must use "
                "sanitized logs (H7 log-channel leak)")
        mutation_id = _require_str(raw, "mutation", where)
        if mutation_id not in mutations:
            raise SimError(
                f"{where}.mutation: unknown mutation {mutation_id!r}")
        module = modules[module_id]
        mutation = mutations[mutation_id]
        if mutation.file != module.rtl:
            raise SimError(
                f"{where}: mutation {mutation_id} targets "
                f"{mutation.file}, not module {module_id} RTL "
                f"{module.rtl} (patch whitelist, H3)")
        questions.append(Question(id=qid, module=module_id, level=level,
                                  log_policy=log_policy,
                                  mutation=mutation_id))
    if not questions:
        raise SimError("manifest: at least one [[questions]] entry required")

    # Mutation applicability + leak checks against model-visible text.
    for question in questions:
        module = modules[question.module]
        mutation = mutations[question.mutation]
        golden = (project_root / module.rtl).read_text(encoding="utf-8")
        hits = golden.count(mutation.find)
        if hits != 1:
            raise SimError(
                f"mutation {mutation.id}: find occurs {hits} times in "
                f"{module.rtl}, expected exactly 1")
        for rel in (module.spec, module.tb):
            text = (project_root / rel).read_text(encoding="utf-8")
            lowered = text.lower()
            for word in _LEAK_WORDS:
                if word in lowered:
                    raise SimError(
                        f"{rel}: model-visible text contains leak word "
                        f"{word!r}")
            # Mutation ids must not appear; find/replace strings are
            # ordinary RTL/spec phrasing and are not checked here.
            if mutation.id in text:
                raise SimError(
                    f"{rel}: model-visible text leaks mutation id "
                    f"{mutation.id}")
    return QuestionSet(root=project_root, version=version,
                       modules=modules, mutations=mutations,
                       questions=tuple(questions))


def check_completeness(qset: QuestionSet, *, min_total: int = 12,
                       min_per_level: int = 4) -> None:
    """Design 4.2/4.4 sizing: >=12 questions, each level populated."""
    if len(qset.questions) < min_total:
        raise SimError(
            f"question set has {len(qset.questions)} questions, "
            f"design requires >= {min_total}")
    for level in LEVELS:
        count = len(qset.by_level(level))
        if count < min_per_level:
            raise SimError(
                f"level L{level} has {count} questions, design "
                f"requires >= {min_per_level}")


def materialize(qset: QuestionSet, question: Question, dest: Path,
                *, mutated: bool) -> Path:
    """Copy model-visible material into ``dest``; optionally mutate.

    Layout mirrors the repo paths so citations stay meaningful:
    ``<dest>/questions/<module>/{spec.md,rtl/...,tb/...}`` plus a
    generated ``configs/regress.toml`` registering one case. Returns
    the registry path. The manifest/mutations files are never copied.
    """
    module = qset.modules[question.module]
    dest = Path(dest).resolve()
    for rel in (module.spec, module.rtl, module.tb):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(qset.root / rel, target)
    if mutated:
        mutation = qset.mutations[question.mutation]
        rtl_path = dest / module.rtl
        text = rtl_path.read_text(encoding="utf-8")
        if text.count(mutation.find) != 1:
            raise SimError(
                f"mutation {mutation.id}: find not unique in work copy")
        rtl_path.write_text(text.replace(mutation.find,
                                         mutation.replace),
                            encoding="utf-8")
    registry_path = dest / "configs" / "regress.toml"
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text(
        "[limits]\ntimeout_cap_s = 120\n\n"
        f"[cases.{question.module}]\n"
        f'sources = ["{module.rtl}", "{module.tb}"]\n\n'
        f"[cases.{question.module}.tests.golden]\n"
        'tool = "icarus"\n'
        f'top = "{module.top}"\n'
        f'test = "{module.top}"\n'
        "timeout_cap_s = 60\n"
        f'log_policy = "{question.log_policy}"\n',
        encoding="utf-8")
    return registry_path


def validate_question(qset: QuestionSet, question: Question,
                      work_root: Path, *, tool: str = "icarus") -> dict:
    """Validity gate for one question (golden pass, mutant fail x2).

    ``tool`` selects the simulator by rewriting the generated
    registry; only icarus/verilator make sense for these testbenches.
    """
    if tool not in ("icarus", "verilator"):
        raise SimError(f"validate tool must be icarus|verilator, "
                       f"got {tool!r}")
    module = qset.modules[question.module]
    runs: dict[str, Any] = {}
    for label, mutated, repeats in (("golden", False, 1),
                                    ("mutant", True, 2)):
        dest = Path(work_root) / question.id / label
        registry_path = materialize(qset, question, dest,
                                    mutated=mutated)
        if tool != "icarus":
            text = registry_path.read_text(encoding="utf-8")
            registry_path.write_text(
                text.replace('tool = "icarus"', f'tool = "{tool}"'),
                encoding="utf-8")
        registry = load_registry(registry_path, dest)
        results = []
        for _ in range(repeats):
            result = run_sim(
                SimRequest(case_id=module.id, test_id="golden"),
                registry=registry, work_root=dest / "simrun")
            results.append(result)
        runs[label] = results
    golden = runs["golden"][0]
    mutants = runs["mutant"]
    signatures = [r.signature for r in mutants]
    ok = (golden.status == "pass"
          and all(r.status == "fail" for r in mutants)
          and signatures[0] is not None
          and signatures[0] == signatures[1])
    return {
        "id": question.id,
        "module": question.module,
        "level": question.level,
        "log_policy": question.log_policy,
        "mutation": question.mutation,
        "kind": qset.mutations[question.mutation].kind,
        "golden_status": golden.status,
        "mutant_statuses": [r.status for r in mutants],
        "signatures": signatures,
        "signature_stable": signatures[0] == signatures[1]
        and signatures[0] is not None,
        "ok": ok,
    }


def validate_set(qset: QuestionSet, work_root: Path, *,
                 tool: str = "icarus") -> dict:
    check_completeness(qset)
    reports = [validate_question(qset, q, work_root, tool=tool)
               for q in qset.questions]
    by_level: dict[str, dict[str, int]] = {}
    for report in reports:
        bucket = by_level.setdefault(f"L{report['level']}",
                                     {"total": 0, "ok": 0})
        bucket["total"] += 1
        bucket["ok"] += int(report["ok"])
    return {
        "version": qset.version,
        "tool": tool,
        "total": len(reports),
        "ok": sum(int(r["ok"]) for r in reports),
        "by_level": by_level,
        "questions": reports,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate the injected-bug question set")
    parser.add_argument("--root", default=".",
                        help="project root (default: cwd)")
    parser.add_argument("--validate", action="store_true",
                        help="run the golden/mutant validity gate")
    parser.add_argument("--tool", default="icarus",
                        choices=("icarus", "verilator"))
    parser.add_argument("--work-dir", default="data/questions-validate",
                        help="work copies + sim dirs (not versioned)")
    parser.add_argument("--json", action="store_true",
                        help="print the full report as JSON")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        qset = load_question_set(root)
        check_completeness(qset)
        if not args.validate:
            print(f"question set v{qset.version}: "
                  f"{len(qset.questions)} questions "
                  f"(L1={len(qset.by_level(1))} "
                  f"L2={len(qset.by_level(2))} "
                  f"L3={len(qset.by_level(3))}), static checks ok")
            return 0
        work_root = Path(args.work_dir)
        if not work_root.is_absolute():
            work_root = root / work_root
        report = validate_set(qset, work_root, tool=args.tool)
    except SimError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        for item in report["questions"]:
            mark = "ok " if item["ok"] else "BAD"
            print(f"{mark} {item['id']} L{item['level']} "
                  f"{item['log_policy']} golden={item['golden_status']} "
                  f"mutant={','.join(item['mutant_statuses'])} "
                  f"signature_stable={item['signature_stable']}")
        print(f"{report['ok']}/{report['total']} questions valid "
              f"(tool={report['tool']})")
    return 0 if report["ok"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
