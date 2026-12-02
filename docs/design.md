# autobot design

## Pieces

```
 user ─► autobot climate ─► arbiter ─► ESPHome climate ─► esp105 ─► head unit ─► outdoor unit
         (per room)         (per        (hidden; driven
                            outdoor     with climate
                            unit)       services)
```

autobot is a Home Assistant integration. It never talks to the boards itself: Home Assistant's
ESPHome integration does, and autobot drives the climate entity that integration creates for each
board.

- **A config entry per outdoor unit** lists the climate entities of its head units, and holds the
  timing settings.
- **The coordinator** (`coordinator.py`, one `OutdoorUnit` per entry) keeps a `UnitRequest` per
  head unit: mode, a single `target` for HEAT, COOL and DRY, `low` and `high` for AUTO, and fan
  and swing. It reads each head unit's climate state as a `UnitReport` (mode, action, room
  temperature, setpoint, fan, swing). It steps the arbiter every 10 seconds, and shortly after
  any head unit's state changes or a request changes. It sends a command only when the command
  changes, or when the head unit still doesn't match it after `adopt_after` seconds. Commands go
  out as `climate.set_hvac_mode`, `set_temperature`, `set_fan_mode` and `set_swing_mode`, each
  only for the parts that differ. A head unit is never sent AUTO.
- **autobot's climate entities** show the requests, and turn user changes into new requests.
  They sit on the head unit's own device. autobot hides the head unit's entity the first time it
  takes it over, so dashboards and voice assistants use autobot's; deleting the entry shows it
  again.
- **The arbiter** (`arbiter.py`) holds all the policy. It does no I/O, reads no clock and doesn't
  import Home Assistant, so the tests can step it through hours of simulated time.

Temperatures inside autobot are Celsius. Head-unit states are converted from Home Assistant's
unit system, and autobot's climate entities say they are Celsius, so Home Assistant converts them
for display.

Requests are saved in `.storage/autobot.<entry id>`. The arbiter's side and turn timer are not
saved; after a restart it picks a side by following what the head units are doing.

## Arbiter rules

The names below are the settings under the entry's **Configure** button:

| Setting | Name here | Default |
|---|---|---|
| Shortest turn | `min_run` | 15 min |
| Longest turn | `max_slice` | 40 min |
| Hand over after the side is satisfied for | `idle_switch_delay` | 3 min |
| Switch early when the other side calls this many times harder | `demand_ratio` | 2 |
| Start calling this far past the setpoint | `start_offset` | 0.5 °C |
| Smallest gap between the AUTO setpoints | `auto_deadband` | 2 °C |
| Changeover pause | `changeover_settle` | 60 s |
| Waiting head units are set to | `idle_action` | off |
| Demand of a unit in dry mode | `dry_weight` | 0.5 |
| Adopt changes made with the remote | `adopt_external` | on |
| Changes count as the remote's this long after autobot's command | `adopt_after` | 30 s |

### Demand

A unit calls for heat when its room is `start_offset` (0.5 °C) below its heat setpoint. It keeps
calling until the room reaches the setpoint. Cooling works the same way above the cool setpoint.
That gap is the hysteresis.

- The heat setpoint is `target` in HEAT and `low` in AUTO.
- The cool setpoint is `target` in COOL and `high` in AUTO.
- A unit's demand is how far the room is past its setpoint.
- DRY always calls for cool, with weight `dry_weight`.
- HEAT or COOL with no room temperature calls with that same weight.
- AUTO with no temperature doesn't call.
- OFF and FAN_ONLY never call. They need no side, so they pass straight through.

### Choosing a side

Demand on each side is summed across the outdoor unit's head units.

| Situation | What happens |
|---|---|
| No side chosen yet (startup) | Follow what the head units are already doing. Otherwise take the side with more demand. Otherwise lean toward the side the rooms are nearer to. |
| Only the current side calls, or nobody calls | Stay. |
| Only the other side calls | Switch once the current side has had no demand for `idle_switch_delay`. |
| Both sides call | After `min_run`, switch if the other side's demand is at least `demand_ratio` × the current side's. Always switch after `max_slice`. |

`max_slice` is what makes this time-sharing: two rooms that both keep calling alternate, each
getting at least `min_run` and at most `max_slice` per turn.

### Changeover

Switching sides puts the arbiter in a changeover state for `changeover_settle`. During it, every
unit that needs a side is set to `idle_action` (off by default, or fan). After that the new side's
commands go out. Without this pause the outdoor unit would briefly see the old and new modes
together, which is the very conflict autobot exists to prevent. The outdoor unit's own compressor
restart protection still applies on top.

### Commands

| Request | On the heat side | On the cool side |
|---|---|---|
| AUTO | HEAT at `low` | COOL at `high` |
| HEAT | HEAT at `target` | parked |
| COOL | parked | COOL at `target` |
| DRY | parked | DRY at `target` |
| FAN_ONLY | FAN_ONLY | FAN_ONLY |
| OFF | OFF | OFF |

An AUTO unit whose room needs the other side keeps the side's setpoint. For example, a cold room
on the cool side holds COOL at its high setpoint. Since the room is far below that setpoint, the
compressor doesn't run, so the unit can't fight the side, and the frontend shows it as waiting.

### Changes made at the head unit

If someone changes a head unit with the IR remote or MELCloud, its report stops matching what
autobot sent. Once `adopt_after` has passed since autobot's last command, `adopt_external()`
turns the change into a new request:

- A new mode becomes the request's mode.
- AUTO picked on the remote becomes AUTO with setpoints `target ± auto_deadband/2`.
- A setpoint nudge on a unit autobot is running in AUTO moves that side's setpoint (`low` or
  `high`).

Turn off **Adopt changes made with the remote** (`adopt_external`) to have autobot put the head
unit back instead.

## Home Assistant entities

For each head unit, on the head unit's device:

- A climate entity: modes off, heat, cool, heat_cool, dry and fan_only (heat_cool only if the
  head unit offers both heat and cool), with the head unit's fan and swing modes and setpoint
  range. `hvac_action` is `idle` while the unit waits for the outdoor unit, and the `waiting`
  attribute says so.
- **Waiting for outdoor unit**: on while the unit is calling but the outdoor unit is on the other
  side or changing over.

The board's other entities (vanes, sensors, switches, buttons, diagnostics) are the ESPHome
integration's, untouched.

For each outdoor unit, on a device of its own:

- **Mode**: `heat`, `cool`, `changing_to_heat`, `changing_to_cool` or `undecided`. Its attributes
  are the heat and cool demand and the head units waiting.

## Matter

Home Assistant can share autobot's climate entities with Matter controllers (Apple Home, Google
Home, SmartThings) through a Matter bridge add-on, which exposes each as a bridged Thermostat:

| Matter (Thermostat cluster) | autobot |
|---|---|
| `SystemMode` Off / Heat / Cool / Auto / Dry / FanOnly | `UnitRequest.mode` |
| `OccupiedHeatingSetpoint`, `OccupiedCoolingSetpoint` | `low`/`target` and `high`/`target` |
| `MinSetpointDeadBand` | `auto_deadband` |
| `LocalTemperature` | the head unit's room temperature |
| `ThermostatRunningState` | `hvac_action` (idle while waiting) |

Matter has no standard attribute for "waiting for the outdoor unit".

Head units running the esp105 **Matter** firmware (Thread) instead of the Wi-Fi firmware show up
in Home Assistant as Matter climate entities. autobot can drive those the same way, since it only
uses climate services.
