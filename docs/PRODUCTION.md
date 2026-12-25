# Running it in production

This page takes the toolkit from the Docker demo to production. The example is 90 Atalla HSMs
holding 30 different MFKs, alerts going to real PagerDuty, Slack and Jira, and the dashboard in the
team's own Grafana. Read [REAL-HSM.md](REAL-HSM.md) first: it covers what to check on a real unit before
any of this.

![Production deployment](img/production-architecture.svg)

Arrows point the way requests are made. The probe and the exporter query the HSMs, Prometheus scrapes
the probe (through node_exporter) and the exporter, the HSMs push syslog to Alloy, and Alertmanager
notifies PagerDuty, Slack and Jira. Grafana reads from Prometheus and Loki. Only the two green boxes
come from this repository; everything else is the platform you already run, set up by configuration.

## 30 MFKs means 30 fleets

A fleet is a group of HSMs that must hold the same MFK. Every fleet check depends on that:
`AtallaFleetMfkDiverged`, the `fleet_compare` playbook and the probe's shared state file. With 90 units
and 30 MFKs you define 30 fleets, and each HSM carries its fleet name and that fleet's ceremony check
digits. Name fleets after what the MFK covers (`auth-prod-us`, `auth-prod-eu`, `issuing-prod`,
`auth-dr`), and never put test and production units in the same fleet.

## What runs where

| Component | Where it runs | Replaces in the demo |
| --- | --- | --- |
| atalla-exporter | One small VM or container per data center on the monitoring network, with a firewall path to the HSM host ports | `atalla-exporter` container |
| probe | On the application servers that call the HSMs, or a canary VM in their VLAN (see below), under a systemd timer | `probe` container |
| node_exporter | Usually already on those hosts; the probe writes into its textfile directory | `node-exporter` container |
| Prometheus, Alertmanager | The existing ones, or new ones | demo containers |
| Grafana | The existing Grafana: import the dashboard | demo container |
| Alloy, Loki | Optional, next to the SIEM ([LOGGING.md](LOGGING.md)) | demo containers |

Not deployed: `mock-atalla`, `mock-receivers`, the `demo` image, `docker-compose.yml`,
`alertmanager/alertmanager.demo.yml` and `alertmanager/demo-secrets/`.

Load on the HSMs is small. Each scrape sends four or five short commands per unit, eight units in
parallel, so 90 units scrape in a few seconds.

## Where the probe runs

The probe answers one question: can the application reach the HSMs and use them right now? That path
includes the application's network segment, its firewall rules, its TLS client certificate and the HSM
policy for that client, and a probe only tests the path it runs on.

| Where | What it really tests | When to use it |
| --- | --- | --- |
| On the application servers | Exactly the application's path | Best, if the application team allows a small Python script and a systemd timer |
| A canary VM in the application VLAN | The same segment and firewall path, with its own client certificate | The usual choice when application servers are locked down |
| A monitoring VM | The monitoring path, which the exporter already covers | Not useful as a probe |

A canary VM can send commands to a payment HSM, so it is in PCI scope: harden, patch and change-manage
it like the application servers, and keep it minimal (Python, the probe, node_exporter). Give it its own
TLS client certificate, never a copy of the application's, so the security administrators can allow only
`00`, `9A`, `7E`, `10` and `31` for it and see its traffic separately. Put one in each application
segment. Prometheus needs to reach node_exporter on 9100 there; if that firewall rule is a problem, run
the probe with `--syslog` only and alert on its `probe.fail` events through Loki.

## Files to change

