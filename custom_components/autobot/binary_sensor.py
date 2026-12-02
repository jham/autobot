"""Per head unit: waiting for the outdoor unit to come round to its side."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AutobotConfigEntry
from .coordinator import OutdoorUnit
from .entity import HeadUnitEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AutobotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    outdoor = entry.runtime_data
    async_add_entities(Waiting(hass, outdoor, uid) for uid in outdoor.units)


class Waiting(HeadUnitEntity, BinarySensorEntity):
    """On while the unit is calling but the outdoor unit is on the other side or changing over."""

    _attr_translation_key = "waiting"

    def __init__(self, hass: HomeAssistant, outdoor: OutdoorUnit, uid: str) -> None:
        super().__init__(hass, outdoor, uid, "waiting")
        if self._device_name is not None:
            self._attr_has_entity_name = False
            self._attr_name = f"{self._device_name} waiting for outdoor unit"

    @property
    def is_on(self) -> bool | None:
        st = self.outdoor.status(self.uid)
        return st.waiting if st else None
