"""autobot: one heat/cool side per Mitsubishi multi-split outdoor unit, with a real AUTO mode.

Each config entry is one outdoor unit and the climate entities of the head units piped to it.
autobot adds its own climate entity for each head unit, offering heat_cool (autobot's AUTO), and
hides the head unit's entity, which it then drives.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_UNITS
from .coordinator import OutdoorUnit

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CLIMATE, Platform.SENSOR]

type AutobotConfigEntry = ConfigEntry[OutdoorUnit]


async def async_setup_entry(hass: HomeAssistant, entry: AutobotConfigEntry) -> bool:
    outdoor = OutdoorUnit(hass, entry)
    await outdoor.async_start()
    _hide_head_units(hass, outdoor)
    entry.runtime_data = outdoor
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AutobotConfigEntry) -> bool:
    await entry.runtime_data.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Show the head units' own entities again."""
    registry = er.async_get(hass)
    for uid in entry.options.get(CONF_UNITS, []):
        _unhide(registry, uid)
    await OutdoorUnit.async_remove_store(hass, entry)


def _unhide(registry: er.EntityRegistry, uid: str) -> None:
    e = registry.async_get(uid)
    if e is not None and e.hidden_by is er.RegistryEntryHider.INTEGRATION:
        registry.async_update_entity(uid, hidden_by=None)


def _hide_head_units(hass: HomeAssistant, outdoor: OutdoorUnit) -> None:
    """Hide each head unit's climate entity the first time autobot takes it over, so dashboards
    and voice assistants use autobot's instead. One the user shows again stays shown."""
    registry = er.async_get(hass)
    for uid in [u for u in outdoor.hidden if u not in outdoor.units]:
        _unhide(registry, uid)  # dropped from this outdoor unit
    hidden = [u for u in outdoor.hidden if u in outdoor.units]
    for uid in outdoor.units:
        if uid in hidden:
            continue
        e = registry.async_get(uid)
        if e is None:
            continue  # no unique id, so it can't be hidden
        if e.hidden_by is None:
            registry.async_update_entity(uid, hidden_by=er.RegistryEntryHider.INTEGRATION)
        hidden.append(uid)
    if hidden != outdoor.hidden:
        outdoor.hidden = hidden
        outdoor.save()
