# autobot

autobot is a Home Assistant integration that coordinates AUTO mode across the head units sharing
one Mitsubishi multi-split outdoor unit. Each head unit has an [esp105](../esp105) board on its
CN105 port, added to Home Assistant with the ESPHome integration. Any climate entity works,
though; autobot only uses Home Assistant's climate services.

## The problem

A multi-split outdoor unit can heat or cool, but not both at once. Each head unit in AUTO picks
heat or cool by itself. When two rooms disagree, the outdoor unit runs whichever unit asked first
and puts the other in standby. It can also flip between heat and cool as rooms drift, and nothing
decides which room gets served or for how long.

## What autobot does

You add one autobot entry per outdoor unit and pick the climate entities of its head units.
For each head unit, autobot adds its own climate entity on the same device and hides the head
unit's. The new entity offers `off`, `heat`, `cool`, `heat_cool`, `dry` and `fan_only`.
`heat_cool` is autobot's AUTO mode, with a low and a high setpoint.

For each outdoor unit, autobot:

1. **Picks one side, heat or cool**, based on how far each room is past its setpoint.
2. **Never sends AUTO to a head unit.** On the heat side, an AUTO unit runs HEAT at its low
   setpoint. On the cool side, it runs COOL at its high setpoint. So every head unit on an
   outdoor unit always runs in the same direction.
3. **Takes turns when rooms disagree.** It stays on a side for at least the shortest turn
   (15 min). It switches early only if the waiting side calls at least twice as hard. Otherwise
   it switches after the longest turn (40 min), so neither side waits forever. With no demand
   anywhere, it stays on its current side.
4. **Parks every unit before a changeover.** For the changeover pause (60 s) all units are set
   to off (or fan), so the outdoor unit never sees a mix of heat and cool calls.
5. **Parks units in explicit HEAT, COOL or DRY when the outdoor unit is on the other side.**
   They wait their turn and show as `idle`, and their "Waiting for outdoor unit" sensor turns on.
6. **Picks up changes made at the head unit.** If someone uses the IR remote, autobot adopts the
   new setting instead of overriding it.

When autobot first takes over a head unit, it starts from what that head unit is doing, so adding
autobot changes nothing. Settings are kept in Home Assistant's `.storage`.

Everything else on the board (vanes, sensors, switches, firmware updates) stays as the ESPHome
integration shows it.

The rules are explained in more detail in [docs/design.md](docs/design.md). The code is in
[`arbiter.py`](custom_components/autobot/arbiter.py), which does no I/O and is covered by
[`tests/test_arbiter.py`](tests/test_arbiter.py).

## Install

With [HACS](https://hacs.xyz): **HACS → ⋮ → Custom repositories**, add this repository's URL as
an integration, then install **autobot** and restart Home Assistant.

By hand: copy `custom_components/autobot` into your Home Assistant config's
`custom_components/` and restart.

Then **Settings → Devices & services → Add integration → autobot**. Name the outdoor unit and pick
its head units. Add one entry per outdoor unit. The timing settings are under the entry's
**Configure** button.

To stop using autobot, delete its entry. The head units' own climate entities are shown again.

## Entities

For each head unit, on the head unit's own device:

- A climate entity, with autobot's AUTO. Its `waiting` attribute and `hvac_action` (`idle` while
  waiting) show when the room is waiting for the outdoor unit.
- **Waiting for outdoor unit**, a binary sensor.

For each outdoor unit, on a device of its own:

- **Mode**: `heat`, `cool`, `changing_to_heat`, `changing_to_cool` or `undecided`. Its attributes
  are the heat and cool demand and the head units waiting.

## Layout

| Path | What it is |
|---|---|
| `custom_components/autobot/arbiter.py` | The time-sharing logic. Pure functions of time, requests and reports. |
| `custom_components/autobot/coordinator.py` | Runs the arbiter for one outdoor unit: reads the head units, saves settings, adopts remote changes, sends commands. |
| `custom_components/autobot/climate.py` | autobot's climate entity for each head unit. |
| `custom_components/autobot/binary_sensor.py`, `sensor.py` | The waiting and mode sensors. |
| `custom_components/autobot/config_flow.py` | Adding an outdoor unit, and its settings. |

## Tests

```bash
uv run pytest
```

```bash
uv run ruff check .
```

## Status

- **Unit tests:** the arbiter on its own, and the integration in Home Assistant against fake
  climate entities (setup, hiding, AUTO and turn-taking, parking, adopting remote changes,
  restarts).
- **Tried end to end:** Home Assistant 2026.10 with its ESPHome integration, talking to two
  stand-in boards built with ESPHome's `host` platform. Each ran the real cn105 component
  against esp105's `cn105_sim` simulated indoor unit, over a pseudo-terminal pair.
- **Not yet tried:** real esp105 boards on a real outdoor unit.
- **Matter:** Home Assistant can share autobot's climate entities with Matter controllers through
  a Matter bridge; see [docs/design.md](docs/design.md#matter).

The Rust version (an add-on that talked to the boards and to Home Assistant over MQTT) is at the
`checkpoint-rust` tag.

## License

Copyright 2026 Jeff Hamilton. Apache License 2.0; see [LICENSE](LICENSE).
