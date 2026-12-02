# To do

Open work as of 2026-12-02.

## Before first use

- Try it against real esp105 boards (Wi-Fi firmware) once the 0.3.0 boards are installed:
  - Check that cn105 reports `hvac_action` (heating, cooling, idle) reliably. The arbiter's
    startup side detection and the waiting display depend on it.
  - Check how the head unit behaves when switched between HEAT, COOL and OFF often. Tune the
    shortest turn, longest turn and changeover pause to suit.
  - Check how the outdoor unit reacts to a changeover with every head unit parked off versus
    fan. Pick the default for "Waiting head units are set to" from that.
  - Check that a climate command from autobot leaves the vanes where they were.
- Once it has run on real boards, tag `v0.1.0` so CI creates a GitHub Release, which HACS offers
  as the version to install.
- Install it through HACS on the real Home Assistant and check the config flow, the entities and
  the hiding of the head units' own climate entities.

## Features

- Save the arbiter's side and turn timer across restarts.
- Pass a remote room temperature sensor through to the board (cn105 supports one), as an option
  per head unit.
- Optional per-unit priority weight (e.g. a nursery wins ties).
- Show the outdoor unit's outside temperature on its device (today it's the board's own sensor,
  disabled by default, on each head unit's device).
- Diagnostics download (`diagnostics.py`) with the requests, reports and the last step.
- Submit to the HACS default repository list.
