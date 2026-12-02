"""The arbiter, stepped through simulated time. No Home Assistant needed."""

from custom_components.autobot.arbiter import (
    Action,
    ArbiterConfig,
    GroupArbiter,
    IdleAction,
    Mode,
    Side,
    UnitCommand,
    UnitReport,
    UnitRequest,
    adopt_external,
)

MIN = 60.0


def auto() -> UnitRequest:
    return UnitRequest(Mode.AUTO, low=20.0, high=24.0)


def rep(t: float) -> UnitReport:
    return UnitReport(available=True, current=t)


def running(t: float, mode: Mode, action: Action) -> UnitReport:
    return UnitReport(available=True, current=t, mode=mode, action=action)


def cfg(**kw) -> ArbiterConfig:
    return ArbiterConfig(changeover_settle=0.0, **kw)


def cmd(mode: Mode, target: float) -> UnitCommand:
    return UnitCommand(mode, target)


def test_auto_unit_becomes_explicit_heat_on_heat_side():
    arb = GroupArbiter(cfg())
    r = arb.step(0, {"a": auto()}, {"a": rep(18.0)})
    assert r.side is Side.HEAT
    assert r.units["a"].command == cmd(Mode.HEAT, 20.0)
    assert not r.units["a"].waiting


def test_auto_unit_on_cool_side_uses_high_setpoint():
    arb = GroupArbiter(cfg())
    r = arb.step(0, {"a": auto()}, {"a": rep(26.0)})
    assert r.side is Side.COOL
    assert r.units["a"].command == cmd(Mode.COOL, 24.0)


def test_all_auto_units_share_one_side():
    arb = GroupArbiter(cfg())
    r = arb.step(0, {"warm": auto(), "cold": auto()}, {"warm": rep(26.0), "cold": rep(18.5)})
    # Heat demand 1.5 vs cool 2.0: cool wins the first turn; the cold room waits.
    assert r.side is Side.COOL
    assert r.units["warm"].command == cmd(Mode.COOL, 24.0)
    assert r.units["cold"].command == cmd(Mode.COOL, 24.0)
    assert r.units["cold"].waiting
    assert r.units["cold"].action is Action.IDLE


def test_starting_follows_what_the_outdoor_unit_is_already_doing():
    arb = GroupArbiter(cfg())
    r = arb.step(
        0,
        {"a": auto(), "b": auto()},
        {"a": running(22.0, Mode.HEAT, Action.HEATING), "b": rep(26.0)},
    )
    assert r.side is Side.HEAT


def test_time_share_switches_after_max_slice_and_back():
    arb = GroupArbiter(cfg())
    reqs = {"warm": auto(), "cold": auto()}
    reps = {"warm": rep(25.0), "cold": rep(18.0)}  # cool 1.0, heat 2.0
    assert arb.step(0, reqs, reps).side is Side.HEAT
    # Heat demand is larger, so cool only gets its turn at max_slice.
    assert arb.step(39 * MIN, reqs, reps).side is Side.HEAT
    assert arb.step(40 * MIN, reqs, reps).side is Side.COOL
    # The heat side calls 2x harder: back after min_run.
    assert arb.step(54 * MIN, reqs, reps).side is Side.COOL
    assert arb.step(55 * MIN, reqs, reps).side is Side.HEAT


def test_much_bigger_demand_takes_over_after_min_run():
    arb = GroupArbiter(cfg())
    reqs = {"a": auto(), "b": auto()}
    assert arb.step(0, reqs, {"a": rep(25.0), "b": rep(19.4)}).side is Side.COOL
    reps = {"a": rep(24.4), "b": rep(17.0)}  # cool 0.4 (still calling) vs heat 3.0
    assert arb.step(14 * MIN, reqs, reps).side is Side.COOL
    assert arb.step(15 * MIN, reqs, reps).side is Side.HEAT


def test_satisfied_side_hands_over_after_idle_delay():
    arb = GroupArbiter(cfg())
    reqs = {"a": auto(), "b": auto()}
    assert arb.step(0, reqs, {"a": rep(25.0), "b": rep(21.0)}).side is Side.COOL
    reps = {"a": rep(23.5), "b": rep(19.0)}  # a satisfied, b now calls for heat
    assert arb.step(1 * MIN, reqs, reps).side is Side.COOL
    assert arb.step(2.9 * MIN, reqs, reps).side is Side.COOL
    assert arb.step(3 * MIN, reqs, reps).side is Side.HEAT  # cool last called at t=0


def test_no_demand_means_no_changeover():
    arb = GroupArbiter(cfg())
    reqs = {"a": auto()}
    assert arb.step(0, reqs, {"a": rep(26.0)}).side is Side.COOL
    assert arb.step(120 * MIN, reqs, {"a": rep(21.0)}).side is Side.COOL


