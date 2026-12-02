"""Time-sharing arbiter for the head units on one outdoor unit.

A multi-split outdoor unit runs either heating or cooling, never both. Head units left in their
own AUTO mode pick heat or cool independently, so the outdoor unit ends up serving whichever head
unit asked first and parks the others in standby, or flips back and forth. The arbiter decides one
side (heat or cool) for the whole outdoor unit, turns every AUTO request into an explicit HEAT or
COOL command on that side, and time-shares the outdoor unit when rooms disagree.

This module does no I/O, reads no clock and doesn't import Home Assistant. The coordinator calls
`GroupArbiter.step` with the current time, the user requests and the head-unit reports, and sends
the returned commands. Temperatures are degrees Celsius, times are seconds.

Rules, in order:

1. Demand. A unit calls for heat or cool when its room is `start_offset` past its setpoint (the
   AUTO low setpoint for heat, high for cool), and keeps calling until the room gets back to the
   setpoint. Its demand is how far past the setpoint it is. DRY always calls for cool with weight
   `dry_weight`. OFF and FAN_ONLY never call.
2. Choosing a side. The outdoor unit stays on its current side while that side has demand. If
   only the other side has demand, it switches once the current side has been satisfied for
   `idle_switch_delay`. If both sides have demand, it switches after `min_run` if the other side's
   demand is at least `demand_ratio` times larger, and in any case after `max_slice`. That
   alternation is the time-share. With no demand anywhere it stays put.
3. Changeover. Before switching sides every heat/cool/dry unit is parked (see `idle_action`) for
   `changeover_settle`, so the outdoor unit never sees mixed requests.
4. Commands. On the chosen side, AUTO units run that side's setpoint (HEAT at `low` or COOL at
   `high`); explicit HEAT/COOL/DRY units on the matching side run as asked; explicit units on the
   wrong side are parked until their turn.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum


class Mode(StrEnum):
    """Operating mode, named as Home Assistant's climate `hvac_mode`."""

    OFF = "off"
    HEAT = "heat"
    COOL = "cool"
    AUTO = "heat_cool"  # dual setpoint; autobot picks heat or cool. Never sent to a head unit.
    DRY = "dry"
    FAN_ONLY = "fan_only"


class Side(StrEnum):
    """Which way the outdoor unit is running. A multi-split outdoor unit does one at a time."""

    HEAT = "heat"
    COOL = "cool"

    @property
    def other(self) -> Side:
        return Side.COOL if self is Side.HEAT else Side.HEAT


class Action(StrEnum):
    """What a unit is doing right now, named as Home Assistant's climate `hvac_action`."""

    OFF = "off"
    HEATING = "heating"
    COOLING = "cooling"
    DRYING = "drying"
    IDLE = "idle"
    FAN = "fan"
    DEFROSTING = "defrosting"
    PREHEATING = "preheating"


class IdleAction(StrEnum):
    """What a unit that can't run right now is set to."""

    OFF = "off"
    FAN = "fan"


@dataclass(frozen=True)
class UnitRequest:
    """What the user asked a virtual unit to do.

    `target` is used in HEAT, COOL and DRY. `low` and `high` are the heating and cooling setpoints
    used in AUTO. Fan and swing are passed through to the head unit untouched.
    """

    mode: Mode = Mode.OFF
    target: float = 21.0
    low: float = 20.0
    high: float = 24.0
    fan: str | None = None
    swing: str | None = None


@dataclass(frozen=True)
class UnitReport:
    """Latest state of a head unit."""

    available: bool = False
    mode: Mode | None = None
    action: Action | None = None
    current: float | None = None  # room temperature
    target: float | None = None
    fan: str | None = None
    swing: str | None = None


@dataclass(frozen=True)
class UnitCommand:
    """What autobot wants a head unit set to. `None` fields are left as they are."""

    mode: Mode
    target: float | None = None
    fan: str | None = None
    swing: str | None = None


@dataclass(frozen=True)
class ArbiterConfig:
    """Tuning for one outdoor unit. Times in seconds, temperatures in degrees Celsius."""

    start_offset: float = 0.5
    min_run: float = 15 * 60
    max_slice: float = 40 * 60
    idle_switch_delay: float = 3 * 60
    demand_ratio: float = 2.0
    changeover_settle: float = 60.0
    dry_weight: float = 0.5
    idle_action: IdleAction = IdleAction.OFF

    def validate(self) -> str | None:
        """Return what is wrong with the settings, or None."""
        if self.max_slice < self.min_run:
            return "max_slice must be at least min_run"
        if self.start_offset < 0 or self.demand_ratio < 1:
            return "start_offset must be >= 0 and demand_ratio >= 1"
        if self.changeover_settle < 0 or self.idle_switch_delay < 0 or self.dry_weight <= 0:
            return "changeover_settle and idle_switch_delay must be >= 0, dry_weight > 0"
        return None


@dataclass(frozen=True)
class Demand:
    side: Side | None = None
    amount: float = 0.0


NO_DEMAND = Demand()


