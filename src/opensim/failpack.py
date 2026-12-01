"""Pack failing sim logs, wave TEXT extracts, and DUT slices with path:line citations.

Respects the existing 32K input / 20K retrieved pack budget. Raw waveforms are
never added to the store or the packed text.
"""

from __future__ import annotations

import re
from pathlib import Path

from ingest.chunk import Chunk, estimate_tokens
from ingest.memory import reject_waveform
from ingest.pack import DEFAULT_INPUT_BUDGET, pack_context
from ingest.store import ChunkStore

from .paths import repo_root
from .run import SimResult

_ITEM_SEP = "\n\n"


def _rel(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _file_chunks(
    path: Path,
    *,
    rel: str,
    source_type: str,
    title_prefix: str,
    max_lines: int = 80,
) -> list[Chunk]:
    reject_waveform(path)
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        return []
    chunks: list[Chunk] = []
    start = 1
    while start <= len(lines):
        end = min(len(lines), start + max_lines - 1)
        body = "\n".join(lines[start - 1 : end])
        title = title_prefix if start == 1 and end == len(lines) else f"{title_prefix} ({start}-{end})"
        chunks.append(
            Chunk(
                chunk_id=f"{rel}:{start}-{end}",
                source_type=source_type,
                path=rel,
                title=title,
                start_line=start,
                end_line=end,
                text=body,
                tokens=estimate_tokens(body),
            )
        )
        start = end + 1
    return chunks


def _log_chunks(result: SimResult, root: Path) -> list[Chunk]:
    path = result.log_path
    if not path or not Path(path).is_file():
        return []
    reject_waveform(path)
    rel = _rel(Path(path), root)
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    start = result.error_line or 1
    end = start
    for i, line in enumerate(lines, 1):
        if i >= start and "[OPENSIM] FAIL" in line:
            end = i
            break
    else:
        end = min(len(lines), start + 8) if lines else 1
    start = max(1, min(start, len(lines) or 1))
    end = max(start, min(end, len(lines) or 1))
    # Include a little context around the error, still cited.
    ctx_start = max(1, start - 6)
    excerpt = "\n".join(lines[ctx_start - 1 : end])
    return [
        Chunk(
            chunk_id=f"{rel}:{ctx_start}-{end}",
            source_type="log",
            path=rel,
            title=f"Sim log: {result.test} failure",
            start_line=ctx_start,
            end_line=end,
            text=excerpt,
            tokens=estimate_tokens(excerpt),
        )
    ]


def pack_failure_context(
    *,
    results: list[SimResult],
    dut: Path,
    query: str | None = None,
    root: Path | None = None,
    input_budget: int = DEFAULT_INPUT_BUDGET,
    retrieved_budget: int = 20_000,
) -> tuple[object, str]:
    """Build a cited pack from failing logs, wave text, and the DUT source.

    Returns (PackedContext, pack_text). The pack_text is what may be sent to a
    model; it never includes a raw waveform.
    """
    root = root or repo_root()
    store = ChunkStore()
    fails = [r for r in results if not r.passed] or list(results)
    for r in fails:
        store.add(_log_chunks(r, root))
        if r.wave_text_path and Path(r.wave_text_path).is_file():
            reject_waveform(r.wave_text_path)
            store.add(
                _file_chunks(
                    Path(r.wave_text_path),
                    rel=_rel(Path(r.wave_text_path), root),
                    source_type="wave_text",
                    title_prefix=f"Wave text extract: {r.test}",
                    max_lines=120,
                )
            )
            # If a VCD exists, do not read or pack it. is_waveform_path is the
            # same policy as memory ingest; we just skip the file.
            if r.vcd_path:
                from ingest.memory import is_waveform_path

                if is_waveform_path(r.vcd_path):
                    pass
    dut = Path(dut)
    if dut.is_file():
        reject_waveform(dut)
        store.add(
            _file_chunks(
                dut,
                rel=_rel(dut, root),
                source_type="rtl",
                title_prefix=f"DUT {dut.name}",
                max_lines=80,
            )
        )

    if not query:
        query = "expected ACK after address match, got NACK; sda_oe and addr compare"
        for r in fails:
            m = re.search(r"\[OPENSIM\] ERROR @ \d+:\s*(.*)", r.log_text or "")
            if m:
                query = m.group(1).strip()
                break

    packed = pack_context(
        store,
        query,
        input_budget=input_budget,
        retrieved_budget=retrieved_budget,
        diversify_types=True,
    )
    citations = [it.citation for it in packed.items]
    header = (
        f"Packed failure context (input_budget={packed.input_budget}, "
        f"retrieved={packed.packed_tokens}/{packed.retrieved_budget}; "
        f"raw waveforms are not included).\n"
        f"Query: {query}\n"
        f"Citations: {', '.join(citations) if citations else '(none)'}\n\n"
    )
    return packed, header + (packed.text or "")
