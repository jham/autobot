# Changelog

## 0.1.0

- First version, as a Home Assistant integration (installed through HACS). One config entry per
  outdoor unit; a climate entity per head unit with a real AUTO (`heat_cool`) that shares the
  outdoor unit between heat and cool; a waiting sensor per head unit; a mode sensor per outdoor
  unit.
- Replaces the earlier Rust add-on (tag `checkpoint-rust`), which talked to the boards and to
  Home Assistant over MQTT itself.