@dataclass(frozen=True)
class UnitStatus:
    """Per-unit result of a step."""

    command: UnitCommand | None  # None: leave the head unit alone (no side decided yet)
    action: Action
    demand: Demand
    waiting: bool  # calling, but the outdoor unit is on the other side or changing over


@dataclass(frozen=True)
class StepResult:
    side: Side | None
    changing_to: Side | None  # set while every unit is parked for a changeover
    since: float | None  # when the current side (or changeover) began
    heat_demand: float
    cool_demand: float
    units: dict[str, UnitStatus]


@dataclass
class GroupArbiter:
    """Arbiter state for one outdoor unit and its head units."""

    config: ArbiterConfig = field(default_factory=ArbiterConfig)
    side: Side | None = None
    since: float | None = None
    changing_to: Side | None = None
    change_until: float | None = None
    last_demand: dict[Side, float] = field(default_factory=dict)
    calling: dict[str, Side] = field(default_factory=dict)

    # -- demand -------------------------------------------------------------------------------

    def _demand(self, uid: str, req: UnitRequest, rep: UnitReport | None) -> Demand:
        cfg = self.config
        temp = rep.current if rep is not None and rep.available else None

        if req.mode in (Mode.OFF, Mode.FAN_ONLY):
            self.calling.pop(uid, None)
            return NO_DEMAND
        if req.mode is Mode.DRY:
            self.calling[uid] = Side.COOL
            return Demand(Side.COOL, cfg.dry_weight)
        if temp is None:
            # No room temperature: explicit modes still count as a small call; AUTO can't decide.
            self.calling.pop(uid, None)
            if req.mode is Mode.HEAT:
                return Demand(Side.HEAT, cfg.dry_weight)
            if req.mode is Mode.COOL:
                return Demand(Side.COOL, cfg.dry_weight)
            return NO_DEMAND

        heat_sp = req.target if req.mode is Mode.HEAT else req.low
        cool_sp = req.target if req.mode is Mode.COOL else req.high
        wants_heat = req.mode in (Mode.HEAT, Mode.AUTO)
        wants_cool = req.mode in (Mode.COOL, Mode.AUTO)

        calling = self.calling.get(uid)
        if calling is Side.HEAT and not (wants_heat and temp < heat_sp):
            calling = None
        if calling is Side.COOL and not (wants_cool and temp > cool_sp):
            calling = None
        if calling is None:
            if wants_heat and temp <= heat_sp - cfg.start_offset:
                calling = Side.HEAT
            elif wants_cool and temp >= cool_sp + cfg.start_offset:
                calling = Side.COOL
        if calling is None:
            self.calling.pop(uid, None)
            return NO_DEMAND
        self.calling[uid] = calling
        if calling is Side.HEAT:
            return Demand(Side.HEAT, max(heat_sp - temp, 0.1))
        return Demand(Side.COOL, max(temp - cool_sp, 0.1))

    # -- side selection -----------------------------------------------------------------------

    @staticmethod
    def _initial_side(
        requests: dict[str, UnitRequest],
        reports: dict[str, UnitReport],
        total: dict[Side, float],
    ) -> Side | None:
        # Follow what the outdoor unit is already doing, so starting autobot doesn't flip it.
        heating = cooling = 0
        for rep in reports.values():
            if not rep.available:
                continue
            running = rep.action is not Action.IDLE
            if rep.action is Action.HEATING or (running and rep.mode is Mode.HEAT):
                heating += 1
            elif rep.action in (Action.COOLING, Action.DRYING) or (
                running and rep.mode in (Mode.COOL, Mode.DRY)
            ):
                cooling += 1
        if heating != cooling:
            return Side.HEAT if heating > cooling else Side.COOL
        h, c = total[Side.HEAT], total[Side.COOL]
        if h > 0 or c > 0:
            return Side.HEAT if h >= c else Side.COOL
        # Nobody calling: lean towards whichever setpoint the rooms are nearer to.
        lean, informed = 0.0, False
        for uid, req in requests.items():
            rep = reports.get(uid)
            temp = rep.current if rep is not None and rep.available else None
            if req.mode is Mode.HEAT:
                lean, informed = lean - 1, True
            elif req.mode in (Mode.COOL, Mode.DRY):
                lean, informed = lean + 1, True
            elif req.mode is Mode.AUTO and temp is not None:
                lean, informed = lean + temp - (req.low + req.high) / 2, True
        if not informed:
            return None
        return Side.COOL if lean > 0 else Side.HEAT

    def _should_switch(self, now: float, total: dict[Side, float]) -> bool:
        assert self.side is not None and self.since is not None
        cfg = self.config
        cur, oth = total[self.side], total[self.side.other]
        if oth <= 0:
            return False
        if cur <= 0:
            return now - self.last_demand.get(self.side, self.since) >= cfg.idle_switch_delay
        elapsed = now - self.since
        return elapsed >= cfg.min_run and (
            elapsed >= cfg.max_slice or oth >= cfg.demand_ratio * cur
        )

    # -- commands -----------------------------------------------------------------------------

    def _park(self, req: UnitRequest) -> UnitCommand:
        mode = Mode.FAN_ONLY if self.config.idle_action is IdleAction.FAN else Mode.OFF
        return UnitCommand(mode, None, req.fan, req.swing)

    def _command(self, req: UnitRequest) -> UnitCommand | None:
        if req.mode is Mode.OFF:
            return UnitCommand(Mode.OFF)
        if req.mode is Mode.FAN_ONLY:
            return UnitCommand(Mode.FAN_ONLY, None, req.fan, req.swing)
        if self.side is None:
            return None
        if self.changing_to is not None:
            return self._park(req)
        if req.mode is Mode.AUTO:
            if self.side is Side.HEAT:
                return UnitCommand(Mode.HEAT, req.low, req.fan, req.swing)
            return UnitCommand(Mode.COOL, req.high, req.fan, req.swing)
        if (req.mode is Mode.HEAT and self.side is Side.HEAT) or (
            req.mode in (Mode.COOL, Mode.DRY) and self.side is Side.COOL
        ):
            return UnitCommand(req.mode, req.target, req.fan, req.swing)
        return self._park(req)

    @staticmethod
    def _action(req: UnitRequest, cmd: UnitCommand | None, rep: UnitReport | None) -> Action:
        if req.mode is Mode.OFF:
            return Action.OFF
        if cmd is not None and cmd.mode in (Mode.OFF, Mode.FAN_ONLY) and cmd.mode is not req.mode:
            return Action.IDLE  # parked
        if rep is not None and rep.available and rep.action is not None:
            return rep.action
        return Action.IDLE

    # -- main entry ---------------------------------------------------------------------------

    def step(
        self,
        now: float,
        requests: dict[str, UnitRequest],
        reports: dict[str, UnitReport],
    ) -> StepResult:
        for uid in [u for u in self.calling if u not in requests]:
            del self.calling[uid]
        demands = {uid: self._demand(uid, req, reports.get(uid)) for uid, req in requests.items()}
        total = {Side.HEAT: 0.0, Side.COOL: 0.0}
        for d in demands.values():
            if d.side is not None:
                total[d.side] += d.amount
        for s in Side:
            if total[s] > 0:
                self.last_demand[s] = now

        if self.changing_to is not None:
            assert self.change_until is not None
            if now >= self.change_until:
                self.side, self.since = self.changing_to, now
                self.last_demand[self.changing_to] = now
                self.changing_to = self.change_until = None
        elif self.side is None:
            side = self._initial_side(requests, reports, total)
            if side is not None:
                self.side, self.since = side, now
                self.last_demand[side] = now
        elif self._should_switch(now, total):
            target = self.side.other
            if self.config.changeover_settle > 0:
                self.changing_to = target
                self.change_until = now + self.config.changeover_settle
            else:
                self.side = target
                self.last_demand[target] = now
            self.since = now

        units = {}
        for uid, req in requests.items():
            command = self._command(req)
            demand = demands[uid]
            # An AUTO unit calling for the other side is waiting too, though its command is valid.
            waiting = demand.side is not None and (
                self.changing_to is not None or demand.side is not self.side
            )
            action = Action.IDLE if waiting else self._action(req, command, reports.get(uid))
            units[uid] = UnitStatus(command, action, demand, waiting)

        return StepResult(
            side=self.side,
            changing_to=self.changing_to,
            since=self.since,
            heat_demand=total[Side.HEAT],
            cool_demand=total[Side.COOL],
            units=units,
        )


