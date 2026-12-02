"""Base entities, attached to the head unit's device (the esp105 board) or the outdoor unit."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import OutdoorUnit


class OutdoorEntity(Entity):
    """Something that redraws after every arbiter step."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(self, outdoor: OutdoorUnit) -> None:
        self.outdoor = outdoor

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.outdoor.add_listener(self.async_write_ha_state))


def outdoor_device(outdoor: OutdoorUnit) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, outdoor.entry.entry_id)},
        name=outdoor.entry.title,
        manufacturer="Mitsubishi Electric",
        model="Multi-split outdoor unit",
    )


class HeadUnitEntity(OutdoorEntity):
    """An entity for one head unit, shown on that head unit's device."""

    def __init__(self, hass: HomeAssistant, outdoor: OutdoorUnit, uid: str, key: str) -> None:
        super().__init__(outdoor)
        self.uid = uid
        self._attr_unique_id = f"{outdoor.entry.entry_id}_{uid}_{key}"
        source = er.async_get(hass).async_get(uid)
        device = (
            dr.async_get(hass).async_get(source.device_id)
            if source is not None and source.device_id
            else None
        )
        if device is not None:
            self.device_entry = device  # shown on the head unit's own device (the esp105 board)
        if device is None:
            # A head unit with no device: name the entity after the head unit's own.
            state = hass.states.get(uid)
            self._device_name = state.name if state else uid.split(".", 1)[1]
        else:
            self._device_name = None

    @property
    def available(self) -> bool:
        return self.outdoor.report(self.uid).available
