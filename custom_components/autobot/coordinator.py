"""Runs the arbiter for one outdoor unit against its head units' climate entities.

The head units are ordinary Home Assistant climate entities (the esp105 boards, through the
ESPHome integration). autobot reads their state, and steps the arbiter whenever one changes and
every `TICK` seconds. It sends the arbiter's commands back as climate service calls. The user's
settings for each unit (the request) are saved in `.storage/autobot.<entry id>`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.components.climate import (
    ATTR_CURRENT_TEMPERATURE,
    ATTR_FAN_MODE,
    ATTR_FAN_MODES,
    ATTR_HVAC_ACTION,
    ATTR_HVAC_MODE,
    ATTR_HVAC_MODES,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_SWING_MODE,
    ATTR_SWING_MODES,
    ATTR_TARGET_TEMP_STEP,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_SWING_MODE,
    SERVICE_SET_TEMPERATURE,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.util.unit_conversion import TemperatureConverter

from .arbiter import (
    Action,
    GroupArbiter,
    Mode,
    StepResult,
    UnitCommand,
    UnitReport,
    UnitRequest,
    UnitStatus,
    adopt_external,
)
from .const import (
    CONF_ADOPT_AFTER,
    CONF_ADOPT_EXTERNAL,
    CONF_AUTO_DEADBAND,
    CONF_UNITS,
    DEBOUNCE,
    DOMAIN,
    TICK,
    arbiter_config,
    option,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1

monotonic = time.monotonic  # the arbiter's clock; tests swap in their own
C = UnitOfTemperature.CELSIUS


@dataclass(frozen=True)
class UnitInfo:
    """What a head unit's climate entity offers, in degrees Celsius."""

    hvac_modes: tuple[Mode, ...] = tuple(Mode)
    fan_modes: tuple[str, ...] = ()
    swing_modes: tuple[str, ...] = ()
    min_temp: float = 16.0
    max_temp: float = 31.0
    step: float = 0.5


@dataclass
class Sent:
    cmd: UnitCommand
    at: float


def _mode(value: Any) -> Mode | None:
    if value == "auto":
        return Mode.AUTO
    try:
        return Mode(value)
    except ValueError:
        return None


def _action(value: Any) -> Action | None:
    try:
        return Action(value)
    except ValueError:
        return None


