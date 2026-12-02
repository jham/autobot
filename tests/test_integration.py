"""autobot running in Home Assistant against fake head units."""

from __future__ import annotations

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    DOMAIN as CLIMATE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.autobot.arbiter import Mode, Side
from custom_components.autobot.const import DOMAIN
from custom_components.autobot.coordinator import OutdoorUnit

UNITS = ["climate.bedroom", "climate.office"]


async def setup(hass: HomeAssistant, **options) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Upstairs",
        options={"name": "Upstairs", "units": UNITS, "changeover_settle": 0, **options},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def ours(hass: HomeAssistant, entry: MockConfigEntry, uid: str, key: str = "climate") -> str:
    eid = er.async_get(hass).async_get_entity_id(
        CLIMATE if key == "climate" else "binary_sensor", DOMAIN, f"{entry.entry_id}_{uid}_{key}"
    )
    assert eid
    return eid


async def settle(hass: HomeAssistant, outdoor: OutdoorUnit) -> None:
    """Step, and let the commands reach the head units."""
    outdoor.step()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_config_flow(hass: HomeAssistant, head_units) -> None:
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert r["type"] is FlowResultType.FORM
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"name": "Upstairs", "units": UNITS}
    )
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["title"] == "Upstairs"
    await hass.async_block_till_done()

    # The same head unit can't go on a second outdoor unit.
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    r = await hass.config_entries.flow.async_configure(
        r["flow_id"], {"name": "Downstairs", "units": ["climate.office"]}
    )
    assert r["errors"] == {"base": "unit_in_use"}


async def test_options_flow_checks_tuning(hass: HomeAssistant, head_units, clock) -> None:
    entry = await setup(hass)
    r = await hass.config_entries.options.async_init(entry.entry_id)
    r = await hass.config_entries.options.async_configure(
        r["flow_id"], {"units": UNITS, "min_run_min": 30, "max_slice_min": 20}
    )
    assert r["errors"] == {"base": "bad_tuning"}


async def test_takes_over_head_units(hass: HomeAssistant, head_units, clock) -> None:
    head_units["bedroom"].set(hvac_mode=HVACMode.HEAT, target_temperature=22.0)
    entry = await setup(hass)
    reg = er.async_get(hass)

    # The head unit's own entity is hidden; autobot's sits on the same device.
    assert reg.async_get("climate.bedroom").hidden_by is er.RegistryEntryHider.INTEGRATION
    eid = ours(hass, entry, "climate.bedroom")
    assert reg.async_get(eid).device_id == reg.async_get("climate.bedroom").device_id

    # With nothing saved, autobot starts from what the head unit is doing.
    state = hass.states.get(eid)
    assert state.state == "heat"
    assert state.attributes[ATTR_TEMPERATURE] == 22.0
    assert set(state.attributes["hvac_modes"]) == {m.value for m in Mode}
    assert hass.states.get(ours(hass, entry, "climate.office")).state == "off"

    # An outdoor unit device with its mode sensor.
    sensor = reg.async_get("sensor.upstairs_mode")
    assert dr.async_get(hass).async_get(sensor.device_id).name == "Upstairs"
    assert hass.states.get("sensor.upstairs_mode").state == "heat"

    # Removing autobot shows the head units again.
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert reg.async_get("climate.bedroom").hidden_by is None


async def test_auto_shares_one_side_and_takes_turns(hass: HomeAssistant, head_units, clock) -> None:
    bedroom, office = head_units["bedroom"], head_units["office"]
    bedroom.set(current_temperature=18.0)  # wants heat (2.0 below 20)
    office.set(current_temperature=25.0)  # wants cool (1.0 above 24)
    entry = await setup(hass)
    outdoor: OutdoorUnit = entry.runtime_data
    for uid in UNITS:
        await hass.services.async_call(
            CLIMATE,
            SERVICE_SET_TEMPERATURE,
            {
                ATTR_ENTITY_ID: ours(hass, entry, uid),
                ATTR_HVAC_MODE: HVACMode.HEAT_COOL,
                ATTR_TARGET_TEMP_LOW: 20.0,
                ATTR_TARGET_TEMP_HIGH: 24.0,
            },
            blocking=True,
        )
    await settle(hass, outdoor)

    # Heat calls harder, so heat goes first. Both head units run HEAT; the office waits.
    assert outdoor.arbiter.side is Side.HEAT
    assert (bedroom.hvac_mode, bedroom.target_temperature) == (HVACMode.HEAT, 20.0)
    assert (office.hvac_mode, office.target_temperature) == (HVACMode.HEAT, 20.0)
    office_climate = hass.states.get(ours(hass, entry, "climate.office"))
    assert office_climate.state == "heat_cool"
    assert office_climate.attributes["hvac_action"] == HVACAction.IDLE
    assert hass.states.get(ours(hass, entry, "climate.office", "waiting")).state == "on"
    assert hass.states.get(ours(hass, entry, "climate.bedroom", "waiting")).state == "off"
    mode = hass.states.get("sensor.upstairs_mode")
    assert mode.state == "heat"
    assert mode.attributes["waiting"] == ["climate.office"]

    # The cool side gets its turn after the longest turn (40 min), and both run COOL.
    clock.t += 40 * 60
    await settle(hass, outdoor)
    assert outdoor.arbiter.side is Side.COOL
    assert (bedroom.hvac_mode, bedroom.target_temperature) == (HVACMode.COOL, 24.0)
    assert (office.hvac_mode, office.target_temperature) == (HVACMode.COOL, 24.0)
    assert hass.states.get(ours(hass, entry, "climate.bedroom", "waiting")).state == "on"


