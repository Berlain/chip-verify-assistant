"""Fill the debug tier's failure-log bucket (stage 4).

Current-round failure evidence lives here, separately accounted from the
memory bucket (historical conclusions). Log parsing and failure
classification reuse ``ingest.logs`` (the same path as ``memory_ingest_log``);
raw waveforms are rejected by the same ``reject_waveform`` rule and never
enter the bucket.

Sources may be:
- a path (str/Path) to a text log file,
- ``{"path": ..., "kind": ...}``,
- ``{"text": ..., "path": <citation label>, "kind": ...}``,
- ``{"item_id": ...}`` / ``{"memory_item_id": ...}`` referencing a
  verification-memory item (requires a memory store), or a MemoryItem.

Packing is importance-ordered and never silent: structured headers first,
then error/fatal event windows, warning windows, then the remaining log
lines. Anything that does not fit is reported in ``dropped`` with a reason
and ``truncated`` is set.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from .chunk import estimate_tokens
from .logs import (
    ParsedLog,
    classify_parsed_log,
    format_tool_result_text,
    parse_log,
    parse_log_text,
    read_log_text,
)
from .memory import MemoryItem, MemoryStore, reject_waveform

_ITEM_SEP = "\n\n"
_SEVERITY_RANK = {"FATAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3, "NOTE": 4}
_CONTEXT_LINES = 2
_TAIL_CHUNK_LINES = 40


@dataclass
class PackedLogItem:
    source: str
    citation: str
    title: str
    text: str
    tokens: int
    path: str
    start_line: int
    end_line: int
    kind: str = ""
    segment: str = "header"  # header | event | log_lines | memory_item


@dataclass
class DroppedLogItem:
    source: str
    reason: str
    tokens: int
    citation: str


@dataclass
class PackedLogBucket:
    items: list[PackedLogItem] = field(default_factory=list)
    dropped: list[DroppedLogItem] = field(default_factory=list)
    packed_tokens: int = 0
    log_budget: int = 0
    truncated: bool = False
    text: str = ""

    @property
    def unused_tokens(self) -> int:
        return max(self.log_budget - self.packed_tokens, 0)


@dataclass
class _Segment:
    priority: int
    order: int
    source: str
    citation: str
    title: str
    text: str
    path: str
    start_line: int
    end_line: int
    kind: str
    segment: str


def _severity_rank(severity: str) -> int:
    sev = (severity or "").upper().replace("UVM_", "")
    return _SEVERITY_RANK.get(sev, 5)


def _segments_for_parsed(
    parsed: ParsedLog, lines: Sequence[str], order0: int
) -> list[_Segment]:
    klass = classify_parsed_log(parsed)
    cite = parsed.log_citation
    if cite is None:
        from .logs import SourceCitation

        cite = SourceCitation(parsed.source_path, 1, max(parsed.line_count, 1))
    title = parsed.test_name or Path(parsed.source_path).name
    header = format_tool_result_text(parsed, cite=cite, failure_class=klass)
    header_block = (
        f"citation: {cite.loc()}\n"
        f"source_type: failure_log\n"
        f"title: {title}\n"
        f"\n"
        f"{header}"
    )
    segments = [
        _Segment(
            priority=0, order=order0, source=parsed.source_path,
            citation=cite.loc(), title=title, text=header_block,
            path=cite.path, start_line=cite.start_line, end_line=cite.end_line,
            kind=parsed.kind, segment="header",
        )
    ]
    covered: set[int] = set()
    order = order0 + 1
    for ev in sorted(parsed.events, key=lambda e: (_severity_rank(e.severity), e.line_no)):
        rank = _severity_rank(ev.severity)
        if rank > 2:
            continue  # info/note events stay in the remaining-lines pass
        start = max(1, ev.line_no - _CONTEXT_LINES)
        end = min(len(lines), ev.end_line + _CONTEXT_LINES)
        if all(n in covered for n in range(start, end + 1)):
            continue
        covered.update(range(start, end + 1))
        body = "\n".join(f"L{n}: {lines[n - 1]}" for n in range(start, end + 1))
        loc = f"{cite.path}:{start}-{end}"
        segments.append(
            _Segment(
                priority=1 + rank, order=order, source=parsed.source_path,
                citation=loc, title=title,
                text=f"citation: {loc}\nsource_type: failure_log\n\n{body}",
                path=cite.path, start_line=start, end_line=end,
                kind=parsed.kind, segment="event",
            )
        )
        order += 1
    remaining = [n for n in range(1, len(lines) + 1) if n not in covered]
    for i in range(0, len(remaining), _TAIL_CHUNK_LINES):
        chunk = remaining[i : i + _TAIL_CHUNK_LINES]
        start, end = chunk[0], chunk[-1]
        body = "\n".join(f"L{n}: {lines[n - 1]}" for n in chunk)
        loc = f"{cite.path}:{start}-{end}"
        segments.append(
            _Segment(
                priority=10, order=order, source=parsed.source_path,
                citation=loc, title=title,
                text=f"citation: {loc}\nsource_type: failure_log\n\n{body}",
                path=cite.path, start_line=start, end_line=end,
                kind=parsed.kind, segment="log_lines",
            )
        )
        order += 1
    return segments


def _segments_for_memory_item(item: MemoryItem, order0: int) -> list[_Segment]:
    reject_waveform(item.path)
    block = (
        f"citation: {item.citation()}\n"
        f"source_type: failure_log\n"
        f"memory_type: {item.memory_type}\n"
        f"title: {item.title}\n"
        f"\n"
        f"{item.text}"
    )
    return [
        _Segment(
            priority=0, order=order0, source=item.item_id,
            citation=item.citation(), title=item.title, text=block,
            path=item.path, start_line=item.start_line, end_line=item.end_line,
            kind=item.memory_type, segment="memory_item",
        )
    ]


def _resolve_source(
    source: Any, memory_store: MemoryStore | None, order0: int
) -> list[_Segment]:
    if isinstance(source, MemoryItem):
        return _segments_for_memory_item(source, order0)
    if isinstance(source, (str, Path)):
        path = Path(source)
        reject_waveform(path)
        if not path.is_file():
            raise ValueError(f"log file not found: {path}")
        _, _, lines = read_log_text(path)
        parsed = parse_log(path)
        return _segments_for_parsed(parsed, lines, order0)
    if isinstance(source, dict):
        item_id = source.get("item_id") or source.get("memory_item_id")
        if item_id:
            if memory_store is None:
                raise ValueError(
                    "log item_id source requires a verification memory store"
                )
            item = memory_store.get(str(item_id))
            if item is None:
                raise ValueError(f"log memory item not found: {item_id}")
            return _segments_for_memory_item(item, order0)
        kind = str(source.get("kind") or source.get("log_kind") or "auto")
        if source.get("text") is not None:
            label = str(source.get("path") or "log-text")
            reject_waveform(label)
            text = str(source["text"])
            if not text.strip():
                raise ValueError("log text source is empty")
            parsed = parse_log_text(text, path=label, kind=kind)
            return _segments_for_parsed(parsed, text.splitlines(), order0)
        if source.get("path"):
            path = Path(str(source["path"]))
            reject_waveform(path)
            if not path.is_file():
                raise ValueError(f"log file not found: {path}")
            _, _, lines = read_log_text(path)
            parsed = parse_log(path, kind=kind)
            return _segments_for_parsed(parsed, lines, order0)
        raise ValueError(
            "log source dict must carry one of: path, text, item_id"
        )
    raise ValueError(f"unsupported log source type: {type(source).__name__}")


def pack_log_bucket(
    sources: Iterable[Any] | None,
    budget: int,
    *,
    memory_store: MemoryStore | None = None,
) -> PackedLogBucket:
    """Pack failure-log sources into ``budget`` tokens, importance first.

    A zero budget (non-debug tier or a capped downgrade) drops every
    segment with an explicit reason instead of silently discarding logs.
    Invalid sources raise ValueError naming the problem.
    """
    bucket = PackedLogBucket(log_budget=max(int(budget), 0))
    if not sources:
        return bucket
    segments: list[_Segment] = []
    order = 0
    for source in sources:
        resolved = _resolve_source(source, memory_store, order)
        segments.extend(resolved)
        order += len(resolved) + 1
    segments.sort(key=lambda s: (s.priority, s.order))

    packed_text = ""
    for seg in segments:
        block_tokens = estimate_tokens(seg.text)
        candidate = seg.text if not packed_text else packed_text + _ITEM_SEP + seg.text
        cost = estimate_tokens(candidate)
        if bucket.log_budget > 0 and cost <= bucket.log_budget:
            packed_text = candidate
            bucket.packed_tokens = cost
            bucket.items.append(
                PackedLogItem(
                    source=seg.source, citation=seg.citation, title=seg.title,
                    text=seg.text, tokens=block_tokens, path=seg.path,
                    start_line=seg.start_line, end_line=seg.end_line,
                    kind=seg.kind, segment=seg.segment,
                )
            )
        else:
            bucket.truncated = True
            bucket.dropped.append(
                DroppedLogItem(
                    source=seg.source,
                    reason=(
                        "no log bucket at this tier"
                        if bucket.log_budget == 0
                        else "over log budget"
                    ),
                    tokens=block_tokens,
                    citation=seg.citation,
                )
            )
    bucket.text = packed_text
    return bucket
