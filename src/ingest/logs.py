"""Parse VCS compile/sim logs and Verdi-exported failure text into cited memory.

C1 covers the three in-repo sample fixtures. Parsers are registered so C2 can
calibrate real Synopsys formats without rewriting the ingest path. This module
never invokes VCS or Verdi; it only reads already-exported text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from .memory import MemoryItem, MemoryStore, is_waveform_path, reject_waveform

LOG_KINDS = ("auto", "vcs_compile", "vcs_sim", "verdi_text")
TOOL_VCS_COMPILE = "vcs compile"
TOOL_VCS_SIM = "vcs sim"
TOOL_VERDI_TEXT = "verdi text"

# Hardware-ish source suffixes we are willing to turn into citations.
_SRC_SUFFIX = r"sv|svh|v|vh|c|cc|cpp|h|vhd|vhdl"
_SRC_PATH = rf"(?P<path>(?:[A-Za-z]:)?[^\s,:;()'\"<>]+\.(?:{_SRC_SUFFIX}))"

# file.sv:160, file.sv:160-181, file.sv(160), file.sv(160-181)
_FILE_LINE_RE = re.compile(
    rf"{_SRC_PATH}\s*(?::|\()(?P<start>\d+)(?:\s*[-–,]\s*(?:line\s+)?(?P<end>\d+))?",
    re.IGNORECASE,
)
# "rtl/i2c.sv", line 42   or   rtl/i2c.sv, line 42
_FILE_COMMA_LINE_RE = re.compile(
    rf"{_SRC_PATH}\s*,\s*line\s+(?P<start>\d+)",
    re.IGNORECASE,
)
# Source window: rtl/i2c_controller_fsm.sv ..., approximately lines 160-181.
_SOURCE_WINDOW_RE = re.compile(
    rf"Source window:\s*{_SRC_PATH}\b.*?\blines?\s+(?P<start>\d+)\s*[-–]\s*(?P<end>\d+)",
    re.IGNORECASE | re.DOTALL,
)
# Compiling module name (path.sv) — path only, no line number in the C1 sample.
_COMPILE_MODULE_RE = re.compile(
    r"Compiling module\s+(?P<mod>\S+)\s+\((?P<path>[^)]+)\)",
    re.IGNORECASE,
)
_COMPILE_STATUS_RE = re.compile(
    r"Compile successful\.\s*(?P<errors>\d+)\s+errors?,\s*(?P<warnings>\d+)\s+warnings?",
    re.IGNORECASE,
)
# Real VCS compile often uses Error-[CODE] / Warning-[CODE]. Hook for C2.
_VCS_MSG_RE = re.compile(r"^(?P<sev>Error|Warning|Note)-\[(?P<code>[^\]]+)\]\s*(?P<rest>.*)$")
_UVM_RE = re.compile(
    r"^(?P<sev>UVM_(?:INFO|WARNING|ERROR|FATAL))\s+"
    r"(?:(?P<src>\S+\.(?:sv|svh|v|vh))\((?P<src_line>\d+)\)\s+)?"
    r"@\s*(?P<time>\S+):\s+(?P<comp>\S+)\s+"
    r"(?:\[(?P<id>[^\]]+)\]\s+)?(?P<msg>.*)$",
    re.MULTILINE,
)
_UVM_TESTNAME_RE = re.compile(r"(?:\+UVM_TESTNAME=|Running test\s+)(?P<name>[A-Za-z_][\w.]*)")
_TEST_STATUS_RE = re.compile(r"^Test\s+(?P<name>\S+)\s+(?P<status>FAILED|PASSED)\b", re.IGNORECASE)
_FAILURE_RE = re.compile(r"^Failure:\s*(?P<name>\S+)\s*$", re.IGNORECASE)
_RELATED_SIG_RE = re.compile(r"^Related signals:\s*(?P<body>.+)$", re.IGNORECASE)
_TIME_RE = re.compile(r"^Time:\s*(?P<body>.+)$", re.IGNORECASE)
_MESSAGE_RE = re.compile(r"^Message:\s*(?P<body>.+)$", re.IGNORECASE)
_IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
_SAMPLE_MARKER_RE = re.compile(r"SAMPLE FIXTURE", re.IGNORECASE)


@dataclass
class SourceCitation:
    path: str
    start_line: int
    end_line: int
    label: str = ""

    def loc(self) -> str:
        return f"{self.path}:{self.start_line}-{self.end_line}"


@dataclass
class ParsedEvent:
    severity: str
    line_no: int
    message: str
    event_id: str = ""
    end_line: int = 0

    def __post_init__(self) -> None:
        if self.end_line < self.line_no:
            self.end_line = self.line_no


@dataclass
class ParsedLog:
    kind: str
    tool_name: str
    source_path: str
    line_count: int
    test_name: str = ""
    status: str = ""
    summary: str = ""
    events: list[ParsedEvent] = field(default_factory=list)
    source_citations: list[SourceCitation] = field(default_factory=list)
    log_citation: SourceCitation | None = None
    symbols: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    mentioned_paths: list[str] = field(default_factory=list)
    sample_fixture: bool = False
    extras: dict = field(default_factory=dict)


class LogFormat:
    """One recognized text format. C2 should subclass or add a sibling, then register it."""

    kind = ""
    tool_name = ""

    def detect(self, text: str, path: Path, lines: Sequence[str]) -> bool:
        raise NotImplementedError

    def parse(self, text: str, path: Path, lines: Sequence[str]) -> ParsedLog:
        raise NotImplementedError


def is_sample_fixture_text(text: str) -> bool:
    head = text[:4000]
    return bool(_SAMPLE_MARKER_RE.search(head)) or "not a real run" in head.lower()


def citation_path(path: Path | str) -> str:
    """Prefer a stable cwd-relative path when the log lives under the current tree."""
    raw = Path(path)
    given = str(path)
    try:
        resolved = raw.resolve()
    except OSError:
        return given
    try:
        rel = resolved.relative_to(Path.cwd().resolve())
        return str(rel)
    except ValueError:
        return given if not raw.is_absolute() else str(resolved)


def extract_source_citations(text: str) -> list[SourceCitation]:
    """Pull file:line (or file, line N) citations out of log text.

    Waveform paths are skipped. Paths with no line number are not turned into
    citations (the log itself is cited instead). C2 can extend the regexes
    above if real logs use a different layout.
    """
    found: list[SourceCitation] = []
    seen: set[tuple[str, int, int]] = set()

    def _add(path: str, start: int, end: int, label: str = "") -> None:
        path = path.strip().strip("\"'")
        if not path or is_waveform_path(path):
            return
        start = int(start)
        end = int(end) if end else start
        if start < 1:
            return
        if end < start:
            end = start
        key = (path, start, end)
        if key in seen:
            return
        seen.add(key)
        found.append(SourceCitation(path=path, start_line=start, end_line=end, label=label))

    for match in _SOURCE_WINDOW_RE.finditer(text):
        _add(match.group("path"), int(match.group("start")), int(match.group("end")), "source window")
    for match in _FILE_LINE_RE.finditer(text):
        _add(match.group("path"), int(match.group("start")), match.group("end") or match.group("start"))
    for match in _FILE_COMMA_LINE_RE.finditer(text):
        _add(match.group("path"), int(match.group("start")), int(match.group("start")))
    return found


def _unique(items: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        item = (item or "").strip()
        if not item:
            continue
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _symbol_candidates(*blobs: str, extra: Iterable[str] = ()) -> list[str]:
    names: list[str] = list(extra)
    for blob in blobs:
        for tok in _IDENT_RE.findall(blob or ""):
            if "_" in tok and not tok.startswith("UVM_"):
                names.append(tok)
    return _unique(names)


def _range_for_events(events: Sequence[ParsedEvent], line_count: int, fallback: tuple[int, int] | None = None) -> tuple[int, int]:
    if events:
        start = min(ev.line_no for ev in events)
        end = max(ev.end_line for ev in events)
        return start, end
    if fallback:
        return fallback
    return 1, max(line_count, 1)


def _excerpt(lines: Sequence[str], start: int, end: int) -> str:
    start = max(1, start)
    end = min(len(lines), max(start, end))
    return "\n".join(lines[start - 1 : end])


def _base_tags(*tags: str, sample: bool = False) -> list[str]:
    out = _unique(tags)
    if sample and "sample" not in {t.lower() for t in out}:
        out.insert(0, "sample")
    return out


class VcsCompileFormat(LogFormat):
    kind = "vcs_compile"
    tool_name = TOOL_VCS_COMPILE

    def detect(self, text: str, path: Path, lines: Sequence[str]) -> bool:
        lower = text.lower()
        if "chronologic vcs compiler" in lower or "vcs compiler" in lower:
            return True
        if "compiling module" in lower and ("compile successful" in lower or "compile failed" in lower):
            return True
        if _VCS_MSG_RE.search(text) and "uvm_" not in lower:
            return True
        return False

    def parse(self, text: str, path: Path, lines: Sequence[str]) -> ParsedLog:
        cite = citation_path(path)
        events: list[ParsedEvent] = []
        modules: list[tuple[str, str]] = []
        for i, line in enumerate(lines, start=1):
            mod = _COMPILE_MODULE_RE.search(line)
            if mod:
                modules.append((mod.group("mod"), mod.group("path")))
            msg = _VCS_MSG_RE.match(line.strip())
            if msg:
                events.append(
                    ParsedEvent(
                        severity=msg.group("sev").lower(),
                        line_no=i,
                        message=line.strip(),
                        event_id=msg.group("code"),
                    )
                )
            elif re.match(r"^(Error|Warning|Note)\b", line.strip(), re.IGNORECASE) and "compile successful" not in line.lower():
                sev = line.strip().split(":", 1)[0].split("-", 1)[0].lower()
                events.append(ParsedEvent(severity=sev, line_no=i, message=line.strip()))

        status = ""
        errors = warnings = None
        status_line = 0
        for i, line in enumerate(lines, start=1):
            st = _COMPILE_STATUS_RE.search(line)
            if st:
                errors = int(st.group("errors"))
                warnings = int(st.group("warnings"))
                status = "successful" if errors == 0 else "failed"
                status_line = i
                break
            if re.search(r"\bCompile failed\b", line, re.IGNORECASE):
                status = "failed"
                status_line = i

        mentioned = [p for _, p in modules if p and not is_waveform_path(p)]
        source_cites = extract_source_citations(text)
        if events:
            start, end = _range_for_events(events, len(lines))
            if status_line:
                end = max(end, status_line)
        else:
            # No file:line and no Error-[...] in the C1 sample; cite the log itself.
            start, end = 1, max(len(lines), 1)

        bits = []
        if status:
            bits.append(f"Compile {status}")
        if errors is not None:
            bits.append(f"{errors} error(s), {warnings} warning(s)")
        if modules:
            bits.append("modules: " + ", ".join(f"{m} ({p})" for m, p in modules))
        if not bits:
            bits.append("VCS compile log")
        summary = ". ".join(bits) + "."

        symbols = _symbol_candidates(text, extra=[m for m, _ in modules])
        tags = _base_tags("vcs", "compile", "tool-check", sample=is_sample_fixture_text(text))
        return ParsedLog(
            kind=self.kind,
            tool_name=self.tool_name,
            source_path=cite,
            line_count=len(lines),
            test_name="",
            status=status,
            summary=summary,
            events=events,
            source_citations=source_cites,
            log_citation=SourceCitation(cite, start, end, "compile log"),
            symbols=symbols,
            tags=tags,
            mentioned_paths=_unique(mentioned),
            sample_fixture=is_sample_fixture_text(text),
            extras={"errors": errors, "warnings": warnings, "modules": modules},
        )


class VcsSimFormat(LogFormat):
    kind = "vcs_sim"
    tool_name = TOOL_VCS_SIM

    def detect(self, text: str, path: Path, lines: Sequence[str]) -> bool:
        lower = text.lower()
        if "chronologic vcs simulator" in lower or "vcs simulator" in lower:
            return True
        if "+uvm_testname=" in lower or bool(_UVM_RE.search("\n".join(lines))):
            return True
        if "running test" in lower and re.search(r"\bUVM_(?:ERROR|FATAL|INFO|WARNING)\b", text):
            return True
        return False

    def parse(self, text: str, path: Path, lines: Sequence[str]) -> ParsedLog:
        cite = citation_path(path)
        events: list[ParsedEvent] = []
        test_name = ""
        status = ""
        status_line = 0
        uvm_count_line = 0
        for i, line in enumerate(lines, start=1):
            named = _UVM_TESTNAME_RE.search(line)
            if named and not test_name:
                test_name = named.group("name").rstrip(".")
            st = _TEST_STATUS_RE.match(line.strip())
            if st:
                test_name = test_name or st.group("name")
                status = st.group("status").upper()
                status_line = i
            if re.match(r"^UVM_ERROR\s*:", line.strip()):
                uvm_count_line = i
            uvm = _UVM_RE.match(line.strip())
            if uvm:
                sev = uvm.group("sev").lower().removeprefix("uvm_")
                events.append(
                    ParsedEvent(
                        severity=sev,
                        line_no=i,
                        message=line.strip(),
                        event_id=uvm.group("id") or "",
                    )
                )

        # Cite failure lines: first error/fatal through test FAILED / UVM_ERROR count if present.
        notable = [ev for ev in events if ev.severity in {"error", "fatal"}]
        if notable:
            start, end = _range_for_events(notable, len(lines))
            for extra in (status_line, uvm_count_line):
                if extra:
                    end = max(end, extra)
        elif status_line:
            start, end = status_line, max(status_line, uvm_count_line or status_line)
        else:
            start, end = 1, max(len(lines), 1)

        if not status:
            if any(ev.severity in {"error", "fatal"} for ev in events):
                status = "FAILED"
            elif events:
                status = "ran"

        err_n = sum(1 for ev in events if ev.severity == "error")
        fatal_n = sum(1 for ev in events if ev.severity == "fatal")
        bits = []
        if test_name:
            bits.append(f"test {test_name}")
        if status:
            bits.append(status)
        if fatal_n or err_n:
            bits.append(f"{fatal_n} UVM_FATAL, {err_n} UVM_ERROR")
        ids = _unique(ev.event_id for ev in notable if ev.event_id)
        if ids:
            bits.append("ids: " + ", ".join(ids))
        summary = "; ".join(bits) if bits else "VCS simulation log."

        tags = _base_tags(
            "vcs",
            "sim",
            "tool-check",
            test_name,
            *([sid.lower().replace("_", "-") for sid in ids]),
            *("clock-stretching", "stretch-timeout") if any("stretch" in (ev.message + ev.event_id).lower() for ev in events) else (),
            *("nack",) if any("nack" in (ev.message + ev.event_id).lower() for ev in events) else (),
            sample=is_sample_fixture_text(text),
        )
        symbols = _symbol_candidates(text, extra=ids)
        source_cites = extract_source_citations(text)
        # UVM_ERROR file.sv(123) is also captured by _UVM_RE; merge those in.
        for ev_line, line in enumerate(lines, start=1):
            uvm = _UVM_RE.match(line.strip())
            if uvm and uvm.group("src") and uvm.group("src_line") and not is_waveform_path(uvm.group("src")):
                src = uvm.group("src")
                ln = int(uvm.group("src_line"))
                already = any(c.path == src and c.start_line == ln for c in source_cites)
                if not already:
                    source_cites.append(SourceCitation(src, ln, ln, "uvm source"))

        return ParsedLog(
            kind=self.kind,
            tool_name=self.tool_name,
            source_path=cite,
            line_count=len(lines),
            test_name=test_name,
            status=status,
            summary=summary + ("" if summary.endswith(".") else "."),
            events=notable or [ev for ev in events if ev.severity in {"warning", "error", "fatal"}],
            source_citations=source_cites,
            log_citation=SourceCitation(cite, start, end, "sim log"),
            symbols=symbols,
            tags=_unique(tags),
            mentioned_paths=[],
            sample_fixture=is_sample_fixture_text(text),
            extras={"uvm_error_count": err_n, "uvm_fatal_count": fatal_n},
        )


class VerdiTextFormat(LogFormat):
    kind = "verdi_text"
    tool_name = TOOL_VERDI_TEXT

    def detect(self, text: str, path: Path, lines: Sequence[str]) -> bool:
        lower = text.lower()
        if "verdi-exported" in lower or "verdi exported" in lower:
            return True
        if "source window:" in lower and ("failure:" in lower or "related signals:" in lower):
            return True
        if path.suffix.lower() == ".txt" and "failure:" in lower and "related signals:" in lower:
            return True
        return False

    def parse(self, text: str, path: Path, lines: Sequence[str]) -> ParsedLog:
        cite = citation_path(path)
        test_name = ""
        time_s = ""
        message = ""
        related = ""
        for line in lines:
            fail = _FAILURE_RE.match(line.strip())
            if fail:
                test_name = fail.group("name")
            tm = _TIME_RE.match(line.strip())
            if tm:
                time_s = tm.group("body").strip()
            rel = _RELATED_SIG_RE.match(line.strip())
            if rel:
                related = rel.group("body").strip()
            msg = _MESSAGE_RE.match(line.strip())
            if msg:
                message = msg.group("body").strip()

        sigs = []
        for part in related.split(","):
            name = part.strip().split("=", 1)[0].strip()
            if name:
                sigs.append(name)

        source_cites = extract_source_citations(text)
        start, end = 1, max(len(lines), 1)
        # Prefer citing the Message / Source window lines when present.
        interesting: list[int] = []
        for i, line in enumerate(lines, start=1):
            if re.match(r"^(Failure|Time|Related signals|Message|Source window)\s*:", line.strip(), re.IGNORECASE):
                interesting.append(i)
        if interesting:
            start, end = interesting[0], interesting[-1]

        bits = []
        if test_name:
            bits.append(f"failure {test_name}")
        if time_s:
            bits.append(f"at {time_s}")
        if message:
            bits.append(message)
        summary = ". ".join(bits) if bits else "Verdi-exported text failure note."
        if not summary.endswith("."):
            summary += "."

        tags = _base_tags(
            "verdi",
            "text-export",
            "tool-check",
            test_name,
            *("clock-stretching", "stretch-timeout") if "stretch" in text.lower() else (),
            sample=is_sample_fixture_text(text),
        )
        return ParsedLog(
            kind=self.kind,
            tool_name=self.tool_name,
            source_path=cite,
            line_count=len(lines),
            test_name=test_name,
            status="FAILED" if test_name or message else "",
            summary=summary,
            events=[
                ParsedEvent(severity="failure", line_no=start, message=message or summary, end_line=end)
            ]
            if message or test_name
            else [],
            source_citations=source_cites,
            log_citation=SourceCitation(cite, start, end, "verdi text"),
            symbols=_symbol_candidates(message, related, extra=sigs),
            tags=tags,
            mentioned_paths=_unique(c.path for c in source_cites),
            sample_fixture=is_sample_fixture_text(text),
            extras={"time": time_s, "related_signals": related, "message": message},
        )


# Detection order: more specific headers first. C2 should append new formats here
# (or insert before the generic compile matcher) rather than rewriting parse_log.
FORMATS: list[LogFormat] = [VerdiTextFormat(), VcsSimFormat(), VcsCompileFormat()]
_FORMAT_BY_KIND = {fmt.kind: fmt for fmt in FORMATS}


def detect_kind(text: str, path: Path, lines: Sequence[str] | None = None) -> str:
    lines = list(lines) if lines is not None else text.splitlines()
    for fmt in FORMATS:
        if fmt.detect(text, path, lines):
            return fmt.kind
    return ""


def read_log_text(path: Path | str) -> tuple[Path, str, list[str]]:
    source = Path(path)
    reject_waveform(source)
    raw = source.read_bytes()
    if b"\x00" in raw[:8192]:
        raise ValueError(
            f"Refusing binary file (waveforms and similar must not enter memory): {source}"
        )
    text = raw.decode("utf-8", errors="strict")
    lines = text.splitlines()
    if not lines:
        raise ValueError(f"source file is empty: {source}")
    return source, text, lines


def parse_log(path: Path | str, kind: str = "auto") -> ParsedLog:
    """Parse a text log. `kind` is one of LOG_KINDS (default auto-detect)."""
    source, text, lines = read_log_text(path)
    kind = (kind or "auto").strip().lower()
    if kind not in LOG_KINDS:
        raise ValueError(f"unknown log kind {kind!r}; expected one of {LOG_KINDS}")
    if kind == "auto":
        detected = detect_kind(text, source, lines)
        if not detected:
            raise ValueError(
                f"unrecognized log format: {source}. "
                "Pass --log-kind vcs_compile|vcs_sim|verdi_text, or extend the parser in C2."
            )
        kind = detected
    fmt = _FORMAT_BY_KIND[kind]
    parsed = fmt.parse(text, source, lines)
    parsed.sample_fixture = parsed.sample_fixture or is_sample_fixture_text(text)
    if parsed.sample_fixture:
        parsed.tags = _base_tags(*parsed.tags, sample=True)
    return parsed


def format_tool_result_text(
    parsed: ParsedLog,
    *,
    cite: SourceCitation,
    lines: Sequence[str] | None = None,
    sample: bool = False,
    extra_note: str = "",
) -> str:
    parts: list[str] = []
    if sample or parsed.sample_fixture:
        parts.append(
            "SAMPLE FIXTURE — parsed from a labeled sample log. "
            "Not a confirmed failure or a real tool run."
        )
        parts.append("")
    parts.append(f"tool: {parsed.tool_name}")
    if parsed.test_name:
        parts.append(f"test: {parsed.test_name}")
    if parsed.status:
        parts.append(f"status: {parsed.status}")
    if parsed.summary:
        parts.append(f"summary: {parsed.summary}")
    if parsed.source_citations:
        parts.append("source citations:")
        for src in parsed.source_citations:
            label = f" ({src.label})" if src.label else ""
            parts.append(f"  {src.loc()}{label}")
    if parsed.mentioned_paths and not parsed.source_citations:
        parts.append("mentioned paths (no line numbers in the log):")
        for mp in parsed.mentioned_paths:
            parts.append(f"  {mp}")
    notable = parsed.events
    if notable:
        parts.append("events:")
        for ev in notable:
            ident = f"{ev.event_id} " if ev.event_id else ""
            parts.append(f"  L{ev.line_no}: [{ev.severity}] {ident}{ev.message}")
    if extra_note:
        parts.append(extra_note)
    if lines is not None and cite.path == parsed.source_path:
        parts.append("")
        parts.append(f"log excerpt ({cite.loc()}):")
        parts.append(_excerpt(lines, cite.start_line, cite.end_line))
    elif lines is not None:
        parts.append("")
        parts.append(f"from log {parsed.source_path}:")
        parts.append(_excerpt(lines, parsed.log_citation.start_line if parsed.log_citation else 1, parsed.log_citation.end_line if parsed.log_citation else len(lines)))
    return "\n".join(parts).strip()


def _title_for(parsed: ParsedLog, cite: SourceCitation, *, source_window: bool = False) -> str:
    tool = {"vcs compile": "VCS compile", "vcs sim": "VCS sim", "verdi text": "Verdi text"}.get(
        parsed.tool_name, parsed.tool_name
    )
    if source_window:
        name = parsed.test_name or "source window"
        return f"{tool}: {name} source window"
    if parsed.test_name and parsed.status:
        return f"{tool}: {parsed.test_name} {parsed.status}"
    if parsed.test_name:
        return f"{tool}: {parsed.test_name}"
    if parsed.mentioned_paths:
        short = ", ".join(Path(p).stem for p in parsed.mentioned_paths[:3])
        return f"{tool}: {short}"
    return f"{tool}: {Path(parsed.source_path).name}"


def ingest_log(
    store: MemoryStore,
    path: Path | str,
    *,
    kind: str = "auto",
    sample: bool = False,
    persist: bool = True,
) -> list[MemoryItem]:
    """Parse a text log and write one or more tool_result memory items.

    Sample fixtures (SAMPLE FIXTURE header or sample=True) are tagged so they
    are never treated as confirmed failures. Raw waveform paths are rejected.
    """
    source, text, lines = read_log_text(path)
    parsed = parse_log(source, kind=kind)
    sample = bool(sample or parsed.sample_fixture)
    if parsed.log_citation is None:
        parsed.log_citation = SourceCitation(parsed.source_path, 1, max(parsed.line_count, 1))

    written: list[MemoryItem] = []
    primary = parsed.log_citation
    extras = {
        "tool": parsed.kind,
        "tool_name": parsed.tool_name,
        "log_kind": parsed.kind,
        "test_name": parsed.test_name,
        "status": parsed.status,
        "mentioned_paths": parsed.mentioned_paths,
        "source_citations": [c.loc() for c in parsed.source_citations],
        **{k: v for k, v in parsed.extras.items() if k in {"time", "errors", "warnings"}},
    }
    if sample:
        extras["sample"] = True
        if parsed.kind == "verdi_text":
            extras["not_waveform"] = True

    written.append(
        store.write(
            "tool_result",
            format_tool_result_text(parsed, cite=primary, lines=lines, sample=sample),
            primary.path,
            primary.start_line,
            primary.end_line,
            title=_title_for(parsed, primary),
            tags=parsed.tags,
            symbols=parsed.symbols,
            extras=extras,
            persist=persist,
        )
    )

    # When the log names a source window (Verdi sample: rtl/...sv:160-181),
    # also write a tool_result cited at that window so pack_context can
    # surface a path:line reference to the RTL, not only the log file.
    for src in parsed.source_citations:
        src_extras = dict(extras)
        src_extras["from_log"] = parsed.source_path
        src_extras["citation_role"] = "source_window"
        written.append(
            store.write(
                "tool_result",
                format_tool_result_text(
                    parsed,
                    cite=src,
                    lines=lines,
                    sample=sample,
                    extra_note=f"Cited source window from {parsed.source_path}.",
                ),
                src.path,
                src.start_line,
                src.end_line,
                title=_title_for(parsed, src, source_window=True),
                tags=parsed.tags,
                symbols=parsed.symbols,
                extras=src_extras,
                persist=persist,
            )
        )
    return written
