"""One climate entity per head unit, offering autobot's AUTO (heat_cool) on top of the head
unit's own modes."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AutobotConfigEntry
from .arbiter import Mode
from .coordinator import OutdoorUnit
from .entity import HeadUnitEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AutobotConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    outdoor = entry.runtime_data
    async_add_entities(AutobotClimate(hass, outdoor, uid) for uid in outdoor.units)


class AutobotClimate(HeadUnitEntity, ClimateEntity):
    """The head unit as the user sees it. heat_cool is autobot's AUTO: a low and a high
    setpoint, with autobot choosing heat or cool in step with the rest of the outdoor unit."""

    _attr_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(self, hass: HomeAssistant, outdoor: OutdoorUnit, uid: str) -> None:
        super().__init__(hass, outdoor, uid, "climate")
        self._attr_name = self._device_name  # None: the device's main entity

    @property
    def _req(self):
        return self.outdoor.requests[self.uid]

    # -- what it offers -----------------------------------------------------------------------

    @property
    def hvac_modes(self) -> list[HVACMode]:
        return [HVACMode(m.value) for m in self.outdoor.info(self.uid).hvac_modes]

    @property
    def fan_modes(self) -> list[str] | None:
        return list(self.outdoor.info(self.uid).fan_modes) or None

    @property
    def swing_modes(self) -> list[str] | None:
        return list(self.outdoor.info(self.uid).swing_modes) or None

    @property
    def supported_features(self) -> ClimateEntityFeature:
        info = self.outdoor.info(self.uid)
        f = ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        if self._req.mode is Mode.AUTO:
            f |= ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
        elif self._req.mode in (Mode.HEAT, Mode.COOL, Mode.DRY):
            f |= ClimateEntityFeature.TARGET_TEMPERATURE
        else:
            # Off and fan: offer both, so a setpoint can be set before picking a mode.
            f |= ClimateEntityFeature.TARGET_TEMPERATURE
            if Mode.AUTO in info.hvac_modes:
                f |= ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
        if info.fan_modes:
            f |= ClimateEntityFeature.FAN_MODE
        if info.swing_modes:
            f |= ClimateEntityFeature.SWING_MODE
        return f

    @property
    def min_temp(self) -> float:
        return self.outdoor.info(self.uid).min_temp

    @property
    def max_temp(self) -> float:
        return self.outdoor.info(self.uid).max_temp

    @property
    def target_temperature_step(self) -> float:
        return self.outdoor.info(self.uid).step

    # -- state --------------------------------------------------------------------------------

    @property
    def hvac_mode(self) -> HVACMode:
        return HVACMode(self._req.mode.value)

    @property
    def hvac_action(self) -> HVACAction | None:
        st = self.outdoor.status(self.uid)
        return HVACAction(st.action.value) if st else None

    @property
    def current_temperature(self) -> float | None:
        return self.outdoor.report(self.uid).current

    @property
    def target_temperature(self) -> float | None:
        return None if self._req.mode is Mode.AUTO else self._req.target

    @property
    def target_temperature_low(self) -> float | None:
        return self._req.low

    @property
    def target_temperature_high(self) -> float | None:
        return self._req.high

    @property
    def fan_mode(self) -> str | None:
        return self._req.fan or self.outdoor.report(self.uid).fan

    @property
    def swing_mode(self) -> str | None:
        return self._req.swing or self.outdoor.report(self.uid).swing

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = self.outdoor.status(self.uid)
        return {"waiting": bool(st and st.waiting), "head_unit": self.uid}

    # -- changes ------------------------------------------------------------------------------

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        self.outdoor.apply(self.uid, mode=Mode(hvac_mode.value))
        self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        changes: dict[str, Any] = {}
        if (mode := kwargs.get(ATTR_HVAC_MODE)) is not None:
            changes["mode"] = Mode(HVACMode(mode).value)
        if (t := kwargs.get(ATTR_TEMPERATURE)) is not None:
            changes["target"] = float(t)
        if (t := kwargs.get(ATTR_TARGET_TEMP_LOW)) is not None:
            changes["low"] = float(t)
        if (t := kwargs.get(ATTR_TARGET_TEMP_HIGH)) is not None:
            changes["high"] = float(t)
        self.outdoor.apply(self.uid, **changes)
        self.async_write_ha_state()

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        self.outdoor.apply(self.uid, fan=fan_mode)
        self.async_write_ha_state()

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        self.outdoor.apply(self.uid, swing=swing_mode)
        self.async_write_ha_state()

    async def async_turn_on(self) -> None:
        mode = Mode.AUTO if Mode.AUTO in self.outdoor.info(self.uid).hvac_modes else Mode.HEAT
        await self.async_set_hvac_mode(HVACMode(mode.value))

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
