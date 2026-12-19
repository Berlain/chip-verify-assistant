"""Patch-stack atomicity (debug-loop design M5, section 3.2/7).

Each round's work copy is rebuilt from the clean baseline plus the
accepted patch stack; patches never accumulate on a dirty copy. A
candidate patch is validated and replayed on a throwaway overlay
first: any failure (whitelist violation, size cap, half-applied or
unparseable content) discards the whole round -- it never enters the
stack and produces no simulation conclusion. Accepted patches are
persisted with their round and full diff so attribution is always
"baseline + patch stack", replayable at any time. Merging back into
the original tree stays a human action.

Candidate format is whole-file replacement text per path (the harness
extracts it from the model edit); changed-line counting uses difflib
against the current stack state, so the D7 caps (<=3 files, <=200
changed lines) measure the real delta, not file size.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

MAX_PATCH_FILES = 3        # D7
MAX_PATCH_LINES = 200      # D7
_PATCH_SUFFIXES = (".v", ".sv")   # H3: RTL only


class PatchError(ValueError):
    """Candidate rejected; the round is discarded, stack unchanged."""


@dataclass
class PatchEntry:
    round: int
    files: dict[str, str]
    diff: str
    note: str = ""

    def to_record(self) -> dict[str, Any]:
        return {"round": self.round, "files": self.files,
                "diff": self.diff, "note": self.note}


@dataclass
class PatchStack:
    """Accepted patches for one task, persisted as JSON (atomic write)."""

    path: Path
    entries: list[PatchEntry] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "PatchStack":
        path = Path(path)
        if not path.is_file():
            return cls(path=path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            entries = [PatchEntry(round=int(e["round"]),
                                  files=dict(e["files"]),
                                  diff=str(e.get("diff") or ""),
                                  note=str(e.get("note") or ""))
                       for e in raw["entries"]]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise PatchError(f"patch stack {path} unreadable: {exc}") from exc
        return cls(path=path, entries=entries)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"entries": [e.to_record() for e in self.entries]},
            ensure_ascii=False, indent=1)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent),
                                   prefix=".patchstack-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def overlay(self) -> dict[str, str]:
        """Current accepted state: rel path -> replacement text."""
        out: dict[str, str] = {}
        for entry in self.entries:
            out.update(entry.files)
        return out

    def validate(self, candidate: Mapping[str, str], *,
                 baseline: Mapping[str, str],
                 allowed_paths: set[str]) -> str:
        """Validate a candidate against whitelist/caps; return its diff.

        ``baseline`` is the clean source text per registered path;
        ``allowed_paths`` is the H3 whitelist (registered RTL sources).
        Raises PatchError naming the violation; nothing is mutated.
        """
        if not candidate:
            raise PatchError("empty patch candidate")
        if len(candidate) > MAX_PATCH_FILES:
            raise PatchError(
                f"patch touches {len(candidate)} files, cap is "
                f"{MAX_PATCH_FILES} (D7); split it smaller")
        current = dict(baseline)
        current.update(self.overlay())
        diff_parts: list[str] = []
        changed = 0
        for rel, text in sorted(candidate.items()):
            rel = str(rel).replace("\\", "/")
            if rel.startswith("/") or ".." in rel.split("/"):
                raise PatchError(f"patch path escapes the work copy: {rel!r}")
            if not rel.endswith(_PATCH_SUFFIXES):
                raise PatchError(
                    f"patch path {rel!r} is not RTL (.v/.sv); TB, spec, "
                    "registry and data files are read-only (H3)")
            if rel not in allowed_paths:
                raise PatchError(
                    f"patch path {rel!r} is not a registered RTL source "
                    "for this case (H3 whitelist)")
            if not isinstance(text, str) or not text.strip():
                raise PatchError(f"patch for {rel} is empty/unparseable")
            if "SIMRUN" in text:
                raise PatchError(
                    f"patch for {rel} contains the verdict marker string (H1)")
            before = current.get(rel, "")
            diff = list(difflib.unified_diff(
                before.splitlines(keepends=True),
                text.splitlines(keepends=True),
                fromfile=f"a/{rel}", tofile=f"b/{rel}"))
            changed += sum(1 for line in diff
                           if line[:1] in "+-" and line[:3] not in ("+++", "---"))
            diff_parts.extend(diff)
        if changed > MAX_PATCH_LINES:
            raise PatchError(
                f"patch changes {changed} lines, cap is "
                f"{MAX_PATCH_LINES} (D7); split it smaller")
        if changed == 0:
            raise PatchError("patch candidate changes nothing")
        return "".join(diff_parts)

    def try_candidate(self, candidate: Mapping[str, str], *,
                      baseline: Mapping[str, str],
                      allowed_paths: set[str]) -> dict[str, str]:
        """Replay stack+candidate on a throwaway overlay (M5 atomicity).

        Returns the overlay to run with. On any failure the candidate
        is discarded whole and the stack is untouched.
        """
        self.validate(candidate, baseline=baseline,
                      allowed_paths=allowed_paths)
        overlay = self.overlay()
        overlay.update({str(k).replace("\\", "/"): v
                        for k, v in candidate.items()})
        return overlay

    def accept(self, candidate: Mapping[str, str], *, round_no: int,
               baseline: Mapping[str, str], allowed_paths: set[str],
               note: str = "") -> PatchEntry:
        """Append a validated candidate to the stack and persist it."""
        diff = self.validate(candidate, baseline=baseline,
                             allowed_paths=allowed_paths)
        entry = PatchEntry(
            round=int(round_no),
            files={str(k).replace("\\", "/"): v
                   for k, v in candidate.items()},
            diff=diff, note=note)
        self.entries.append(entry)
        try:
            self.save()
        except BaseException:
            self.entries.pop()
            raise
        return entry

    def summary(self) -> dict[str, Any]:
        return {"patch_stack_entries": len(self.entries),
                "patch_stack_rounds": [e.round for e in self.entries],
                "patch_stack_files": sorted(self.overlay())}
