# Changelog

## [Unreleased]

### Added
- Interactive 3D page (`docs/3d/index.html`, three.js) showing the toolkit in seven scenes, the GIF and still
  rendered from it for the README, `scripts/render_animation.py` to regenerate them, and `docs/ANIMATION.md`.

## [0.1.0] - 2026-12-11

### Added
- `probe/probe_atalla.py`: synthetic transaction (echo, MFK check digits against the ceremony record, stored
  test key, key generation, PIN translation), JSON and Prometheus textfile output, `--provision` that refuses
  a unit with the wrong MFK.
- `exporter/`: Prometheus exporter for a fleet of Atallas (host port, identity, MFK and pending MFK, self test,
  test key, TLS certificate expiry, error replies). 20 alert and recording rules with promtool tests,
  Alertmanager routing, generated Grafana dashboard.
- Collection `flavioimbertdomingos.atalla` 0.1.0: modules `atalla_facts`, `atalla_command`, `atalla_key_check`,
  `atalla_mfk_translate`, `atalla_mfk_promote`; playbooks `facts`, `fleet_compare`, `key_inventory_check`,
  `mfk_rotation`, `probes`, `exporter`; roles `atalla_probe`, `atalla_exporter`.
- Stateful mock HSM with real 3DES, an AKB-shaped key block, MFK and pending MFK, `9E`/`9F`, PIN translation
  and seven scenarios.
- Docker compose stack (three mock HSMs, exporter, probe, node_exporter, Prometheus, Alertmanager, Grafana),
  the twelve-step demo story, CI for all of it.
