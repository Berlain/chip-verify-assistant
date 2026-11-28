"""Extract a short cited text window from a VCD; never ingest the raw wave."""

from __future__ import annotations

import re
from pathlib import Path

from ingest.memory import MemoryStore, reject_waveform, is_waveform_path

from .paths import assert_not_default_memory, repo_root

# Signals we care about in the I2C-lite prototype (suffix match).
_FOCUS = (
    "scl_i",
    "sda_i",
    "sda_oe",
    "stretch_o",
    "timeout_o",
    "ack_ok_o",
    "busy_o",
    "state",
    "last_byte_o",
    "shreg",
)

_VAR_RE = re.compile(
    r"^\$var\s+\w+\s+(\d+)\s+(\S+)\s+(\S+)(?:\s+(\[\d+(?::\d+)?\]))?\s+\$end"
)


def extract_wave_text(
    vcd_path: Path,
    out_path: Path,
    *,
    fail_time: int | None = None,
    log_path: Path | None = None,
    window: int = 80000,
    max_rows: int = 80,
) -> Path:
    """Write a plain-text window of signal values around fail_time.

    `window` is in the VCD timescale units (this DUT uses 1ps; sim $time is also ps).
    The raw VCD is not copied into the extract.
    """
    vcd_path = Path(vcd_path)
    if not vcd_path.is_file():
        raise FileNotFoundError(vcd_path)

    id_to_name: dict[str, str] = {}
    focus_ids: dict[str, str] = {}
    scopes: list[str] = []
    changes: list[tuple[int, str, str]] = []  # time, name, value
    time = 0
    timescale = "1ps"

    def _in_focus(name: str) -> bool:
        leaf = name.split(".")[-1].split("[")[0]
        return leaf in _FOCUS

    with vcd_path.open(encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("$timescale"):
                # "$timescale 1ps $end" or split across lines — handle one-line form.
                m = re.search(r"\$timescale\s+(\S+)", line)
                if m and m.group(1) != "$end":
                    timescale = m.group(1)
                continue
            if line.startswith("$scope"):
                parts = line.split()
                if len(parts) >= 3:
                    scopes.append(parts[2])
                continue
            if line.startswith("$upscope"):
                if scopes:
                    scopes.pop()
                continue
            m = _VAR_RE.match(line)
            if m:
                width, ident, name, _idx = m.group(1), m.group(2), m.group(3), m.group(4)
                hier = ".".join(scopes + [name])
                # Prefer the DUT instance name when the same ident is reused.
                id_to_name[ident] = hier
                if _in_focus(name):
                    focus_ids[ident] = hier
                continue
            if line.startswith("$dumpvars") or line.startswith("$end") or line.startswith("$enddefinitions"):
                continue
            if line.startswith("#"):
                try:
                    time = int(line[1:].split()[0])
                except ValueError:
                    pass
                continue
            ident = None
            value = None
            if line[0] in "01xzXZ" and len(line) >= 2 and not line.startswith("b") and not line.startswith("B"):
                value, ident = line[0], line[1:]
            elif line[0] in "bBrR" and " " in line:
                value, ident = line.split(None, 1)
                value = value[1:] if value[0] in "bB" else value
            if ident and ident in focus_ids:
                changes.append((time, focus_ids[ident], value if value is not None else "?"))

    if fail_time is None:
        fail_time = changes[-1][0] if changes else 0
    lo = max(0, fail_time - window)
    hi = fail_time + window
    rows = [(t, n, v) for t, n, v in changes if lo <= t <= hi]
    if len(rows) > max_rows:
        # Keep a slice around the fail time.
        idx = 0
        for i, (t, _n, _v) in enumerate(rows):
            if t >= fail_time:
                idx = i
                break
        start = max(0, idx - max_rows // 2)
        rows = rows[start : start + max_rows]

    lines = [
        "WAVE TEXT EXTRACT — not a raw waveform. Do not ingest the source VCD/FST/FSDB.",
        f"source_vcd: {vcd_path}",
        f"timescale: {timescale}",
        f"fail_time: {fail_time}",
        f"window: {lo}-{hi} ({window} either side of fail_time)",
    ]
    if log_path:
        lines.append(f"sim_log: {log_path}")
    lines.append("columns: time  signal  value")
    lines.append("")
    if not rows:
        lines.append("(no focused signal changes in this window)")
    else:
        for t, name, value in rows:
            mark = "  << fail" if t == fail_time else ""
            # Use the leaf-ish name to keep the extract short.
            short = name
            if ".dut." in name:
                short = "dut." + name.split(".dut.", 1)[1]
            elif "." in name:
                short = name.split(".", 1)[-1] if name.count(".") == 1 else ".".join(name.split(".")[-2:])
            lines.append(f"  {t}  {short}={value}{mark}")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def ingest_wave_text(
    text_path: Path,
    memory_path: Path,
    *,
    root: Path | None = None,
    title: str | None = None,
) -> list[str]:
    """Store the extract as a cited tool_result. Raw wave paths are rejected."""
    root = root or repo_root()
    text_path = Path(text_path)
    reject_waveform(text_path)
    memory_path = assert_not_default_memory(memory_path, root)
    memory_path.parent.mkdir(parents=True, exist_ok=True)
    store = MemoryStore(memory_path)
    if memory_path.is_file():
        store = MemoryStore.load(memory_path)
        store.path = memory_path
    lines = text_path.read_text(encoding="utf-8").splitlines()
    end = max(1, len(lines))
    # Cite the header plus the first data rows (or the whole short file).
    cite_end = min(end, 40)
    rel = str(text_path)
    try:
        rel = str(text_path.resolve().relative_to(root.resolve()))
    except ValueError:
        rel = str(text_path)
    item = store.write_from_file(
        "tool_result",
        text_path,
        path=rel,
        start_line=1,
        end_line=cite_end,
        title=title or "Opensim wave text extract",
        tags=["opensim", "wave_text", "not_waveform"],
        extras={"sample": True, "opensim": True, "not_waveform": True},
    )
    return [item.citation()]


def refuse_if_waveform(path: Path) -> None:
    reject_waveform(path)


def is_wave(path: Path) -> bool:
    return is_waveform_path(path)
