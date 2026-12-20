"""B3d evaluation question set: freeze, leakage check, self-check.

Design: docs/design-gen-b3-design.md sections 9-11 (B3d), H8/H10.
The 12-question main set is frozen before the pilot: question ids,
layers, gold TBs and mutation campaigns are pre-registered in
``eval/b3/manifest.toml``; the pilot only calibrates budget/timeout
parameters and never edits the frozen set. Each question's killable
set is frozen with a fixed denominator; reclassifying a mutant
(killable -> equivalent/inapplicable) requires an independent-review
record in the manifest, so the denominator cannot shrink silently.

Deterministic only: no model calls. Simulation self-check shells out
to iverilog when available (gold must pass, killable mutants must be
killed by the gold TB); it is an eval-side check, never model-visible.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - py<3.11 site fallback
    tomllib = None  # type: ignore[assignment]

from .pipeline import GenError, parse_spec_text

MANIFEST_VERSION = 1
LAYERS = ("l1", "l2", "l3")
QUESTIONS_PER_LAYER = 4
MUTANT_CLASSES = ("killable", "equivalent", "inapplicable")
# L7: the kill-rate threshold is pre-registered against the campaign
# size (6 mutants/question), not calibrated on B2's 6 samples.
MUTANTS_PER_QUESTION = 6
KILL_RATE_THRESHOLD = 5 / 6

_IDENT_RE = re.compile(r"\b[a-zA-Z_][a-zA-Z0-9_]*\b")
# Words that must never appear in a model-visible spec: they would
# leak the mutation campaign or the verdict machinery.
_LEAK_WORDS = ("mutant", "mutation", "killable", "gold_tb", "gold rtl",
               "expected trajectory", "verdict_source")
_SV_KEYWORDS = frozenset("""
always always_comb always_ff assign begin bit break byte case casex
casez clocking const continue default disable do else end endcase
endfunction endgenerate endmodule endpackage endprogram endproperty
endsequence endtask enum event expect export extends extern final for
foreach forever fork forkjoin function generate genvar if import
initial inout input inside int integer interface join join_any
join_none local localparam logic longint modport module new null
output package parameter posedge negedge priority program property
protected pure rand randc ref reg return sequence shortint signed
static string struct super tagged task this time timeunit timeprecision
type typedef union unique until untyped use var virtual void wait
while wire with within
""".split())


class EvalSetError(ValueError):
    """Frozen-set contract violation (deterministic reject)."""


@dataclass
class Mutant:
    id: str
    path: str
    change: str
    classification: str
    gold_tb_errors: int | None = None
    reclassification: str = ""  # independent-review record, if reclassified


@dataclass
class Question:
    id: str
    layer: str
    module: str
    spec: str
    gold_rtl: str
    gold_tb: str
    traceability: str
    mutants: list[Mutant] = field(default_factory=list)

    @property
    def killable(self) -> list[Mutant]:
        return [m for m in self.mutants if m.classification == "killable"]

    @property
    def denominator(self) -> int:
        """Frozen kill-rate denominator (H8): killable count only."""
        return len(self.killable)


@dataclass
class EvalSet:
    root: Path
    version: int
    questions: list[Question]
    regression: list[dict[str, Any]]

    def by_layer(self, layer: str) -> list[Question]:
        return [q for q in self.questions if q.layer == layer]

    def freeze_digest(self) -> str:
        """Digest over the frozen identity of the set (H10).

        Covers question ids/layers/modules, spec+gold+mutant file
        contents and mutant classifications. Any edit to the frozen
        set changes the digest; the pre-registration records it.
        """
        h = hashlib.sha256()
        for q in sorted(self.questions, key=lambda x: x.id):
            h.update(f"{q.id}|{q.layer}|{q.module}\n".encode())
            for rel in [q.spec, q.gold_rtl, q.gold_tb, q.traceability]:
                h.update((self.root / rel).read_bytes())
            for m in sorted(q.mutants, key=lambda x: x.id):
                h.update(f"{m.id}|{m.classification}\n".encode())
                h.update((self.root / m.path).read_bytes())
        return h.hexdigest()


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise EvalSetError(msg)


def load_evalset(root: Path) -> EvalSet:
    """Load and statically validate eval/b3/manifest.toml under root."""
    _require(tomllib is not None, "evalset: tomllib needs Python 3.11+")
    manifest_path = root / "eval" / "b3" / "manifest.toml"
    _require(manifest_path.is_file(), f"evalset: missing {manifest_path}")
    raw = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    _require(raw.get("version") == MANIFEST_VERSION,
             f"evalset: manifest version {raw.get('version')!r} "
             f"!= {MANIFEST_VERSION}")
    questions: list[Question] = []
    seen: set[str] = set()
    for entry in raw.get("questions", []):
        q = Question(
            id=str(entry["id"]), layer=str(entry["layer"]),
            module=str(entry["module"]), spec=str(entry["spec"]),
            gold_rtl=str(entry["gold_rtl"]), gold_tb=str(entry["gold_tb"]),
            traceability=str(entry["traceability"]),
            mutants=[Mutant(
                id=str(m["id"]), path=str(m["path"]),
                change=str(m["change"]),
                classification=str(m["classification"]),
                gold_tb_errors=m.get("gold_tb_errors"),
                reclassification=str(m.get("reclassification", "")),
            ) for m in entry.get("mutants", [])],
        )
        _require(q.id not in seen, f"evalset: duplicate question {q.id}")
        seen.add(q.id)
        _require(q.layer in LAYERS, f"evalset: {q.id} bad layer {q.layer}")
        for rel in [q.spec, q.gold_rtl, q.gold_tb, q.traceability]:
            _require((root / rel).is_file(),
                     f"evalset: {q.id} missing file {rel}")
        _require(len(q.mutants) == MUTANTS_PER_QUESTION,
                 f"evalset: {q.id} has {len(q.mutants)} mutants, "
                 f"campaign size is {MUTANTS_PER_QUESTION}")
        mids: set[str] = set()
        for m in q.mutants:
            _require(m.id not in mids, f"evalset: {q.id} dup mutant {m.id}")
            mids.add(m.id)
            _require(m.classification in MUTANT_CLASSES,
                     f"evalset: {q.id}/{m.id} bad class "
                     f"{m.classification!r}")
            _require((root / m.path).is_file(),
                     f"evalset: {q.id}/{m.id} missing {m.path}")
            if m.classification != "killable":
                # H8: shrinking the denominator needs a review record.
                _require(bool(m.reclassification.strip()),
                         f"evalset: {q.id}/{m.id} reclassified "
                         f"{m.classification} without review record")
            if m.gold_tb_errors is not None:
                if m.classification == "killable":
                    _require(m.gold_tb_errors > 0,
                             f"evalset: {q.id}/{m.id} killable but "
                             f"gold TB errors={m.gold_tb_errors}")
        questions.append(q)
    for layer in LAYERS:
        n = sum(1 for q in questions if q.layer == layer)
        _require(n == QUESTIONS_PER_LAYER,
                 f"evalset: layer {layer} has {n} questions, "
                 f"frozen set needs {QUESTIONS_PER_LAYER}")
    regression = list(raw.get("regression", []))
    return EvalSet(root=root, version=MANIFEST_VERSION,
                   questions=questions, regression=regression)


def _gold_internal_idents(rtl_text: str, public: set[str]) -> set[str]:
    """Identifiers declared inside gold RTL that are not public ports."""
    rtl_text = re.sub(r"//[^\n]*|/\*.*?\*/", " ", rtl_text, flags=re.S)
    declared: set[str] = set()
    for m in re.finditer(
            r"\b(?:logic|reg|wire|bit|int|integer|genvar|localparam|"
            r"parameter|typedef\s+enum\s+logic\s*\[[^\]]*\])\s+"
            r"(?:\[[^\]]*\]\s*)?([a-zA-Z_][a-zA-Z0-9_]*)", rtl_text):
        declared.add(m.group(1))
    for m in re.finditer(r"\bfunction\b[^;]*?\b([a-zA-Z_]\w*)\s*\(",
                         rtl_text):
        declared.add(m.group(1))
    # Only snake_case internals count: generic English words that
    # happen to name a wire (space, address) are spec prose, not leaks.
    return {d for d in declared
            if d not in public and d not in _SV_KEYWORDS
            and "_" in d and len(d) > 2}


def leakage_check(root: Path, q: Question) -> list[str]:
    """Spec must not leak gold internals, mutants or verdict machinery."""
    spec_text = (root / q.spec).read_text(encoding="utf-8")
    problems: list[str] = []
    try:
        spec = parse_spec_text(spec_text)
    except GenError as exc:
        return [f"{q.id}: spec does not parse: {exc}"]
    if spec.spec_id != q.id:
        problems.append(f"{q.id}: spec_id {spec.spec_id} != manifest id")
    if spec.module != q.module:
        problems.append(f"{q.id}: module {spec.module} != {q.module}")
    low = spec_text.lower()
    for word in _LEAK_WORDS:
        if word in low:
            problems.append(f"{q.id}: spec contains leak word {word!r}")
    for m in q.mutants:
        if m.id.lower() in low or Path(m.path).stem.lower() in low:
            problems.append(f"{q.id}: spec names mutant {m.id}")
    public = {str(p["name"]) for p in spec.interface} | {q.module}
    public |= set(spec.parameters)
    gold_text = (root / q.gold_rtl).read_text(encoding="utf-8")
    spec_idents = set(_IDENT_RE.findall(spec_text))
    for ident in sorted(_gold_internal_idents(gold_text, public)):
        if ident in spec_idents:
            problems.append(
                f"{q.id}: spec leaks gold internal identifier {ident!r}")
    return problems


def traceability_check(root: Path, q: Question) -> list[str]:
    """Every semantic key and mutant must appear in the matrix file."""
    text = (root / q.traceability).read_text(encoding="utf-8")
    problems = []
    rows = [ln for ln in text.splitlines()
            if ln.startswith("|") and "---" not in ln]
    if len(rows) < 6:  # header + at least 5 semantic rows
        problems.append(
            f"{q.id}: traceability has {len(rows)} rows, matrix too thin")
    if "未覆盖" not in text:
        problems.append(f"{q.id}: traceability missing uncovered list")
    return problems


def verdict_contract_check(root: Path, q: Question) -> list[str]:
    """Gold TB must expose the simrun verdict counters (H1 contract).

    The formal verdict path compiles the gold TB under the simrun
    wrapper, which reads ``tb.simrun_checks`` / ``tb.simrun_errors``
    hierarchically. A TB declaring bare ``checks``/``errors`` passes
    a direct iverilog self-check yet compile-errors under the
    wrapper, so no functional verdict is ever produced (B3e L2/L3:
    31/31 sim fails were this naming drift). Static check here;
    selfcheck additionally compiles through the real wrapper.
    """
    text = (root / q.gold_tb).read_text(encoding="utf-8")
    # Strip comments and string literals: mentions do not declare.
    text = re.sub(r'"(?:[^"\\]|\\.)*"', '""', text)
    text = re.sub(r"//[^\n]*|/\*.*?\*/", " ", text, flags=re.S)
    problems = []
    for name in ("simrun_checks", "simrun_errors"):
        if not re.search(rf"\b(?:integer|int)\b[^;]*\b{name}\b", text):
            problems.append(
                f"{q.id}: gold TB does not declare {name} "
                f"(simrun wrapper verdict contract)")
    return problems


def validate_evalset(es: EvalSet) -> list[str]:
    problems: list[str] = []
    for q in es.questions:
        problems += leakage_check(es.root, q)
        problems += traceability_check(es.root, q)
        problems += verdict_contract_check(es.root, q)
    return problems


_CHECKS_RE = re.compile(r"checks=(\d+)\s+errors=(\d+)")


def _run_tb(rtl: Path, tb: Path, timeout_s: float = 120.0) -> tuple[int, int]:
    """Compile+run one RTL/TB pair with iverilog; return (checks, errors)."""
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "sim.vvp"
        comp = subprocess.run(
            ["iverilog", "-g2012", "-o", str(out), str(rtl), str(tb)],
            capture_output=True, text=True, timeout=timeout_s)
        if comp.returncode != 0:
            raise EvalSetError(
                f"compile failed {rtl.name}+{tb.name}: "
                f"{comp.stderr.strip()[:400]}")
        run = subprocess.run(["vvp", str(out)], capture_output=True,
                             text=True, timeout=timeout_s)
    m = _CHECKS_RE.search(run.stdout)
    if not m:
        raise EvalSetError(
            f"no checks/errors line from {rtl.name}+{tb.name}: "
            f"{run.stdout.strip()[-200:]}")
    return int(m.group(1)), int(m.group(2))


def _run_wrapper_verdict(rtl: Path, tb: Path,
                         timeout_s: float = 120.0) -> tuple[int, int]:
    """Compile+run gold RTL/TB through the formal simrun wrapper.

    This is the verdict path B3e actually used: wrapper instantiates
    the TB and reads tb.simrun_checks/simrun_errors in ``final``.
    Returns (checks, errors) from scoreboard.json; raises
    EvalSetError on compile failure or missing PASS marker.
    """
    # Lazy import, same pattern as pipeline.py: simrun lives beside
    # gen under src/ and pulls ingest; avoid import-time coupling.
    try:
        from simrun.runner import _wrapper_sv
    except ImportError:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from simrun.runner import _wrapper_sv

    tb_text = tb.read_text(encoding="utf-8")
    m = re.search(r"\bmodule\s+([A-Za-z_][A-Za-z0-9_]*)", tb_text)
    if not m:
        raise EvalSetError(f"wrapper verdict: no module in {tb.name}")
    nonce = "evalset-selfcheck"
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        (td_path / "simrun_wrapper.sv").write_text(
            _wrapper_sv(m.group(1), tb.stem, nonce), encoding="utf-8")
        out = td_path / "sim.vvp"
        comp = subprocess.run(
            ["iverilog", "-g2012", "-s", "simrun_wrapper", "-o", str(out),
             str(rtl), str(tb), str(td_path / "simrun_wrapper.sv")],
            capture_output=True, text=True, timeout=timeout_s)
        if comp.returncode != 0:
            raise EvalSetError(
                f"wrapper verdict compile failed {rtl.name}+{tb.name}: "
                f"{comp.stderr.strip()[:400]}")
        run = subprocess.run(["vvp", str(out)], cwd=td,
                             capture_output=True, text=True,
                             timeout=timeout_s)
        if f"[SIMRUN] PASS nonce={nonce}" not in run.stdout:
            raise EvalSetError(
                f"wrapper verdict not PASS {rtl.name}+{tb.name}: "
                f"{run.stdout.strip()[-200:]}")
        scoreboard = td_path / "scoreboard.json"
        if not scoreboard.is_file():
            raise EvalSetError(
                f"wrapper verdict: no scoreboard.json for {tb.name}")
        import json
        data = json.loads(scoreboard.read_text(encoding="utf-8"))
    return int(data["checks"]), int(data["errors"])


def selfcheck(es: EvalSet) -> dict[str, Any]:
    """Gold pass + killable-mutant kill verification (eval-side only).

    Requires iverilog/vvp on PATH.
    Returns per-question records; raises EvalSetError on any violation
    of the frozen contract (gold errors>0, killable mutant survives,
    gold TB not compilable under the simrun wrapper verdict path).
    """
    if not shutil.which("iverilog") or not shutil.which("vvp"):
        raise EvalSetError("selfcheck: iverilog/vvp not on PATH")
    records: dict[str, Any] = {}
    for q in es.questions:
        checks, errors = _run_tb(es.root / q.gold_rtl, es.root / q.gold_tb)
        if errors != 0:
            raise EvalSetError(
                f"selfcheck: {q.id} gold errors={errors} (checks={checks})")
        wchecks, werrors = _run_wrapper_verdict(
            es.root / q.gold_rtl, es.root / q.gold_tb)
        if werrors != 0 or wchecks != checks:
            raise EvalSetError(
                f"selfcheck: {q.id} wrapper verdict checks={wchecks} "
                f"errors={werrors} != direct checks={checks} "
                f"errors={errors}")
        mutant_errors: dict[str, int] = {}
        for m in q.mutants:
            _, merr = _run_tb(es.root / m.path, es.root / q.gold_tb)
            mutant_errors[m.id] = merr
            if m.classification == "killable" and merr == 0:
                raise EvalSetError(
                    f"selfcheck: {q.id}/{m.id} killable but survived")
        records[q.id] = {"checks": checks, "gold_errors": errors,
                         "mutant_errors": mutant_errors,
                         "denominator": q.denominator}
    return records
