"""Budget tier + stop-limit configuration.

Priority, low to high: code defaults < configs/budget.toml < environment
(VERIF_BUDGET_TIER / VERIF_BUDGET_MAX_TIER / VERIF_STOP_ENABLED) <
CLI/MCP parameters.

Tier names and the A5 stop thresholds (``[stop]`` table, debug-loop
design section 5) are configurable here; bucket ratios stay an internal
design decision and are deliberately not exposed. Changing a stop
threshold is a config edit, never a code change. Invalid values raise
BudgetConfigError naming the field; nothing is silently ignored. A
requested tier above max_tier is not an error: resolve_tier downgrades
it and marks tier_capped in the summary. Stop enforcement defaults to
enabled at the reference thresholds; ``enabled = false`` in ``[stop]``
or ``VERIF_STOP_ENABLED=off`` restores stage-6 observe-only accounting
for the site calibration period.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .pack import DEFAULT_TIER, HARD_MAX_INPUT_BUDGET, TIERS
from .tasks import DEFAULT_STOP_LIMITS, StopLimits, TaskError

ENV_TIER = "VERIF_BUDGET_TIER"
ENV_MAX_TIER = "VERIF_BUDGET_MAX_TIER"
ENV_CONFIG_PATH = "VERIF_BUDGET_CONFIG"
ENV_STOP_ENABLED = "VERIF_STOP_ENABLED"
_KNOWN_FIELDS = ("default_tier", "max_tier")
# [stop] fields: enabled (bool) + thresholds (positive number; 0
# disables that dimension). Names match StopLimits fields.
_STOP_FIELDS = (
    "enabled", "lookup_rounds", "locate_rounds", "debug_rounds",
    "no_progress_rounds", "total_tokens", "token_basis",
    "sim_consecutive_timeouts",
    "sim_runs_per_round", "sim_seconds_total", "tool_calls_per_round",
)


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
    """Minimal parser for the budget.toml shape (Python < 3.11).

    Supports flat ``key = "value"`` tier lines plus a ``[stop]`` table
    of bool/number values; anything else is a clear error rather than
    a guess.
    """
    data: dict = {}
    section: dict | None = None
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        header = re.fullmatch(r"\[([A-Za-z_][A-Za-z0-9_]*)\]", line)
        if header:
            if header.group(1) != "stop":
                raise BudgetConfigError(
                    f"{path}:{lineno}: unknown table "
                    f"[{header.group(1)}]; only [stop] is supported")
            section = data.setdefault("stop", {})
            continue
        match = re.fullmatch(
            r'([A-Za-z_][A-Za-z0-9_]*)\s*=\s*'
            r'("[^"]*"|true|false|[0-9]+(?:\.[0-9]+)?)\s*(?:#.*)?', line)
        if not match:
            raise BudgetConfigError(
                f"{path}:{lineno}: unsupported TOML syntax without tomllib "
                "(Python < 3.11 fallback only accepts flat key = \"value\" "
                "lines and a [stop] table of bool/number values); "
                "upgrade Python or simplify the file")
        key, raw_value = match.group(1), match.group(2)
        if raw_value.startswith('"'):
            value: object = raw_value[1:-1]
        elif raw_value in ("true", "false"):
            value = raw_value == "true"
        elif "." in raw_value:
            value = float(raw_value)
        else:
            value = int(raw_value)
        target = section if section is not None else data
        target[key] = value
    return data

def _load_raw_config(path: Path) -> dict:
    """Parse budget.toml (tiers + [stop]); unknown fields are errors."""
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
    unknown = sorted(set(data) - set(_KNOWN_FIELDS) - {"stop"})
    if unknown:
        raise BudgetConfigError(
            f"{path}: unknown field(s) {unknown}; only {_KNOWN_FIELDS} "
            "and the [stop] table are configurable (bucket sizes are "
            "not exposed)"
        )
    stop = data.get("stop")
    if stop is not None:
        if not isinstance(stop, dict):
            raise BudgetConfigError(
                f"{path}: [stop] must be a table, got {stop!r}")
        unknown_stop = sorted(set(stop) - set(_STOP_FIELDS))
        if unknown_stop:
            raise BudgetConfigError(
                f"{path}: [stop] unknown field(s) {unknown_stop}; "
                f"only {_STOP_FIELDS} are configurable")
    return data


def load_config_file(path: Path) -> dict[str, str]:
    """Parse and validate configs/budget.toml tier fields.

    The [stop] table is validated for shape here too (unknown fields
    error); use resolve_stop_limits for its values.
    """
    data = _load_raw_config(path)
    return {field: _validate_tier(data[field], f"{path}: {field}")
            for field in _KNOWN_FIELDS if field in data}


def _stop_limits_from_table(stop: dict, path: Path | None) -> StopLimits:
    """StopLimits from a [stop] table; 0 disables one dimension."""
    kwargs: dict = {}
    for field_name in _STOP_FIELDS:
        if field_name not in stop:
            continue
        value = stop[field_name]
        where = f"{path}: stop.{field_name}" if path else f"stop.{field_name}"
        if field_name == "enabled":
            if not isinstance(value, bool):
                raise BudgetConfigError(
                    f"{where}: expected true/false, got {value!r}")
            kwargs[field_name] = value
            continue
        if field_name == "token_basis":
            if value not in ("total", "non_cache"):
                raise BudgetConfigError(
                    f"{where}: expected 'total' or 'non_cache', "
                    f"got {value!r}")
            kwargs[field_name] = value
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BudgetConfigError(
                f"{where}: expected a positive number (0 disables "
                f"the dimension), got {value!r}")
        if value < 0:
            raise BudgetConfigError(
                f"{where}: must not be negative, got {value!r}")
        kwargs[field_name] = None if value == 0 else value
    try:
        return StopLimits(**{**{
            name: getattr(DEFAULT_STOP_LIMITS, name)
            for name in _STOP_FIELDS}, **kwargs})
    except TaskError as exc:
        raise BudgetConfigError(str(exc)) from exc


def resolve_stop_limits(
    environ: Mapping[str, str] | None = None,
    config_path: Path | None = None,
) -> StopLimits:
    """Effective A5 stop limits: code defaults < [stop] file < env.

    ``VERIF_STOP_ENABLED`` (on/off/true/false/1/0) overrides only the
    enabled switch -- the calibration-period escape hatch. Thresholds
    themselves live in configs/budget.toml ``[stop]`` so a site tunes
    them without code changes. Invalid values name the field/variable.
    """
    env = os.environ if environ is None else environ
    path = config_path if config_path is not None else find_config_path(env)
    limits = DEFAULT_STOP_LIMITS
    if path is not None and path.is_file():
        data = _load_raw_config(path)
        if isinstance(data.get("stop"), dict):
            limits = _stop_limits_from_table(data["stop"], path)
    raw_enabled = env.get(ENV_STOP_ENABLED, "").strip().lower()
    if raw_enabled:
        if raw_enabled in ("on", "true", "1", "yes"):
            enabled = True
        elif raw_enabled in ("off", "false", "0", "no"):
            enabled = False
        else:
            raise BudgetConfigError(
                f"{ENV_STOP_ENABLED}={raw_enabled!r}: expected on/off "
                "(true/false/1/0 also accepted)")
        if enabled != limits.enabled:
            limits = StopLimits(**{
                **{name: getattr(limits, name) for name in _STOP_FIELDS},
                "enabled": enabled})
    return limits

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
        stop = resolve_stop_limits(environ=environ, config_path=config_path)
    except BudgetConfigError as exc:
        return False, [f"FAIL  budget config: {exc}"]
    lines = [
        f"OK    budget default tier={cfg.default_tier} (source: {cfg.tier_source})",
        "OK    budget max tier="
        + (f"{cfg.max_tier} (source: {cfg.max_tier_source})"
           if cfg.max_tier else "(unset, hard top 128K applies)"),
    ]
    lines.append(
        "OK    stop enforcement "
        + ("enabled (debug 20 / locate 10 rounds, same-signature "
           f"{stop.no_progress_rounds}, total tokens {stop.total_tokens} "
           f"({stop.token_basis} basis); "
           "thresholds in configs/budget.toml [stop])"
           if stop.enabled else
           "disabled (observe-only accounting; VERIF_STOP_ENABLED=on "
           "or [stop] enabled=true to enforce)"))
    if cfg.config_path is not None:
        lines.append("OK    configs/budget.toml parsed and within the hard top")
    return True, lines