def test_hysteresis_keeps_calling_until_setpoint():
    arb = GroupArbiter(cfg())
    reqs = {"a": auto()}

    def side_at(t: float, temp: float) -> Side | None:
        return arb.step(t, reqs, {"a": rep(temp)}).units["a"].demand.side

    assert side_at(0, 19.7) is None  # within start_offset
    assert side_at(1, 19.5) is Side.HEAT
    assert side_at(2, 19.9) is Side.HEAT
    assert side_at(3, 20.0) is None


def test_explicit_unit_on_wrong_side_is_parked():
    arb = GroupArbiter(cfg(idle_action=IdleAction.FAN))
    cool = UnitRequest(Mode.COOL, target=23.0, fan="low")
    reqs = {"a": cool, "b": UnitRequest(Mode.HEAT, target=22.0)}
    r = arb.step(0, reqs, {"a": rep(27.0), "b": rep(21.0)})
    assert r.side is Side.COOL
    assert r.units["a"].command == UnitCommand(Mode.COOL, 23.0, fan="low")
    assert r.units["b"].command.mode is Mode.FAN_ONLY
    assert r.units["b"].waiting


def test_dry_counts_as_cooling():
    arb = GroupArbiter(cfg())
    r = arb.step(0, {"a": UnitRequest(Mode.DRY, target=24.0)}, {"a": rep(22.0)})
    assert r.side is Side.COOL
    assert r.units["a"].command == cmd(Mode.DRY, 24.0)


def test_off_and_fan_pass_through_without_a_side():
    arb = GroupArbiter(cfg())
    fan = UnitRequest(Mode.FAN_ONLY, fan="high")
    r = arb.step(0, {"a": UnitRequest(), "b": fan}, {})
    assert r.side is None
    assert r.units["a"].command == UnitCommand(Mode.OFF)
    assert r.units["b"].command == UnitCommand(Mode.FAN_ONLY, fan="high")


def test_auto_without_temperature_waits_for_data():
    arb = GroupArbiter(cfg())
    r = arb.step(0, {"a": auto()}, {"a": UnitReport()})
    assert r.side is None
    assert r.units["a"].command is None


def test_changeover_parks_everything_first():
    arb = GroupArbiter(ArbiterConfig(changeover_settle=60.0))
    reqs = {"a": auto(), "b": auto()}
    assert arb.step(0, reqs, {"a": rep(25.0), "b": rep(21.0)}).side is Side.COOL
    reps = {"a": rep(23.0), "b": rep(18.0)}
    r = arb.step(10 * MIN, reqs, reps)
    assert (r.side, r.changing_to) == (Side.COOL, Side.HEAT)
    assert all(u.command.mode is Mode.OFF for u in r.units.values())
    assert r.units["b"].waiting
    assert arb.step(10 * MIN + 30, reqs, reps).changing_to is Side.HEAT
    r = arb.step(11 * MIN, reqs, reps)
    assert (r.side, r.changing_to) == (Side.HEAT, None)
    assert r.units["b"].command == cmd(Mode.HEAT, 20.0)


def test_config_validation():
    assert ArbiterConfig().validate() is None
    assert ArbiterConfig(min_run=50 * MIN).validate() is not None
    assert ArbiterConfig(demand_ratio=0.5).validate() is not None


def reported(mode: Mode, target: float) -> UnitReport:
    return UnitReport(available=True, mode=mode, target=target)


def test_adopt_external_mode_change():
    sent = UnitCommand(Mode.HEAT, 20.0)
    assert adopt_external(auto(), sent, reported(Mode.HEAT, 20.0), 2.0) is None
    new = adopt_external(auto(), sent, reported(Mode.COOL, 25.0), 2.0)
    assert (new.mode, new.target) == (Mode.COOL, 25.0)
    new = adopt_external(auto(), sent, reported(Mode.AUTO, 22.0), 2.0)
    assert (new.mode, new.low, new.high) == (Mode.AUTO, 21.0, 23.0)


def test_adopt_external_setpoint_nudge_on_auto_unit():
    new = adopt_external(auto(), UnitCommand(Mode.HEAT, 20.0), reported(Mode.HEAT, 21.0), 2.0)
    assert (new.mode, new.low, new.high) == (Mode.AUTO, 21.0, 24.0)
    new = adopt_external(auto(), UnitCommand(Mode.COOL, 24.0), reported(Mode.COOL, 23.0), 2.0)
    assert (new.low, new.high) == (20.0, 23.0)


def test_adopt_external_leaves_parked_units_alone():
    # A HEAT unit parked OFF during a cool turn: OFF at the head unit is what autobot sent.
    req = UnitRequest(Mode.HEAT, target=22.0)
    assert adopt_external(req, UnitCommand(Mode.OFF), reported(Mode.OFF, 22.0), 2.0) is None
