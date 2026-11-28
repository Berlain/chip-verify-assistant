"""Repo paths for the opensim prototype."""

from __future__ import annotations

from pathlib import Path

GOLDEN_TESTS = (
    "test_addr_ack",
    "test_nack_unknown_addr",
    "test_clock_stretch",
    "test_stretch_timeout",
)

DEFAULT_FIXTURE_MEMORY = Path("data/memory/samples/opensim_fixture_memory.jsonl")
DEFAULT_MEMORY = Path("data/memory/verif_memory.jsonl")
DUT_REL = Path("sim/rtl/i2c_lite_target.sv")


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def sim_dir(root: Path | None = None) -> Path:
    return (root or repo_root()) / "sim"


def dut_path(root: Path | None = None) -> Path:
    return (root or repo_root()) / DUT_REL


def tb_path(test_name: str, root: Path | None = None) -> Path:
    top = top_module(test_name)
    return sim_dir(root) / "tb" / f"{top}.sv"


def top_module(test_name: str) -> str:
    name = test_name.strip()
    if name.startswith("test_"):
        return "tb_" + name[len("test_") :]
    if name.startswith("tb_"):
        return name
    return f"tb_{name}"


def test_name_from_top(top: str) -> str:
    if top.startswith("tb_"):
        return "test_" + top[len("tb_") :]
    return top


def default_memory_path(root: Path | None = None) -> Path:
    return (root or repo_root()) / DEFAULT_MEMORY


def fixture_memory_path(root: Path | None = None) -> Path:
    return (root or repo_root()) / DEFAULT_FIXTURE_MEMORY


def assert_not_default_memory(path: Path, root: Path | None = None) -> Path:
    """Refuse to write the project default memory store from opensim flows."""
    path = Path(path)
    default = default_memory_path(root).resolve()
    resolved = path if path.is_absolute() else (root or repo_root()) / path
    if resolved.resolve() == default:
        raise ValueError(
            "opensim will not write data/memory/verif_memory.jsonl; "
            "pass a fixture memory path such as "
            "data/memory/samples/opensim_fixture_memory.jsonl"
        )
    return resolved
