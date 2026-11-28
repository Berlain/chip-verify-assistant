from __future__ import annotations

import re
from pathlib import Path

from .chunk import Chunk, estimate_tokens
from .docs import _split_oversized

_MODULE_START = re.compile(
    r"^\s*(module|interface|package)\s+([A-Za-z_][A-Za-z0-9_$]*)",
    re.MULTILINE,
)
_MODULE_END = {
    "module": re.compile(r"^\s*endmodule\b", re.MULTILINE),
    "interface": re.compile(r"^\s*endinterface\b", re.MULTILINE),
    "package": re.compile(r"^\s*endpackage\b", re.MULTILINE),
}
_PORT_RE = re.compile(
    r"\b(input|output|inout)\b(?:\s+(?:wire|logic|reg|bit|tri))?(?:\s+\[[^\]]+\])?\s*"
    r"(?:[A-Za-z_][\w:]*\s*::\s*)?([A-Za-z_][A-Za-z0-9_$]*)",
)
_SIGNAL_RE = re.compile(
    r"\b(?:logic|wire|reg|bit)\b(?:\s+\[[^\]]+\])?\s+([A-Za-z_][A-Za-z0-9_$]*)"
)


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _unique(seq: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in seq:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def chunk_systemverilog(path: Path, rel_path: str, source_type: str = "rtl") -> list[Chunk]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    units: list[tuple[str, str, int, int, str]] = []  # kind, name, start_line, end_line, body

    for match in _MODULE_START.finditer(raw):
        kind, name = match.group(1), match.group(2)
        end_m = _MODULE_END[kind].search(raw, match.end())
        if not end_m:
            continue
        start = _line_of(raw, match.start())
        end = _line_of(raw, end_m.end())
        body = raw[match.start() : end_m.end()]
        units.append((kind, name, start, end, body))

    if not units:
        units.append(("file", path.stem, 1, raw.count("\n") + 1, raw))

    chunks: list[Chunk] = []
    idx = 0
    for kind, name, start, end, body in units:
        ports = _unique([m.group(2) for m in _PORT_RE.finditer(body)])
        signals = _unique(ports + [m.group(1) for m in _SIGNAL_RE.finditer(body)])[:80]
        title = f"{kind} {name}"
        pieces = _split_oversized(body, start, title)
        for title2, pstart, pend, piece in pieces:
            if not piece.strip():
                continue
            # keep end within the unit
            pend = min(pend, end)
            pstart = max(pstart, start)
            chunks.append(
                Chunk(
                    chunk_id=f"{rel_path}:{idx}",
                    source_type=source_type,
                    path=rel_path,
                    title=title2,
                    start_line=pstart,
                    end_line=pend,
                    text=piece.strip(),
                    tokens=estimate_tokens(piece),
                    symbols=signals,
                    extras={"unit": name, "kind": kind, "ports": ports[:40]},
                )
            )
            idx += 1
    return chunks