def adopt_external(
    req: UnitRequest,
    sent: UnitCommand | None,
    rep: UnitReport,
    deadband: float,
) -> UnitRequest | None:
    """Turn a change made at the head unit (IR remote, MELCloud, ...) into a new user request.

    Returns the new request, or None if the report is consistent with what autobot last sent. The
    caller decides when to call this: only after the head unit has had time to apply autobot's own
    command, so its echo isn't mistaken for a user change.
    """
    if sent is None or not rep.available or rep.mode is None:
        return None
    mode = rep.mode
    same_target = sent.target is None or rep.target is None or abs(rep.target - sent.target) < 0.25
    if mode is sent.mode and same_target:
        return None
    target = rep.target if rep.target is not None else req.target
    if mode is Mode.AUTO:
        return replace(req, mode=Mode.AUTO, low=target - deadband / 2, high=target + deadband / 2)
    if mode is sent.mode and req.mode is Mode.AUTO and sent.mode in (Mode.HEAT, Mode.COOL):
        # Setpoint nudged at the remote while autobot was running this AUTO unit on one side.
        if sent.mode is Mode.HEAT:
            return replace(req, low=target, high=max(req.high, target + deadband))
        return replace(req, high=target, low=min(req.low, target - deadband))
    if mode is sent.mode and req.mode is not mode:
        return None  # parked unit that is where autobot put it; only the setpoint moved
    if mode in (Mode.HEAT, Mode.COOL, Mode.DRY):
        return replace(req, mode=mode, target=target)
    return replace(req, mode=mode)
