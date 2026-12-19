"""Run the small golden test list and optionally ingest failures into a fixture store."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ingest.memory import MemoryStore

from .paths import GOLDEN_TESTS, assert_not_default_memory, fixture_memory_path, repo_root
from .run import SimResult, run_test, run_test_simrun


@dataclass
class RegressReport:
    results: list[SimResult] = field(default_factory=list)
    ingested: list[str] = field(default_factory=list)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def failed(self) -> int:
        return sum(1 for r in self.results if not r.passed)

    def summary_text(self) -> str:
        lines = [
            f"OPENSIM REGRESS  {self.passed} passed / {self.failed} failed / {len(self.results)} total"
        ]
        for r in self.results:
            status = "PASS" if r.passed else "FAIL"
            lines.append(f"  {status}  {r.test}  log={r.log_path}")
        if self.ingested:
            lines.append("ingested failing logs:")
            for c in self.ingested:
                lines.append(f"  {c}")
        return "\n".join(lines) + "\n"


def ingest_failure(result: SimResult, memory_path: Path, *, root: Path | None = None) -> str:
    root = root or repo_root()
    memory_path = assert_not_default_memory(memory_path, root)
    memory_path.parent.mkdir(parents=True, exist_ok=True)
    store = MemoryStore.load(memory_path)
    store.path = memory_path
    lines = result.log_text.splitlines()
    start = result.error_line or 1
    end = start
    # Cite the ERROR line through the FAIL line if present.
    for i, line in enumerate(lines, 1):
        if i >= start and "[OPENSIM] FAIL" in line:
            end = i
            break
    else:
        end = min(len(lines), start + 4) if lines else 1
    start = max(1, start)
    end = max(start, end)
    rel = str(result.log_path)
    try:
        rel = str(result.log_path.resolve().relative_to(root.resolve()))
    except ValueError:
        pass
    excerpt = "\n".join(lines[start - 1 : end]) or result.log_text.strip()
    item = store.write(
        "tool_result",
        excerpt,
        rel,
        start,
        end,
        title=f"Opensim fail: {result.test}",
        tags=["opensim", "regress", "fail"],
        extras={"sample": True, "opensim": True, "test": result.test},
    )
    return item.citation()


def run_regress(
    *,
    tests: list[str] | None = None,
    dut: Path | None = None,
    work_dir: Path | None = None,
    root: Path | None = None,
    trace: bool = False,
    memory: Path | None = None,
    ingest_fails: bool = False,
    via_simrun: bool = True,
) -> RegressReport:
    root = root or repo_root()
    tests = list(tests or GOLDEN_TESTS)
    report = RegressReport()
    memory_path = Path(memory) if memory else fixture_memory_path(root)
    for name in tests:
        if via_simrun and dut is None and not trace:
            # M7: golden regress runs through simrun by default;
            # DUT overrides / trace keep the legacy direct path.
            result = run_test_simrun(name, root=root)
        else:
            result = run_test(
                name,
                dut=dut,
                work_dir=work_dir,
                root=root,
                trace=trace,
                extract_wave=trace,
            )
        report.results.append(result)
        if ingest_fails and not result.passed:
            report.ingested.append(ingest_failure(result, memory_path, root=root))
    return report
