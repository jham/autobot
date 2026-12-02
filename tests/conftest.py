"""Fixtures: fake head units as real climate entities in a test integration, and a clock."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    MockPlatform,
    mock_config_flow,
    mock_integration,
    mock_platform,
)

from custom_components.autobot import coordinator


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


class Clock:
    """The arbiter's clock, moved by hand."""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock(monkeypatch) -> Clock:
    c = Clock()
    monkeypatch.setattr(coordinator, "monotonic", c)
    return c


class FakeHeadUnit(ClimateEntity):
    """A head unit as the ESPHome integration shows an esp105 board."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.COOL,
        HVACMode.HEAT_COOL,
        HVACMode.DRY,
        HVACMode.FAN_ONLY,
    ]
    _attr_fan_modes = ["auto", "quiet", "low", "medium", "high"]
    _attr_swing_modes = ["off", "vertical"]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.SWING_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    _attr_min_temp = 16
    _attr_max_temp = 31
    _attr_target_temperature_step = 0.5

    def __init__(self, key: str, name: str) -> None:
        self._attr_unique_id = key
        self._attr_device_info = DeviceInfo(identifiers={("fake", key)}, name=name)
        self._attr_hvac_mode = HVACMode.OFF
        self._attr_hvac_action = HVACAction.OFF
        self._attr_current_temperature = 21.0
        self._attr_target_temperature = 21.0
        self._attr_fan_mode = "auto"
        self._attr_swing_mode = "off"
        self.calls: list[tuple[str, Any]] = []

    def set(self, **kw: Any) -> None:
        """Change the head unit as if from the IR remote or the room warming up."""
        for k, v in kw.items():
            setattr(self, f"_attr_{k}", v)
        self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        self.calls.append(("mode", hvac_mode))
        self._attr_hvac_mode = hvac_mode
        self.async_write_ha_state()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        self.calls.append(("temperature", kwargs[ATTR_TEMPERATURE]))
        self._attr_target_temperature = kwargs[ATTR_TEMPERATURE]
        self.async_write_ha_state()

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        self.calls.append(("fan", fan_mode))
        self._attr_fan_mode = fan_mode
        self.async_write_ha_state()

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        self.calls.append(("swing", swing_mode))
        self._attr_swing_mode = swing_mode
        self.async_write_ha_state()


class FakeFlow(ConfigFlow):
    VERSION = 1


@pytest.fixture
async def head_units(hass: HomeAssistant) -> AsyncIterator[dict[str, FakeHeadUnit]]:
    """climate.bedroom and climate.office, from a 'fake' integration."""
    units = {
        "bedroom": FakeHeadUnit("bedroom", "Bedroom"),
        "office": FakeHeadUnit("office", "Office"),
    }

    async def setup_entry(
        hass: HomeAssistant, entry: ConfigEntry, add: AddConfigEntryEntitiesCallback
    ) -> None:
        add(units.values())

    async def forward(hass: HomeAssistant, entry: ConfigEntry) -> bool:
        await hass.config_entries.async_forward_entry_setups(entry, ["climate"])
        return True

    mock_integration(hass, MockModule("fake", async_setup_entry=forward))
    mock_platform(hass, "fake.config_flow")
    mock_platform(hass, "fake.climate", MockPlatform(async_setup_entry=setup_entry))
    entry = MockConfigEntry(domain="fake")
    entry.add_to_hass(hass)
    with mock_config_flow("fake", FakeFlow):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield units