async def test_explicit_mode_waits_its_turn(hass: HomeAssistant, head_units, clock) -> None:
    bedroom, office = head_units["bedroom"], head_units["office"]
    bedroom.set(hvac_mode=HVACMode.HEAT, hvac_action=HVACAction.HEATING, current_temperature=19.0)
    office.set(current_temperature=27.0)
    entry = await setup(hass, idle_action="fan")
    outdoor: OutdoorUnit = entry.runtime_data
    await hass.services.async_call(
        CLIMATE,
        SERVICE_SET_TEMPERATURE,
        {
            ATTR_ENTITY_ID: ours(hass, entry, "climate.office"),
            ATTR_HVAC_MODE: HVACMode.COOL,
            ATTR_TEMPERATURE: 23.0,
        },
        blocking=True,
    )
    await settle(hass, outdoor)
    # The outdoor unit was already heating, so the office is parked on fan.
    assert outdoor.arbiter.side is Side.HEAT
    assert office.hvac_mode == HVACMode.FAN_ONLY
    assert hass.states.get(ours(hass, entry, "climate.office")).state == "cool"


async def test_remote_changes_are_adopted(hass: HomeAssistant, head_units, clock) -> None:
    bedroom = head_units["bedroom"]
    bedroom.set(current_temperature=18.0)
    entry = await setup(hass)
    outdoor: OutdoorUnit = entry.runtime_data
    eid = ours(hass, entry, "climate.bedroom")
    await hass.services.async_call(
        CLIMATE, SERVICE_SET_HVAC_MODE, {ATTR_ENTITY_ID: eid, ATTR_HVAC_MODE: "heat"}, True
    )
    await settle(hass, outdoor)
    assert bedroom.hvac_mode == HVACMode.HEAT

    # A change right after autobot's command could be the head unit catching up: not adopted.
    clock.t += 5
    bedroom.set(hvac_mode=HVACMode.COOL, target_temperature=25.0)
    await settle(hass, outdoor)
    assert hass.states.get(eid).state == "heat"

    # Once adopt_after has passed, it's taken as the user's: someone picked COOL on the remote.
    clock.t += 60
    await settle(hass, outdoor)
    state = hass.states.get(eid)
    assert (state.state, state.attributes[ATTR_TEMPERATURE]) == ("cool", 25.0)
    # The outdoor unit is still on heat, so the bedroom is parked until cooling's turn.
    assert bedroom.hvac_mode == HVACMode.OFF


async def test_requests_survive_a_restart(hass: HomeAssistant, head_units, clock) -> None:
    entry = await setup(hass)
    eid = ours(hass, entry, "climate.office")
    await hass.services.async_call(
        CLIMATE,
        SERVICE_SET_TEMPERATURE,
        {
            ATTR_ENTITY_ID: eid,
            ATTR_HVAC_MODE: HVACMode.HEAT_COOL,
            ATTR_TARGET_TEMP_LOW: 19.0,
            ATTR_TARGET_TEMP_HIGH: 19.5,  # too close: high is pushed out to the deadband
        },
        blocking=True,
    )
    state = hass.states.get(eid)
    assert (state.attributes[ATTR_TARGET_TEMP_LOW], state.attributes[ATTR_TARGET_TEMP_HIGH]) == (
        17.5,
        19.5,
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(eid)
    assert state.state == "heat_cool"
    assert state.attributes[ATTR_TARGET_TEMP_HIGH] == 19.5


async def test_unavailable_head_unit(hass: HomeAssistant, head_units, clock) -> None:
    entry = await setup(hass)
    hass.states.async_set("climate.office", "unavailable")
    await settle(hass, entry.runtime_data)
    assert hass.states.get(ours(hass, entry, "climate.office")).state == "unavailable"
