# Changelog

## [Unreleased]

### Added
- A three-minute video walkthrough (`docs/video/walkthrough.mp4`, served by GitHub Pages) filmed on the
  running stack, with captions and a poster image linked from the README.
- Interactive 3D page (`docs/3d/index.html`, three.js) showing the toolkit in seven scenes, the GIF and still
  rendered from it for the README, `scripts/render_animation.py` to regenerate them, and `docs/ANIMATION.md`.

- Alerting: Alertmanager routing to PagerDuty (critical), Slack (#hsm-alerts, #hsm-key-custodians), Jira
  incidents through the native Jira receiver (open, update, resolve, reopen within 24 h) and Jira audit tasks
  for master key and policy events, a Watchdog alert to a dead man's switch, message templates, secrets as
  files. `mock-receivers/` stands in for Slack, PagerDuty and Jira; `tests/test_alerting.py` runs the real
  Alertmanager 0.35.1 against it.
- Logs: RFC 5424 syslog audit events from the mock HSM and from the probe (`--syslog`, role variable
  `atalla_probe_syslog`), Grafana Alloy collector configs (TLS for production), Loki with 13-month retention and
  four log alert rules, an audit log row on the dashboard, optional Wazuh decoders and rules.
  `tests/test_logging.py` runs the real Loki 3.7.11 and Alloy 1.22.1; `tests/test_wazuh.py` checks the patterns.
- `docs/ALERTING.md`, `docs/LOGGING.md`; Grafana screenshots in the README.
- `docs/PRODUCTION.md`: production architecture diagram, fleets for sites with many MFKs, where the probe runs
  (application servers or a canary VM in their VLAN), the files to change and the rollout order.
- Exporter `check_digits: masked`: labels carry an HMAC-SHA256 of the MFK check digits instead of the values,
  so sites that keep check digits out of monitoring keep the fleet checks. Role variables
  `atalla_exporter_check_digits` and `atalla_exporter_check_digits_key`.

### Changed
- Jira incidents are grouped by alert and fleet, not per HSM: a fault across a fleet opens one ticket that
  lists every unit. PagerDuty and Slack still notify per unit.
- Grafana dashboard rebuilt to cover every exporter metric, recording rule and probe series: firing alerts
  table, per-HSM status table, state timelines for host port, status port, MFK match, pending MFK, key check
  and self test, probe step results, exporter health, a Prometheus datasource selector, and annotations for
  alerts, MFK changes and pending MFK loads.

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
