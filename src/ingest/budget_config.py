"""Budget tier configuration (stage 2 of docs/budget-tiers-design.md).

Priority, low to high: code defaults < configs/budget.toml < environment
(VERIF_BUDGET_TIER / VERIF_BUDGET_MAX_TIER) < CLI/MCP parameters.

Only tier names are configurable here. Bucket ratios stay an internal
design decision and are deliberately not exposed in the file or the
environment. Invalid values raise BudgetConfigError naming the field;
nothing is silently ignored. A requested tier above max_tier is not an
error: resolve_tier downgrades it and marks tier_capped in the summary.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .pack import DEFAULT_TIER, HARD_MAX_INPUT_BUDGET, TIERS

ENV_TIER = "VERIF_BUDGET_TIER"
ENV_MAX_TIER = "VERIF_BUDGET_MAX_TIER"
ENV_CONFIG_PATH = "VERIF_BUDGET_CONFIG"
_KNOWN_FIELDS = ("default_tier", "max_tier")


class BudgetConfigError(ValueError):
    """Invalid budget configuration; message names the offending field."""


@dataclass(frozen=True)
class BudgetConfig:
    """Effective tier configuration after all layers are merged.

    ``tier`` is None when no layer above the code default named a tier,
    so callers can keep the legacy bare-``--budget`` path byte-identical.
    ``default_tier`` is always the effective default (lookup if unset).
    """

    tier: str | None
    max_tier: str | None
    default_tier: str
    tier_source: str  # code / file / env / parameter
    max_tier_source: str  # none / file / env
    config_path: Path | None


def _validate_tier(value: object, field: str) -> str:
    if not isinstance(value, str) or value not in TIERS:
        raise BudgetConfigError(
            f"{field}: unknown budget tier {value!r} "
            f"(expected one of {sorted(TIERS)})"
        )
    if TIERS[value].input_budget > HARD_MAX_INPUT_BUDGET:
        raise BudgetConfigError(
            f"{field}: tier {value!r} exceeds the {HARD_MAX_INPUT_BUDGET} "
            "hard top, which configuration cannot raise"
        )
    return value


def _parse_toml_fallback(text: str, path: Path) -> dict:
    """Minimal parser for flat ``key = "value"`` files (Python < 3.11).

    Only the shape configs/budget.toml uses is supported; anything else
    is a clear error rather than a guess.
    """
    data: dict[str, str] = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"([^"]*)"\s*(?:#.*)?', line)
        if not match:
            raise BudgetConfigError(
                f"{path}:{lineno}: unsupported TOML syntax without tomllib "
                "(Python < 3.11 fallback only accepts flat key = \"value\" "
                "lines); upgrade Python or simplify the file"
            )
        data[match.group(1)] = match.group(2)
    return data


def load_config_file(path: Path) -> dict[str, str]:
    """Parse and validate configs/budget.toml; unknown fields are errors."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise BudgetConfigError(f"{path}: cannot read budget config ({exc})") from exc
    try:
        import tomllib
    except ModuleNotFoundError:  # Python < 3.11
        data = _parse_toml_fallback(raw.decode("utf-8", "replace"), path)
    else:
        try:
            data = tomllib.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise BudgetConfigError(f"{path}: invalid TOML ({exc})") from exc
    unknown = sorted(set(data) - set(_KNOWN_FIELDS))
    if unknown:
        raise BudgetConfigError(
            f"{path}: unknown field(s) {unknown}; only {_KNOWN_FIELDS} are "
            "configurable (bucket sizes are not exposed)"
        )
    return {field: _validate_tier(data[field], f"{path}: {field}")
            for field in _KNOWN_FIELDS if field in data}


def find_config_path(environ: Mapping[str, str]) -> Path | None:
    """Locate budget.toml: explicit env path, then cwd, then repo root."""
    explicit = environ.get(ENV_CONFIG_PATH, "").strip()
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise BudgetConfigError(
                f"{ENV_CONFIG_PATH}={explicit!r}: file does not exist"
            )
        return path
    cwd_candidate = Path.cwd() / "configs" / "budget.toml"
    if cwd_candidate.is_file():
        return cwd_candidate
    repo_candidate = Path(__file__).resolve().parents[2] / "configs" / "budget.toml"
    if repo_candidate.is_file():
        return repo_candidate
    return None


def resolve_budget_config(
    cli_tier: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    config_path: Path | None = None,
    parameter_name: str = "--tier",
) -> BudgetConfig:
    """Merge code defaults < file < environment < parameter.

    ``config_path`` overrides discovery (tests); pass a missing path to
    force the no-file behaviour.
    """
    env = os.environ if environ is None else environ
    path = config_path if config_path is not None else find_config_path(env)
    file_values: dict[str, str] = {}
    if path is not None and path.is_file():
        file_values = load_config_file(path)

    tier: str | None = None
    tier_source = "code"
    if "default_tier" in file_values:
        tier, tier_source = file_values["default_tier"], "file"
    env_tier = env.get(ENV_TIER, "").strip()
    if env_tier:
        tier = _validate_tier(env_tier, ENV_TIER)
        tier_source = "env"
    if cli_tier is not None:
        tier = _validate_tier(cli_tier, parameter_name)
        tier_source = "parameter"

    max_tier: str | None = None
    max_tier_source = "none"
    if "max_tier" in file_values:
        max_tier, max_tier_source = file_values["max_tier"], "file"
    env_max = env.get(ENV_MAX_TIER, "").strip()
    if env_max:
        max_tier = _validate_tier(env_max, ENV_MAX_TIER)
        max_tier_source = "env"

    return BudgetConfig(
        tier=tier,
        max_tier=max_tier,
        default_tier=tier if tier is not None else DEFAULT_TIER,
        tier_source=tier_source,
        max_tier_source=max_tier_source,
        config_path=path if path is not None and path.is_file() else None,
    )


def check_budget_config(
    environ: Mapping[str, str] | None = None,
    config_path: Path | None = None,
) -> tuple[bool, list[str]]:
    """Validation for scripts/check-offline. Returns (ok, report lines).

    Only tier names are reported, never paths beyond the config file name
    or any environment values other than the two tier variables.
    """
    try:
        cfg = resolve_budget_config(environ=environ, config_path=config_path)
    except BudgetConfigError as exc:
        return False, [f"FAIL  budget config: {exc}"]
    lines = [
        f"OK    budget default tier={cfg.default_tier} (source: {cfg.tier_source})",
        "OK    budget max tier="
        + (f"{cfg.max_tier} (source: {cfg.max_tier_source})"
           if cfg.max_tier else "(unset, hard top 128K applies)"),
    ]
    if cfg.config_path is not None:
        lines.append("OK    configs/budget.toml parsed and within the hard top")
    return True, lines