| File | What to set |
| --- | --- |
| `inventory/` (yours) | The HSMs grouped by fleet, the exporter hosts and the probe hosts. Example below |
| `atalla_exporter_hsms` (role variable) | One entry per HSM: `name`, `host`, `fleet`, `expect_mfk_check`, `tls: true`, `ca_cert`, `client_cert` and `client_key` for mutual TLS, `labels: {site: ...}`. Same fields as [config/atalla-exporter.example.yml](../config/atalla-exporter.example.yml) |
| `atalla_exporter_check_digits` (role variable) | `full`, or `masked` with `atalla_exporter_check_digits_key` from your secret store, if check digits must stay out of monitoring ([exporter README](../exporter/README.md#masking-mfk-check-digits)) |
| `atalla_probe_targets` (per probe host) | The HSMs that host talks to, with `expect_mfk_check`, `tls`, `cafile`, and one `state_file` per fleet |
| [prometheus/prometheus.yml](../prometheus/prometheus.yml) | Merge into your Prometheus: a job for the exporters on 9742, a job for node_exporter on the probe hosts, and [prometheus/alerts/atalla.rules.yml](../prometheus/alerts/atalla.rules.yml) in `rule_files` |
| [alertmanager/alertmanager.yml](../alertmanager/alertmanager.yml) | `jira_api_url`, Jira `project`, `issue_type`, `resolve_transition`, `reopen_transition`, the service account `username`, Slack `channel` names. With an existing Alertmanager, merge this route tree into yours |
| [alertmanager/templates/atalla.tmpl](../alertmanager/templates/atalla.tmpl) | `atalla.grafana_url` and `atalla.repo_url` |
| `/etc/alertmanager/secrets/*` | Five files, never in git: two Slack webhooks, the PagerDuty routing key, the Jira API token, the dead man's switch URL ([secrets.example](../alertmanager/secrets.example/README.md)) |
| [grafana/dashboards/atalla-hsm.json](../grafana/dashboards/atalla-hsm.json) | No edits: import it and pick the Prometheus and Loki data sources |
| [logging/alloy/config.alloy](../logging/alloy/config.alloy) | TLS certificate paths and the Loki push URL |
| [logging/loki/rules/fake/atalla-logs.yml](../logging/loki/rules/fake/atalla-logs.yml) | Load into your Loki ruler, with its `alertmanager_url` pointing at your Alertmanager |

An inventory with fleets as groups:

```yaml
# inventory/hsms.yml
all:
  children:
    fleet_auth_prod_us:
      vars: {atalla_fleet_mfk: 08D7B4}        # ceremony check digits of this fleet's MFK
      hosts:
        phx-hsm-01: {atalla_host: 10.30.40.11, atalla_tls: true, atalla_ca_path: /etc/pki/hsm-ca.pem}
        phx-hsm-02: {atalla_host: 10.30.40.12, atalla_tls: true, atalla_ca_path: /etc/pki/hsm-ca.pem}
    fleet_auth_prod_eu:
      vars: {atalla_fleet_mfk: 5C19E0}        # example value
      hosts:
        ams-hsm-01: {atalla_host: 10.80.40.11, atalla_tls: true, atalla_ca_path: /etc/pki/hsm-ca.pem}
    # ... 30 fleet groups, 90 hosts
    atalla_exporter_hosts:
      hosts: {hsmmon-phx01: {}, hsmmon-dal01: {}}
    atalla_probe_hosts:
      hosts: {auth-phx-01: {}, auth-phx-02: {}}
```

Generate `atalla_exporter_hsms` from this inventory or from the HSM register rather than typing 90
entries, so each unit's fleet and ceremony value are written in one place.

## Rollout, in order

Read-only parts first and the MFK tooling last, each step on its own change ticket.

1. **Prerequisites.** A firewall path from the exporter and probe hosts to 7000 (and 7001) on the HSMs.
   The TLS CA, and a client certificate for monitoring if the HSMs require mutual TLS. The security
   administrators enable, for the monitoring client only, `00`, `9A` (`ID`, `KEY`, `CRYPTO`) and `7E`,
   plus `10` and `31` for the probe.
2. **Check the command layouts on one test unit.** They are this repository's assumptions until compared
   with the command reference for your software version:
   ```bash
   git clone https://github.com/FlavioImbertDomingos/atalla-hsm-toolkit.git && cd atalla-hsm-toolkit
   export ANSIBLE_COLLECTIONS_PATH=$PWD
   ansible localhost -m flavioimbertdomingos.atalla.atalla_command \
     -a "host=10.30.40.11 command=9A fields=KEY tls=true ca_path=/etc/pki/hsm-ca.pem"
   ```
   Fix any difference in its one place: `scrape_one()` in the exporter, `COMMANDS` in the probe,
   `module_utils/atalla.py` in the collection.
3. **Exporters.** `ansible-playbook flavioimbertdomingos.atalla.exporter -i inventory/`. Without internet
   access, set `atalla_exporter_src` to an internal checkout, or build `exporter/Dockerfile` into your
   registry.
4. **Prometheus.** Add the scrape jobs and the rules file, then
   `promtool check config prometheus.yml` and
   `promtool test rules prometheus/alerts/atalla.rules.test.yml` before reloading.
5. **Grafana.** Dashboards, New, Import: upload `atalla-hsm.json` and choose the data sources. Its URL is
   `/d/atalla-hsm/...`, which is what `atalla.grafana_url` must point to.
6. **Alertmanager.** Put the secret files in place, edit the Jira and Slack fields,
   `amtool check-config alertmanager/alertmanager.yml`, reload, then send a test alert and check it
   reaches Slack and opens a Jira issue:
   `amtool alert add alertname=AtallaTest severity=warning hsm=test fleet=test --annotation=summary=test`.
7. **Probes.** `ansible-playbook flavioimbertdomingos.atalla.probes -i inventory/`. Test keys are made
   once per fleet, on a unit whose MFK matches the ceremony record; the probe refuses otherwise.
8. **Fleet checks.** One fleet at a time:
   `ansible-playbook flavioimbertdomingos.atalla.fleet_compare -i inventory/ -e atalla_fleet=fleet_auth_prod_us -e atalla_expected_mfk_check=08D7B4`.
9. **Logs (optional).** Point the HSMs, or 360 HSM Monitoring, at Alloy on 6514 with a second
   destination to the SIEM. Capture real messages first and adapt the parsing: the current layout is the
   mock's ([LOGGING.md](LOGGING.md)).
10. **MFK changes, last.** Rehearse `mfk_rotation` in test, including an interrupted run and a re-run,
    then run it one fleet at a time with `-e atalla_fleet=<group>` ([MFK-CHANGE.md](MFK-CHANGE.md)).

## The audit log path in production

[LOGGING.md](LOGGING.md) describes the pipeline. For production, on top of it:

- Run two Alloy collectors behind a load balancer; one is a single point of failure.
- Put an rsyslog or syslog-ng pair in front. Alloy's syslog listener does not verify client
  certificates, and the relay adds mutual TLS, a disk-backed queue while Loki is down, and the second
  destination for the SIEM.
- Run Loki in scalable mode on object storage with object lock, so stored logs can't be changed before
  the 396-day retention ends (PCI DSS 10.3.2, 10.3.3, 10.5.1).
- Keep the HSMs and collectors on NTP.
- The SIEM stays the audit system of record. Loki is for the HSM engineers.

## At this size

- Jira incidents are grouped by alert and fleet, so a fault across one fleet opens one ticket listing
  every unit, while PagerDuty and Slack still name each unit ([ALERTING.md](ALERTING.md)).
- If your Prometheus already has a `Watchdog` rule, drop this one and point the dead man's switch route
  at yours.
