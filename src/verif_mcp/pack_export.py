"""Write pack_context text to workspace files for hosts that truncate large tool results.

DeepSeek Harness 0.2.2-rc.5 spills tool results above maxInlineTokens (default 12500)
and the read tool caps a line at 2000 characters and a call at 50KiB / 2000 lines.
Inlining retrieved_text as one JSON string therefore loses the middle of the pack.

When VERIF_PACK_DIR is set to a directory the model can read, pack_context writes
wrapped, size-capped part files and returns a short result (stats, complete
path:start-end citations, and those paths). Pack budgets are unchanged.

This module never raises input_budget / retrieved 20K / memory 6K defaults.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

# Stay under DSH read caps (2000 lines, 50KiB, 2000 chars/line) and under the
# default spill window (~12500 tokens / ~50k chars including line-number prefixes).
PART_MAX_BYTES = 20_000
PART_MAX_LINES = 900
WRAP_AT = 1800

# Stable-prefix assembly order for the harness (docs/budget-tiers-design.md
# 5.2): unchanged content first so vLLM prefix caching can reuse the prefix,
# per-request content last. Pack contents and citations are unchanged; only
# the concatenation order is prescribed.
ASSEMBLY_ORDER = (
    "system_prompt",
    "verification_memory",
    "retrieved_context",
    "failure_log",
    "user_question",
)

READ_INSTRUCTIONS = (
    "The packed retrieved_text and memory_text were written to the workspace "
    "files listed in pack_files (this is the same first pack, not a new retrieval). "
    "The host truncates oversized inline JSON, so you must read every listed file "
    "in full before answering. Use the read tool; if a file is longer than one "
    "window, continue with offset/limit until the end. Do not call pack_context "
    "again. Do not concatenate stepwise follow-up packs into this window. "
    "Cite only path:start-end values from this pack. Assemble the model "
    "message stable-prefix first: system prompt, then memory_text, then "
    "retrieved_text, then log_text (debug failure-log bucket, when present), "
    "with the user question last (vLLM prefix caching)."
)


def pack_export_dir() -> Path | None:
    raw = (os.environ.get("VERIF_PACK_DIR") or "").strip()
    if not raw:
        return None
    return Path(raw)


def wrap_text(text: str, wrap_at: int = WRAP_AT) -> str:
    """Break over-long lines so a later read is not mid-line truncated."""
    if not text:
        return ""
    out: list[str] = []
    for line in text.splitlines():
        if len(line) <= wrap_at:
            out.append(line)
            continue
        start = 0
        n = len(line)
        while start < n:
            end = min(start + wrap_at, n)
            if end < n:
                brk = line.rfind(" ", start + wrap_at // 2, end)
                if brk > start:
                    end = brk + 1
            out.append(line[start:end].rstrip() if end < n else line[start:end])
            start = end
    if text.endswith("\n"):
        return "\n".join(out) + "\n"
    return "\n".join(out)


def split_parts(text: str, *, max_bytes: int = PART_MAX_BYTES, max_lines: int = PART_MAX_LINES) -> list[str]:
    wrapped = wrap_text(text)
    if not wrapped:
        return [""]
    lines = wrapped.splitlines(keepends=True)
    parts: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0
    for line in lines:
        encoded = line.encode("utf-8")
        if current and (
            len(current) >= max_lines or current_bytes + len(encoded) > max_bytes
        ):
            parts.append(current)
            current = []
            current_bytes = 0
        current.append(line)
        current_bytes += len(encoded)
    if current:
        parts.append(current)
    return ["".join(p) for p in parts] or [""]


def _slug(query: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (query or "").strip()).strip("-").lower()
    return (slug or "query")[:48]


def _refs(citations: list[dict[str, Any]] | None) -> list[str]:
    refs: list[str] = []
    for item in citations or []:
        path = item.get("path")
        start = item.get("start_line")
        end = item.get("end_line")
        if path is not None and start is not None and end is not None:
            refs.append(f"{path}:{start}-{end}")
        elif item.get("citation"):
            refs.append(str(item["citation"]))
    return refs


def export_pack(
    *,
    query: str,
    retrieved_text: str,
    memory_text: str,
    retrieved_citations: list[dict[str, Any]],
    memory_citations: list[dict[str, Any]],
    log_text: str = "",
    log_citations: list[dict[str, Any]] | None = None,
    task_summary_text: str = "",
    dest_root: Path | None = None,
) -> dict[str, Any] | None:
    """Write pack files and return the short fields to merge into the tool result.

    Returns None when VERIF_PACK_DIR is unset (caller should inline the text).
    """
    root = dest_root if dest_root is not None else pack_export_dir()
    if root is None:
        return None
    root = root.expanduser()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = root / f"{stamp}-{_slug(query)}"
    dest.mkdir(parents=True, exist_ok=True)

    # pack_files are listed in stable-prefix assembly order: memory
    # (changes slowly) before retrieved context (per request).
    pack_files: list[dict[str, Any]] = []
    if task_summary_text:
        # Instruction-bucket content (stage 6 task state summary).
        task_path = dest / "task-summary.txt"
        task_path.write_text(task_summary_text, encoding="utf-8")
        pack_files.append({
            "role": "task_summary_text",
            "path": str(task_path.resolve()),
            "bytes": task_path.stat().st_size,
            "lines": task_summary_text.count("\n") + 1,
        })
    memory_path = dest / "memory.txt"
    memory_path.write_text(memory_text or "", encoding="utf-8")
    pack_files.append(
        {
            "role": "memory_text",
            "path": str(memory_path.resolve()),
            "bytes": memory_path.stat().st_size,
            "lines": (memory_text or "").count("\n")
            + (0 if (memory_text or "").endswith("\n") or not (memory_text or "") else 1),
        }
    )

    retrieved_parts = split_parts(retrieved_text or "")
    for i, part in enumerate(retrieved_parts, start=1):
        name = f"retrieved-part-{i:02d}.txt"
        path = dest / name
        path.write_text(part, encoding="utf-8")
        pack_files.append(
            {
                "role": "retrieved_text",
                "part": i,
                "of": len(retrieved_parts),
                "path": str(path.resolve()),
                "bytes": path.stat().st_size,
                "lines": part.count("\n") + (0 if part.endswith("\n") or not part else 1),
            }
        )

    # Failure log is the most volatile content: after retrieved, before
    # the user question (stable-prefix assembly order).
    if log_text:
        log_parts = split_parts(log_text)
        for i, part in enumerate(log_parts, start=1):
            name = f"log-part-{i:02d}.txt"
            path = dest / name
            path.write_text(part, encoding="utf-8")
            pack_files.append(
                {
                    "role": "log_text",
                    "part": i,
                    "of": len(log_parts),
                    "path": str(path.resolve()),
                    "bytes": path.stat().st_size,
                    "lines": part.count("\n") + (0 if part.endswith("\n") or not part else 1),
                }
            )

    cites = {
        "retrieved_citations": retrieved_citations,
        "memory_citations": memory_citations,
        "log_citations": log_citations or [],
        "retrieved_citation_refs": _refs(retrieved_citations),
        "memory_citation_refs": _refs(memory_citations),
        "log_citation_refs": _refs(log_citations),
    }
    cites_path = dest / "citations.json"
    cites_path.write_text(json.dumps(cites, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pack_files.append(
        {
            "role": "citations",
            "path": str(cites_path.resolve()),
            "bytes": cites_path.stat().st_size,
        }
    )

    manifest = {
        "query": query,
        "pack_dir": str(dest.resolve()),
        "pack_files": pack_files,
        "retrieved_citation_refs": cites["retrieved_citation_refs"],
        "memory_citation_refs": cites["memory_citation_refs"],
        "log_citation_refs": cites["log_citation_refs"],
        "note": "Same first pack as this pack_context call; budgets were not raised.",
        "assembly_order": list(ASSEMBLY_ORDER),
    }
    (dest / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return {
        "pack_dir": str(dest.resolve()),
        "pack_files": pack_files,
        "pack_read_instructions": READ_INSTRUCTIONS,
        "retrieved_citation_refs": cites["retrieved_citation_refs"],
        "memory_citation_refs": cites["memory_citation_refs"],
        "log_citation_refs": cites["log_citation_refs"],
        "assembly_order": list(ASSEMBLY_ORDER),
        "retrieved_text_inline": False,
        "memory_text_inline": False,
        "log_text_inline": False,
    }
