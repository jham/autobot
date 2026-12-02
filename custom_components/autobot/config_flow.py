"""Config flow: one config entry per outdoor unit, listing its head units' climate entities."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

try:
    import probatio as vol  # Home Assistant 2026.10 and later
except ImportError:  # pragma: no cover
    import voluptuous as vol

from homeassistant.helpers import entity_registry as er, selector
from homeassistant.helpers.schema_config_entry_flow import (
    SchemaCommonFlowHandler,
    SchemaConfigFlowHandler,
    SchemaFlowError,
    SchemaFlowFormStep,
)

from .arbiter import IdleAction
from .const import (
    CONF_ADOPT_AFTER,
    CONF_ADOPT_EXTERNAL,
    CONF_AUTO_DEADBAND,
    CONF_CHANGEOVER_SETTLE,
    CONF_DEMAND_RATIO,
    CONF_DRY_WEIGHT,
    CONF_IDLE_ACTION,
    CONF_IDLE_SWITCH_DELAY,
    CONF_MAX_SLICE,
    CONF_MIN_RUN,
    CONF_NAME,
    CONF_START_OFFSET,
    CONF_UNITS,
    DEFAULTS,
    DOMAIN,
    arbiter_config,
)


def _units_selector(handler: SchemaCommonFlowHandler) -> selector.EntitySelector:
    """Climate entities, minus autobot's own."""
    hass = handler.parent_handler.hass
    own = [e.entity_id for e in er.async_get(hass).entities.values() if e.platform == DOMAIN]
    return selector.EntitySelector(
        selector.EntitySelectorConfig(domain="climate", multiple=True, exclude_entities=own)
    )


def _number(lo: float, hi: float, step: float, unit: str | None = None) -> selector.NumberSelector:
    config = selector.NumberSelectorConfig(
        min=lo, max=hi, step=step, mode=selector.NumberSelectorMode.BOX
    )
    if unit:
        config["unit_of_measurement"] = unit
    return selector.NumberSelector(config)


TUNING = {
    vol.Required(CONF_MIN_RUN, default=DEFAULTS[CONF_MIN_RUN]): _number(1, 240, 1, "min"),
    vol.Required(CONF_MAX_SLICE, default=DEFAULTS[CONF_MAX_SLICE]): _number(1, 480, 1, "min"),
    vol.Required(CONF_IDLE_SWITCH_DELAY, default=DEFAULTS[CONF_IDLE_SWITCH_DELAY]): _number(
        0, 60, 0.5, "min"
    ),
    vol.Required(CONF_DEMAND_RATIO, default=DEFAULTS[CONF_DEMAND_RATIO]): _number(1, 10, 0.1),
    vol.Required(CONF_START_OFFSET, default=DEFAULTS[CONF_START_OFFSET]): _number(0, 3, 0.1, "°C"),
    vol.Required(CONF_AUTO_DEADBAND, default=DEFAULTS[CONF_AUTO_DEADBAND]): _number(
        0.5, 10, 0.5, "°C"
    ),
    vol.Required(CONF_CHANGEOVER_SETTLE, default=DEFAULTS[CONF_CHANGEOVER_SETTLE]): _number(
        0, 600, 5, "s"
    ),
    vol.Required(CONF_IDLE_ACTION, default=DEFAULTS[CONF_IDLE_ACTION]): selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[a.value for a in IdleAction], translation_key=CONF_IDLE_ACTION
        )
    ),
    vol.Required(CONF_DRY_WEIGHT, default=DEFAULTS[CONF_DRY_WEIGHT]): _number(0.1, 5, 0.1),
    vol.Required(CONF_ADOPT_EXTERNAL, default=DEFAULTS[CONF_ADOPT_EXTERNAL]): (
        selector.BooleanSelector()
    ),
    vol.Required(CONF_ADOPT_AFTER, default=DEFAULTS[CONF_ADOPT_AFTER]): _number(5, 600, 5, "s"),
}


async def _user_schema(handler: SchemaCommonFlowHandler) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_NAME): selector.TextSelector(),
            vol.Required(CONF_UNITS): _units_selector(handler),
        }
    )


async def _options_schema(handler: SchemaCommonFlowHandler) -> vol.Schema:
    return vol.Schema({vol.Required(CONF_UNITS): _units_selector(handler), **TUNING})


async def _validate(handler: SchemaCommonFlowHandler, user_input: dict[str, Any]) -> dict[str, Any]:
    units = user_input.get(CONF_UNITS, [])
    if not units:
        raise SchemaFlowError("no_units")
    parent = handler.parent_handler
    own_id = getattr(getattr(parent, "config_entry", None), "entry_id", None)
    for entry in parent.hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id != own_id and set(units) & set(entry.options.get(CONF_UNITS, [])):
            raise SchemaFlowError("unit_in_use")
    if arbiter_config({**handler.options, **user_input}).validate():
        raise SchemaFlowError("bad_tuning")
    return user_input


CONFIG_FLOW = {"user": SchemaFlowFormStep(_user_schema, validate_user_input=_validate)}
OPTIONS_FLOW = {"init": SchemaFlowFormStep(_options_schema, validate_user_input=_validate)}


class AutobotConfigFlow(SchemaConfigFlowHandler, domain=DOMAIN):
    """One outdoor unit and the head units piped to it."""

    config_flow = CONFIG_FLOW
    options_flow = OPTIONS_FLOW
    options_flow_reloads = True

    def async_config_entry_title(self, options: Mapping[str, Any]) -> str:
        return options[CONF_NAME]
