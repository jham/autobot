"""Per outdoor unit: which side it is on."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AutobotConfigEntry
from .coordinator import OutdoorUnit
from .entity import OutdoorEntity, outdoor_device

STATES = ["heat", "cool", "changing_to_heat", "changing_to_cool", "undecided"]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AutobotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([OutdoorMode(entry.runtime_data)])


class OutdoorMode(OutdoorEntity, SensorEntity):
    """heat, cool, changing_to_heat, changing_to_cool or undecided, with the demand on each side
    and the head units waiting as attributes."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATES
    _attr_translation_key = "outdoor_mode"

    def __init__(self, outdoor: OutdoorUnit) -> None:
        super().__init__(outdoor)
        self._attr_unique_id = f"{outdoor.entry.entry_id}_mode"
        self._attr_device_info = outdoor_device(outdoor)

    @property
    def native_value(self) -> str | None:
        r = self.outdoor.result
        if r is None:
            return None
        if r.changing_to is not None:
            return f"changing_to_{r.changing_to}"
        return r.side.value if r.side is not None else "undecided"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        r = self.outdoor.result
        if r is None:
            return {}
        return {
            "heat_demand": round(r.heat_demand, 2),
            "cool_demand": round(r.cool_demand, 2),
            "waiting": [uid for uid, st in r.units.items() if st.waiting],
        }
