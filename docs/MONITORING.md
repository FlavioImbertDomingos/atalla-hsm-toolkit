# Metrics and alerts

Two sources feed Prometheus. atalla-exporter scrapes every HSM from the monitoring network. The synthetic
probe runs on each auth host and writes `hsm_probe_*` through node_exporter's textfile collector. The
exporter tells you what the HSM reports about itself; the probe tells you whether the application's own path
(its network, its TLS identity, its keys) works.

## atalla-exporter

Every series carries `hsm`, `fleet` and any `labels` from the config.

| Metric | Type | Source | Meaning |
| --- | --- | --- | --- |
| `atalla_up` | gauge | `00` | 1 if the host port answered the echo |
| `atalla_scrape_duration_seconds` | gauge | | time to scrape this HSM |
| `atalla_connect_seconds` | gauge | | TCP plus TLS handshake |
| `atalla_status_port_up{port}` | gauge | TCP connect | status port accepts connections |
| `atalla_command_latency_seconds{command}` | gauge | each command | round trip in the last scrape (`00`, `9A ID`, `9A KEY`, ...) |
| `atalla_info{product,software,serial}` | gauge | `9A ID` | always 1 |
| `atalla_mfk_info{check_digits}` | gauge | `9A KEY` | always 1; the label is the MFK check digits |
| `atalla_mfk_check_match{expected}` | gauge | `9A KEY` | 1 if they match `expect_mfk_check` (only when configured) |
| `atalla_pmfk_loaded` | gauge | `9A KEY` | 1 while a pending MFK is loaded |
| `atalla_pmfk_info{check_digits}` | gauge | `9A KEY` | pending MFK check digits, only while loaded |
| `atalla_selftest_ok` | gauge | `9A CRYPTO` | only with `collect_selftest: true` |
| `atalla_key_check_ok` | gauge | `7E` | test AKB still gives its recorded check digits (only with `test_akb`) |
| `atalla_tls_certificate_expiry_timestamp_seconds{subject}` | gauge | TLS handshake | notAfter of the host port certificate |
| `atalla_command_errors_total{command,code}` | counter | error replies | by command and error code |
| `atalla_scrape_errors_total{step}` | counter | | transport failures by step |
| `atalla_exporter_build_info{version}` | info | | |

Recording rules: `atalla:tls_certificate_days_until_expiry`, `atalla:fleet_distinct_mfk`,
`atalla:fleet_distinct_pmfk`, `atalla:fleet_distinct_software`.

## Synthetic probe (node_exporter textfile)

Labels `probe="atalla"`, `hsm`, `host`, plus `instance` from the node_exporter scrape (the auth host).

| Metric | Meaning |
| --- | --- |
| `hsm_probe_up` | 1 if the last run passed every step |
| `hsm_probe_step_ok{step}` | per step: `connect`, `echo`, `mfk`, `selftest`, `key_check`, `generate`, `pin` |
| `hsm_probe_step_seconds{step}` | duration per step, plus `total` |
| `hsm_probe_mfk_check_match` | MFK check digits match the ceremony value given to the probe |
| `hsm_probe_pmfk_loaded` | a pending MFK is loaded |
| `hsm_probe_last_run_timestamp_seconds` | when the timer last ran |

## Alerts

| Alert | Severity | Fires when |
| --- | --- | --- |
| `AtallaExporterTargetDown` | critical | Prometheus cannot scrape the exporter for 2m |
| `AtallaHostPortDown` | critical | echo fails for 2m |
| `AtallaStatusPortDown` | warning | status port closed for 5m while the host port works |
| `AtallaHostPortSlow` | warning | echo slower than 500 ms for 5m |
| `AtallaMfkMismatch` | critical | MFK check digits differ from the ceremony record |
| `AtallaFleetMfkDiverged` | critical | units in one fleet hold more than one MFK |
| `AtallaFleetPendingMfkDiverged` | warning | units in one fleet hold different pending MFKs |
| `AtallaPendingMfkLingering` | warning | a pending MFK has been loaded for 24h |
| `AtallaStoredKeyCheckFailed` | critical | the exporter's test AKB stops opening |
| `AtallaSelfTestFailed` | critical | `9A CRYPTO` is not PASS |
| `AtallaCommandErrors` | warning | any new error reply in 10m |
| `AtallaSoftwareVersionDrift` | warning | more than one software version in a fleet for 1h |
| `AtallaTlsCertificateExpiringSoon` | warning | host port certificate expires in 7 to 30 days |
| `AtallaTlsCertificateExpiringCritical` | critical | under 7 days, or expired |
| `AtallaSyntheticTransactionFailing` | critical | the probe fails for 10m from an auth host |
| `AtallaSyntheticProbeStale` | warning | the probe has not run for 15m |

Alertmanager routes the four key alerts to a `key-custodians` receiver as well as on-call, because the
custodians hold the ceremony records needed to act on them. Inhibitions: a dead host port silences the
latency, error, probe and status port alerts for that HSM, and an MFK mismatch silences the stored key and
probe alerts it explains.

## What this cannot see

The host port does not report the security policy, the list of enabled commands, the audit log or the
Backup Operator card set. Those live on the SCA. A command the policy disables shows up only as an error
reply (`AtallaCommandErrors`), which is the reason the exporter sends the same small set of commands on every
scrape.