class OutdoorUnit:
    """One outdoor unit: its arbiter, and the requests and reports of its head units."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.units: list[str] = list(entry.options[CONF_UNITS])
        self.arbiter = GroupArbiter(arbiter_config(entry.options))
        self.adopt_external: bool = option(entry.options, CONF_ADOPT_EXTERNAL)
        self.adopt_after = float(option(entry.options, CONF_ADOPT_AFTER))
        self.deadband = float(option(entry.options, CONF_AUTO_DEADBAND))
        self.requests: dict[str, UnitRequest] = {}
        self.unseeded: set[str] = set()  # no saved setting yet: seeded from the head unit
        self.hidden: list[str] = []  # head-unit entities autobot has hidden
        self.sent: dict[str, Sent] = {}
        self.result: StepResult | None = None
        self._listeners: list[CALLBACK_TYPE] = []
        self._pending: CALLBACK_TYPE | None = None
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )

    # -- reading head units -------------------------------------------------------------------

    def _to_c(self, value: Any) -> float | None:
        if value is None:
            return None
        try:
            return TemperatureConverter.convert(
                float(value), self.hass.config.units.temperature_unit, C
            )
        except (TypeError, ValueError):
            return None

    def _from_c(self, value: float) -> float:
        return round(
            TemperatureConverter.convert(value, C, self.hass.config.units.temperature_unit), 2
        )

    def report(self, uid: str) -> UnitReport:
        state = self.hass.states.get(uid)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return UnitReport()
        a = state.attributes
        return UnitReport(
            available=True,
            mode=_mode(state.state),
            action=_action(a.get(ATTR_HVAC_ACTION)),
            current=self._to_c(a.get(ATTR_CURRENT_TEMPERATURE)),
            target=self._to_c(a.get(ATTR_TEMPERATURE)),
            fan=a.get(ATTR_FAN_MODE),
            swing=a.get(ATTR_SWING_MODE),
        )

    def info(self, uid: str) -> UnitInfo:
        state = self.hass.states.get(uid)
        if state is None or ATTR_HVAC_MODES not in state.attributes:
            return UnitInfo()
        a = state.attributes
        modes = {m for m in map(_mode, a.get(ATTR_HVAC_MODES) or []) if m is not None}
        if Mode.HEAT in modes and Mode.COOL in modes:
            modes.add(Mode.AUTO)  # autobot's AUTO, whether or not the head unit has its own
        else:
            modes.discard(Mode.AUTO)  # a single-direction unit has nothing to arbitrate
        modes.add(Mode.OFF)
        step = a.get(ATTR_TARGET_TEMP_STEP)
        if step is not None and self.hass.config.units.temperature_unit != C:
            step = None  # a Fahrenheit step doesn't carry over to Celsius
        return UnitInfo(
            hvac_modes=tuple(m for m in Mode if m in modes),
            fan_modes=tuple(a.get(ATTR_FAN_MODES) or ()),
            swing_modes=tuple(a.get(ATTR_SWING_MODES) or ()),
            min_temp=self._to_c(a.get(ATTR_MIN_TEMP)) or UnitInfo.min_temp,
            max_temp=self._to_c(a.get(ATTR_MAX_TEMP)) or UnitInfo.max_temp,
            step=float(step or UnitInfo.step),
        )

    def status(self, uid: str) -> UnitStatus | None:
        return self.result.units.get(uid) if self.result else None

    # -- lifecycle ----------------------------------------------------------------------------

    async def async_start(self) -> None:
        data = await self._store.async_load() or {}
        saved = data.get("requests", {})
        for uid in self.units:
            try:
                req = saved[uid]
                self.requests[uid] = UnitRequest(**{**req, "mode": Mode(req["mode"])})
            except (KeyError, TypeError, ValueError):
                self.requests[uid] = UnitRequest()
                self.unseeded.add(uid)
        self.hidden = list(data.get("hidden", []))

        self.entry.async_on_unload(
            async_track_state_change_event(self.hass, self.units, self._on_state_change)
        )
        self.entry.async_on_unload(
            async_track_time_interval(
                self.hass, self._on_tick, timedelta(seconds=TICK), cancel_on_shutdown=True
            )
        )
        self.entry.async_on_unload(self._cancel_pending)
        self.step()

    def save(self) -> None:
        self._store.async_delay_save(self._data, 1.0)

    @staticmethod
    async def async_remove_store(hass: HomeAssistant, entry: ConfigEntry) -> None:
        await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()

    async def async_stop(self) -> None:
        """Write the settings now, before the entry unloads."""
        await self._store.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {
            "requests": {uid: asdict(r) for uid, r in self.requests.items()},
            "hidden": self.hidden,
        }

    @callback
    def add_listener(self, cb: CALLBACK_TYPE) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    @callback
    def _on_state_change(self, _event: Event) -> None:
        self.schedule()

    @callback
    def _on_tick(self, _now: Any) -> None:
        self.step()

    @callback
    def _cancel_pending(self) -> None:
        if self._pending:
            self._pending()
            self._pending = None

    @callback
    def schedule(self) -> None:
        """Step soon, gathering a burst of changes into one step."""
        if self._pending is None:

            @callback
            def run(_now: Any) -> None:
                self._pending = None
                self.step()

            self._pending = async_call_later(self.hass, DEBOUNCE, run)

    # -- user changes -------------------------------------------------------------------------

    def normalize(self, uid: str, req: UnitRequest, moved_low: bool) -> UnitRequest:
        """Keep every setpoint within the head unit's range and the AUTO setpoints at least
        `auto_deadband` apart, moving `high` if `low` was the one just set and `low` otherwise."""
        info = self.info(uid)
        lo, hi, band = info.min_temp, info.max_temp, self.deadband

        def clamp(v: float) -> float:
            return min(max(v, lo), hi)

        target, low, high = clamp(req.target), clamp(req.low), clamp(req.high)
        if high - low < band:
            if moved_low:
                high = min(low + band, hi)
                low = min(low, high - band)
            else:
                low = max(high - band, lo)
                high = max(high, low + band)
        return replace(req, target=target, low=low, high=high)

    @callback
    def apply(self, uid: str, **changes: Any) -> None:
        """Apply a user change: any of mode, target, low, high, fan, swing."""
        old = self.requests.get(uid)
        if old is None:
            return
        self.unseeded.discard(uid)
        moved_low = "low" in changes and "high" not in changes
        req = self.normalize(uid, replace(old, **changes), moved_low)
        if req != old:
            _LOGGER.info("%s: request %s", uid, req)
            self.requests[uid] = req
            self.save()
        self.schedule()

    # -- the step -----------------------------------------------------------------------------

    def _seed(self, uid: str) -> None:
        rep = self.report(uid)
        if not rep.available or rep.mode is None:
            return
        req = self.requests[uid]
        t = rep.target if rep.target is not None else req.target
        half = self.deadband / 2
        if rep.mode is Mode.AUTO:
            new = replace(req, mode=Mode.AUTO, low=t - half, high=t + half)
        else:
            new = replace(req, mode=rep.mode, target=t)
        new = self.normalize(uid, replace(new, fan=rep.fan, swing=rep.swing), False)
        _LOGGER.info("%s: no saved setting; starting from the head unit's: %s", uid, new)
        self.requests[uid] = new
        self.unseeded.discard(uid)
        self.save()

    def _adopt(self, uid: str, now: float) -> None:
        sent = self.sent.get(uid)
        if sent is None:
            return
        rep = self.report(uid)
        if not rep.available or now - sent.at < self.adopt_after:
            return
        req = self.requests[uid]
        new = adopt_external(req, sent.cmd, rep, self.deadband)
        if new is None and rep.fan and sent.cmd.fan and rep.fan != sent.cmd.fan:
            new = replace(req, fan=rep.fan)
        if new is None and rep.swing and sent.cmd.swing and rep.swing != sent.cmd.swing:
            new = replace(req, swing=rep.swing)
        if new is None:
            return
        new = self.normalize(uid, new, new.low != req.low)
        if new == req:
            return
        _LOGGER.info("%s: adopting change made at the head unit: %s", uid, new)
        # Treat the head unit's state as already sent, so it isn't immediately overwritten.
        echo = UnitCommand(rep.mode or sent.cmd.mode, rep.target, rep.fan, rep.swing)
        self.sent[uid] = Sent(echo, now)
        self.requests[uid] = new
        self.save()

    def _deliver(self, uid: str, cmd: UnitCommand, now: float) -> None:
        rep = self.report(uid)
        if not rep.available:
            return
        prev = self.sent.get(uid)
        stale = False
        if prev is not None and prev.cmd == cmd:
            stale = now - prev.at >= self.adopt_after and rep.mode is not cmd.mode
            if not stale:
                return
        _LOGGER.info("%s: %s %s", uid, "resend" if stale else "send", cmd)
        self.sent[uid] = Sent(cmd, now)
        self.entry.async_create_background_task(
            self.hass, self._send(uid, cmd, rep), f"{DOMAIN} send {uid}"
        )

    async def _send(self, uid: str, cmd: UnitCommand, rep: UnitReport) -> None:
        info = self.info(uid)
        calls: list[tuple[str, dict[str, Any]]] = []
        if cmd.mode is not rep.mode:
            calls.append((SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: cmd.mode.value}))
        if cmd.target is not None and (
            cmd.mode is not rep.mode or rep.target is None or abs(cmd.target - rep.target) > 0.05
        ):
            calls.append((SERVICE_SET_TEMPERATURE, {ATTR_TEMPERATURE: self._from_c(cmd.target)}))
        extras = []
        if cmd.fan and cmd.fan != rep.fan and cmd.fan in info.fan_modes:
            extras.append((SERVICE_SET_FAN_MODE, {ATTR_FAN_MODE: cmd.fan}))
        if cmd.swing and cmd.swing != rep.swing and cmd.swing in info.swing_modes:
            extras.append((SERVICE_SET_SWING_MODE, {ATTR_SWING_MODE: cmd.swing}))
        # Turning a unit off goes last, so a fan or swing change doesn't wake it.
        calls = extras + calls if cmd.mode is Mode.OFF else calls + extras
        try:
            for service, data in calls:
                await self.hass.services.async_call(
                    CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: uid, **data}, blocking=True
                )
        except Exception as err:
            _LOGGER.warning("%s: couldn't send %s: %s", uid, cmd, err)
            sent = self.sent.get(uid)
            if sent is not None and sent.cmd == cmd:
                del self.sent[uid]

    @callback
    def step(self) -> None:
        """One arbiter pass."""
        now = monotonic()
        for uid in self.units:
            if uid in self.unseeded:
                self._seed(uid)
        for uid in self.units:
            # A head unit that went away may come back in any state (a reboot, a power cut);
            # forget what was sent so it gets the current command instead of being adopted.
            if not self.report(uid).available:
                self.sent.pop(uid, None)
        if self.adopt_external:
            for uid in self.units:
                self._adopt(uid, now)

        live = [u for u in self.units if u not in self.unseeded]
        before = (self.arbiter.side, self.arbiter.changing_to)
        result = self.arbiter.step(
            now,
            {u: self.requests[u] for u in live},
            {u: self.report(u) for u in live},
        )
        if (result.side, result.changing_to) != before:
            if result.changing_to:
                _LOGGER.info("%s: changing over to %s", self.entry.title, result.changing_to)
            else:
                _LOGGER.info("%s: now on %s", self.entry.title, result.side)
        for uid, st in result.units.items():
            if st.command is not None:
                self._deliver(uid, st.command, now)
        self.result = result
        for cb in list(self._listeners):
            cb()
