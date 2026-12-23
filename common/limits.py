"""The limits that can be changed while the system runs.

They are plain dicts (name -> value). config.LIMITS describes each one.
"""
import math
from typing import Any

from config import config

Limits = dict[str, float]


def default_limits() -> Limits:
    return {name: float(spec.default) for name, spec in config.LIMITS.items()}


def check_limits(values: dict[str, Any]) -> Limits:
    """Return a complete, valid set of limits, or raise ValueError saying what is wrong."""
    unknown = set(values) - set(config.LIMITS)
    if unknown:
        raise ValueError(f"Unknown limit: {', '.join(sorted(unknown))}")
    limits: Limits = {}
    for name, spec in config.LIMITS.items():
        value = values.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{spec.label}: a number is required")
        if not spec.low <= value <= spec.high:
            raise ValueError(f"{spec.label}: must be {spec.low:g} to {spec.high:g} {spec.unit}")
        limits[name] = float(value)
    # The range in which a humidity warning clears must not be empty
    if limits["hum_high"] - limits["hum_low"] < 2 * config.HUM_GAP + 1:
        raise ValueError(f"Humidity: the limits must be at least {2 * config.HUM_GAP + 1:g} % apart")
    return limits


def describe_changes(old: Limits, new: Limits) -> str:
    """For example "Power warning above: 1200 -> 1000 W"."""
    return "; ".join(
        f"{spec.label}: {old[name]:g} → {new[name]:g} {spec.unit}"
        for name, spec in config.LIMITS.items()
        if old[name] != new[name]
    )
