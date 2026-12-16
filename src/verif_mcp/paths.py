"""Resolve project root, index, and memory paths. All local; no network."""

from __future__ import annotations

import os
from pathlib import Path

_DEFAULT_INDEX = "data/index/i2c_chunks.jsonl"
_DEFAULT_MEMORY = "data/memory/verif_memory.jsonl"
_DEFAULT_TASKS = "data/tasks"
_DEFAULT_REGISTRY = "configs/regress.toml"
_DEFAULT_SIMRUN = "data/simrun"


def project_root() -> Path:
    raw = os.environ.get("VERIF_ROOT", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    # src/verif_mcp/paths.py -> repository root
    return Path(__file__).resolve().parents[2]


def _resolve(raw: str, root: Path) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = root / path
    return path.resolve()


def index_path(root: Path | None = None) -> Path:
    root = root or project_root()
    return _resolve(os.environ.get("VERIF_INDEX", _DEFAULT_INDEX), root)


def memory_path(root: Path | None = None) -> Path:
    root = root or project_root()
    return _resolve(os.environ.get("VERIF_MEMORY", _DEFAULT_MEMORY), root)


def tasks_path(root: Path | None = None) -> Path:
    root = root or project_root()
    return _resolve(os.environ.get("VERIF_TASKS_DIR", _DEFAULT_TASKS), root)


def registry_path(root: Path | None = None) -> Path:
    root = root or project_root()
    return _resolve(os.environ.get("VERIF_SIMRUN_REGISTRY",
                                   _DEFAULT_REGISTRY), root)


def simrun_path(root: Path | None = None) -> Path:
    root = root or project_root()
    return _resolve(os.environ.get("VERIF_SIMRUN_DIR", _DEFAULT_SIMRUN),
                    root)
