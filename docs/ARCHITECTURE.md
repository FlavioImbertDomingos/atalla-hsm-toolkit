# Architecture

```
          auth hosts / switches                                 monitoring network
  +---------------------------------+                 +-----------------------------+
  | application                     |                 | atalla-exporter :9742       |
  | probe_atalla.py (systemd timer) |                 |   00, 9A ID/KEY/CRYPTO,     |
  |   -> hsm_probe_*.prom           |                 |   7E on one test key        |
  | node_exporter :9100             |                 +--------------+--------------+
  +----------------+----------------+                                |
                   |            host port 7000 (TLS)                 |
       +-----------+-------------------+-----------------------------+
       |                   |                   |
 +-----+------+      +-----+------+      +-----+------+        Prometheus -> Alertmanager
 | phx-hsm-01 |      | phx-hsm-02 |      | dal-hsm-01 |             |
 | MFK 08D7B4 |      | MFK 08D7B4 |      | MFK 08D7B4 |          Grafana
 +-----+------+      +------------+      +------------+
       ^
       |  00, 9A, 7E; 9E and 9F in a change window only
 Ansible controller: atalla_* modules, fleet_compare, key_inventory_check, mfk_rotation
```

The three components share no code at runtime. The probe is one stdlib file so it can be copied to a
locked-down auth host; the exporter is a small package with three dependencies; the modules use only
`ansible.module_utils`. Each has its own copy of the framing, about 40 lines. The tests run all three
against the same mock, so a protocol change that breaks one of them breaks the tests.

The mock does real cryptography. Without it the failures that matter (a key that no longer opens after a
restore, a translated key that only opens after `9F`) could not be tested, and the MFK change playbook would
be tested against canned replies.

MFK check digits are treated as public. They are written on ceremony forms and key exchange letters so
people can compare them. Publishing them as a label turns "is the fleet consistent" into one PromQL
expression.

Ceremony values are compared on the shorter length, with at least 4 hex digits, because ceremony records
differ in how many digits they keep.

The probe runs where the application runs. An exporter on the monitoring network cannot see a firewall rule,
a client certificate or a key database problem on an auth host. The probe can.

Writes are rare and guarded. Two modules change anything: `atalla_mfk_translate` writes a file and
`atalla_mfk_promote` sends `9F`. Both check the pending MFK against the ceremony record first, and `9F` needs
`confirm: true` in the module plus `atalla_confirm_promote=YES` in the playbook. `atalla_command` refuses `9F`.

## Adding a metric

1. Send the command in `scrape_one()` (`exporter/atalla_exporter/collector.py`) through `attempt()`, so an
   error reply is counted and the rest of the scrape continues.
2. Add a `GaugeMetricFamily` in `families()`.
3. Teach the mock to answer it, add a test in `tests/test_exporter.py`, and list it in `docs/MONITORING.md`.
