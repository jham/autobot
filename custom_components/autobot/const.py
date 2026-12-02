"""Constants for autobot."""

from __future__ import annotations

from typing import Any

from .arbiter import ArbiterConfig, IdleAction

DOMAIN = "autobot"

CONF_NAME = "name"
CONF_UNITS = "units"  # climate entity ids of the head units on this outdoor unit

# Tuning. Times ending in _min are minutes, other times seconds, temperatures degrees Celsius.
CONF_START_OFFSET = "start_offset"
CONF_MIN_RUN = "min_run_min"
CONF_MAX_SLICE = "max_slice_min"
CONF_IDLE_SWITCH_DELAY = "idle_switch_delay_min"
CONF_DEMAND_RATIO = "demand_ratio"
CONF_CHANGEOVER_SETTLE = "changeover_settle"
CONF_DRY_WEIGHT = "dry_weight"
CONF_IDLE_ACTION = "idle_action"
CONF_ADOPT_EXTERNAL = "adopt_external"
CONF_ADOPT_AFTER = "adopt_after"
CONF_AUTO_DEADBAND = "auto_deadband"

DEFAULTS: dict[str, Any] = {
    CONF_START_OFFSET: 0.5,
    CONF_MIN_RUN: 15,
    CONF_MAX_SLICE: 40,
    CONF_IDLE_SWITCH_DELAY: 3,
    CONF_DEMAND_RATIO: 2.0,
    CONF_CHANGEOVER_SETTLE: 60,
    CONF_DRY_WEIGHT: 0.5,
    CONF_IDLE_ACTION: IdleAction.OFF.value,
    CONF_ADOPT_EXTERNAL: True,
    CONF_ADOPT_AFTER: 30,
    CONF_AUTO_DEADBAND: 2.0,
}

# Seconds between arbiter steps. Head-unit state changes also wake it.
TICK = 10.0
# Seconds to gather a burst of state changes into one step.
DEBOUNCE = 0.2


def option(options: dict[str, Any], key: str) -> Any:
    return options.get(key, DEFAULTS[key])


def arbiter_config(options: dict[str, Any]) -> ArbiterConfig:
    return ArbiterConfig(
        start_offset=float(option(options, CONF_START_OFFSET)),
        min_run=float(option(options, CONF_MIN_RUN)) * 60,
        max_slice=float(option(options, CONF_MAX_SLICE)) * 60,
        idle_switch_delay=float(option(options, CONF_IDLE_SWITCH_DELAY)) * 60,
        demand_ratio=float(option(options, CONF_DEMAND_RATIO)),
        changeover_settle=float(option(options, CONF_CHANGEOVER_SETTLE)),
        dry_weight=float(option(options, CONF_DRY_WEIGHT)),
        idle_action=IdleAction(option(options, CONF_IDLE_ACTION)),
    )
