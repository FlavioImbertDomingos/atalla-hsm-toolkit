# atalla-hsm-toolkit

Automation and monitoring for Utimaco Atalla payment HSMs (AT1000, and the Ax160 units still in service).

> **Status: learning project.** I built this to learn the Atalla platform. Everything here runs against
> a mock HSM included in the repo, not a real unit, and the command field layouts are my reading of public
> material. Read [what has and has not been verified](#honesty-section) before pointing any of it at a real HSM.

Three parts that share one mock HSM and one test suite:

![The probe, the exporter and Ansible around a fleet of three Atallas: a healthy fleet, one unit on the wrong MFK, then a full MFK change](docs/img/atalla-toolkit-3d.gif)

The loop above is rendered from an [interactive 3D page](https://flavioimbertdomingos.github.io/atalla-hsm-toolkit/3d/) (source: [docs/3d/index.html](docs/3d/index.html)).
[docs/ANIMATION.md](docs/ANIMATION.md) explains each scene and how to open the page or regenerate the GIF.

[![Video walkthrough, 3 minutes: a healthy fleet, one unit on the wrong MFK, then the MFK change with Ansible](docs/img/walkthrough-poster.png)](https://flavioimbertdomingos.github.io/atalla-hsm-toolkit/video/walkthrough.mp4)

A three-minute [video walkthrough](https://flavioimbertdomingos.github.io/atalla-hsm-toolkit/video/walkthrough.mp4)
([docs/video/walkthrough.mp4](docs/video/walkthrough.mp4)) runs the same story on the running Docker stack and mock HSMs: the Grafana
dashboard, the alerts reaching the Jira, PagerDuty and Slack stand-ins, and the Ansible output from
`docker compose run --rm demo`. Captions are burned in; the narration is an ElevenLabs synthetic voice.

| Part | What it does |
| --- | --- |
| `probe/probe_atalla.py` | Synthetic transaction from the auth host: echo, MFK check digits against the ceremony record, a stored key that must still open, key generation, a PIN translation. Stdlib Python, one file, JSON out, Prometheus textfile out. |
| `exporter/` | Prometheus exporter for a fleet of Atallas: host port health and latency, identity, MFK and pending MFK check digits, self test, TLS certificate expiry. 16 alerts and 4 recording rules with `promtool` tests, and a 42-panel Grafana dashboard that also shows the probe's results. |
| `ansible_collections/flavioimbertdomingos/atalla` | Ansible modules and playbooks: facts, fleet MFK consistency, key inventory reconciliation, and an MFK change (9E translate, 9F promote) run as code with interlocks. Roles that deploy the probe and the exporter. |
| `alertmanager/` | Alertmanager routing for every alert: PagerDuty for critical, Slack for all, a Jira ticket per alert group that opens, resolves and reopens itself, a Jira audit task for every master key or policy event, and a dead man's switch. Tested against the real Alertmanager binary. |
| `logging/` | HSM and probe syslog (RFC 5424 over TLS) through Grafana Alloy into Loki with 13-month retention and log alert rules, a copy for the SIEM, and optional Wazuh decoders and rules. |

[![CI](https://github.com/FlavioImbertDomingos/atalla-hsm-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/FlavioImbertDomingos/atalla-hsm-toolkit/actions/workflows/ci.yml)
[![License: GPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)

> Sister projects: [luna-collection](https://github.com/FlavioImbertDomingos/luna-collection),
> [luna-exporter](https://github.com/FlavioImbertDomingos/luna-exporter) and
> [synthetic-crypto](https://github.com/FlavioImbertDomingos/synthetic-crypto) (Thales Luna and payShield).
> This repo does the same jobs for Atalla, and the probe writes the same `hsm_probe_*` metrics as the
> payShield probe, so one dashboard and one set of probe alerts cover both HSM families.

## Non-technical explanation

A payment HSM is the box that checks your card PIN and the security code on your card. It holds one master
key, the MFK, that never leaves the box. Every other key the bank uses is stored outside the box, locked
under that master key. If two boxes that are supposed to be twins end up with different master keys, half
the card transactions sent to them fail, and nobody notices until customers call.

This toolkit checks the boxes from three angles. A small program on the payment servers makes a fake
transaction every two minutes, the way a real one would go. A monitor asks every box which master key it
holds and raises the alarm the moment one box disagrees with the rest or with the paper record from the
key ceremony. And Ansible turns the rare, nervous jobs (changing the master key, checking every stored key
once a quarter) into a script that stops by itself when something looks wrong.

## Try it in two minutes (no HSM needed)

```bash
git clone https://github.com/FlavioImbertDomingos/atalla-hsm-toolkit.git && cd atalla-hsm-toolkit
docker compose up -d --build       # three mock HSMs, exporter, probe, Prometheus, Alertmanager, Grafana
docker compose run --rm demo       # the Ansible story against the same three HSMs
```

Grafana is on <http://localhost:3000> (admin/admin), alerts on <http://localhost:9090/alerts>, and what Slack,
PagerDuty and Jira received on <http://localhost:9099/mock/events> and <http://localhost:9099/mock/issues>.
Without Docker, `make story` starts three local mocks and plays the same story (Python 3.11+, `ansible-core`,
`cryptography`).

The story, in order:

1. Facts from the fleet (`00` echo, `9A ID`, `9A KEY`).
2. Fleet check: all three units hold the same MFK, and it matches the check digits on the ceremony record.
3. The synthetic probe provisions its test keys once and runs against every unit with one shared state file.
4. One unit is "restored from the wrong Backup Operator cards". The fleet check fails with a report, and the
   probe fails on that unit even without the ceremony value, because the stored test key no longer opens.
5. A key inventory (two ZPKs, a CSC key, a MAC key) is reconciled on every unit with `7E`.
6. MFK change, preflight: nobody has loaded the new MFK, so the playbook refuses to start.
7. The security administrators load the new MFK as pending on every unit (here, a call to the mock).
8. Dry run with `--check`.
9. A real run without confirmation: every key is translated with `9E` and verified, then the play stops
   before `9F`.
10. With `-e atalla_confirm_promote=YES`: `9F` one unit at a time, and the new inventory is proven on each unit
    before the next one is touched. A change record is written.
11. The fleet is on the new MFK, the new inventory reconciles everywhere and the old one fails everywhere.
12. The probe's own test keys fail until they are re-provisioned under the new MFK, which is the reminder to
    put them in the change plan.

Run the story with `DEMO_RESET_AT_END=0 docker compose run --rm demo` and the mocks stay on the new MFK, so
you can watch `AtallaMfkMismatch` and `AtallaSyntheticTransactionFailing` fire in Prometheus until you update
the expected check digits.

Break a unit by hand at any time:

```bash
python3 demo/mockctl.py http://localhost:7083 scenario wrong-mfk     # or: make scenario H=3 S=wrong-mfk
python3 demo/mockctl.py http://localhost:7083 scenario healthy
```

Scenarios: `healthy`, `wrong-mfk`, `pmfk-loaded`, `cmd-disabled` (10, 7E and 31 refused by policy),
`crypto-fail`, `slow`, `down`.

## How an Atalla is talked to

No vendor library. The application opens a TCP socket to the host port (7000 by default, set in
`config.prm`; TLS 1.2 is configured from the SCA) and sends text:

```
<9A#KEY#>                          ->   <AA#KEY#08D7B4##>          MFK check digits, no pending MFK
<7E#1PUNE000,DD55...,F113...#>     ->   <8E#D3A0CB#>               check digits of a stored key
<7E#1MUNE000,DD55...,F113...#>     ->   <00#0301#>                 header changed: the AKB MAC fails
```

The response number is the command number with its first character raised by one. An error reply is
`<00#TTFF#>`: error type and field number. [docs/PROTOCOL.md](docs/PROTOCOL.md) lists every command this
toolkit sends and the layout it assumes.

If you know payShield, the mapping is: LMK is the MFK, the Thales key block is the AKB, `NC` (LMK check value)
is `9A KEY`, `BU` is `7E`, `A0` is `10`, `CA` is `31`, and `BW` plus retiring the old LMK is `9E` then `9F`.

## The probe

```bash
./probe/probe_atalla.py --host 10.30.40.11 --provision --state-file /opt/atalla-probe/auth-prod.json \
    --expect-mfk-check 08D7B4
./probe/probe_atalla.py --host 10.30.40.11 --state-file /opt/atalla-probe/auth-prod.json \
    --expect-mfk-check 08D7B4 --generate --pin --tls --cafile /etc/pki/hsm-ca.pem \
    --prom-textfile /var/lib/node_exporter/textfile/atalla.prom
```

Exit codes match the Luna and payShield probes: `0` healthy, `1` the HSM answered but a check failed, `2`
the host port could not be reached. `--provision` refuses to make test keys on a unit whose MFK does not
match the ceremony value, because keys made under the wrong MFK would make every later run fail on the
right one. The `atalla_probe` role deploys it with a systemd timer per HSM; see
[the collection README](ansible_collections/flavioimbertdomingos/atalla/README.md).

## The exporter

```bash
ATALLA_HOST=10.30.40.11 ATALLA_FLEET=auth-prod ATALLA_EXPECT_MFK_CHECK=08D7B4 atalla-exporter
ATALLA_EXPORTER_CONFIG=config/atalla-exporter.yml atalla-exporter     # a fleet
```

It sends only `00`, `9A ID`, `9A KEY`, optionally `9A CRYPTO` and one `7E`, on one short connection per
scrape. MFK check digits are published as a label (they are made to be shared; they go on ceremony forms and
key exchange letters), which is what lets `AtallaFleetMfkDiverged` find the odd unit with one PromQL
expression. [docs/MONITORING.md](docs/MONITORING.md) lists every metric and alert.

### The dashboard

![Fleet overview: health tiles, firing alerts and one row per HSM](docs/img/grafana-overview.png)

![MFK and key panels during a wrong-MFK restore and an MFK change](docs/img/grafana-keys.png)

![The HSM audit log from Loki: master key and policy events next to the probe results](docs/img/grafana-audit-log.png)

These are from a live run of the stack against the mock fleet: one unit restored onto the wrong MFK, commands
disabled by policy, a slow unit, then an MFK change across the fleet. The dashboard has 42 panels over six rows
(overview, host port, MFK and keys, synthetic transactions, HSM audit log, exporter health), a status table with
one row per unit, and annotations for MFK changes. It is generated by `grafana/build_dashboard.py`.

## Alerting

Prometheus (metric rules) and the Loki ruler (log rules) send to one Alertmanager:

| Severity or alert | Goes to |
| --- | --- |
| critical | PagerDuty, Jira incident, Slack #hsm-alerts |
| warning | Jira incident, Slack #hsm-alerts |
| key and MFK alerts | also Slack #hsm-key-custodians |
| master key or security policy event in the HSM log | Jira audit task that stays open until a person links the approved change |
| Watchdog (always firing) | a dead man's switch, which pages when the heartbeat stops |

Jira incidents use Alertmanager's native Jira receiver: one ticket per alert group, updated while it fires,
moved to Resolved when it clears and reopened if it fires again within 24 hours, so the ticket history is the
record of each control failure. Secrets are files, not config values. [docs/ALERTING.md](docs/ALERTING.md) has
the routing table, the reasons for each tool and the setup steps.

## Logs

The HSMs (or Utimaco 360 HSM Monitoring) and every probe send syslog over TLS to Grafana Alloy, which ships it
to Loki: 13 months kept (PCI DSS v4.0 10.5.1), searchable on the same dashboard, with alert rules for master key
events, policy changes, bursts of rejected keys and failed self tests. The same stream goes to the enterprise
SIEM, which stays the security system of record. Wazuh decoders and rules are in `logging/wazuh/` for sites that
use Wazuh; [docs/LOGGING.md](docs/LOGGING.md) explains why it is optional at enterprise scale.

## The Ansible collection

| Module | What it does |
| --- | --- |
| `atalla_facts` | identity, MFK and pending MFK check digits, echo latency, optional self test |
| `atalla_key_check` | reconcile a key inventory: every AKB opens and gives its recorded check digits |
| `atalla_mfk_translate` | `9E` for a whole inventory, only if the pending MFK matches the new ceremony record; verifies every key, writes the result 0600 |
| `atalla_mfk_promote` | `9F`, only with `confirm: true` and a pending MFK that matches the ceremony record; idempotent |
| `atalla_command` | any other command (escape hatch); refuses `9F` |

Playbooks: `facts`, `fleet_compare`, `key_inventory_check`, `mfk_rotation`, `probes`, `exporter`.
[docs/MFK-CHANGE.md](docs/MFK-CHANGE.md) is the MFK change runbook built on them.

## Real HSMs

Start with [docs/REAL-HSM.md](docs/REAL-HSM.md): which commands to ask the security administrators to enable
for the monitoring client, how to check the field layouts against the Atalla command reference for your
software version, and the order to roll things out in (exporter read-only first, MFK tooling last).

[docs/PRODUCTION.md](docs/PRODUCTION.md) covers production: an architecture diagram, 90 HSMs with
30 different MFKs as 30 fleets, where the probe should run, every file to change, and the rollout order.

## Honesty section

Built and tested against the bundled mock, not a real Atalla. The framing (`<`, `#`, `>`, response number
rule, `<00#TTFF#>` errors) and the command numbers come from Utimaco's material and the EFTlab command list;
the field layouts of `9A`, `10`, `7E`, `31`, `9E` and `9F` are this repo's assumptions, kept in one place in
each component so a site can adjust them. The syslog message layout is also the mock's: I have not found
Utimaco documentation of what an AT1000 sends over syslog, so capture real messages before trusting the log
rules. Slack, PagerDuty and Jira were tested against stand-ins that implement the calls Alertmanager makes,
not against real accounts. The mock's error codes are placeholders. Its AKB has the right
shape (header, key under an MFK variant, MAC over both) and the right behaviour (a changed header or a
different MFK fails the MAC), but a simplified construction. The first run against a real unit will most
likely need small fixes; please open an issue with a redacted reply.

Not affiliated with Utimaco. Atalla is a trademark of Utimaco.

## Development

```bash
pip install ansible-core pytest cryptography prometheus-client PyYAML ruff
make test       # probe, exporter, modules, playbooks, Alertmanager, Loki and Alloy, Wazuh patterns
make sanity     # ansible-test sanity
make rules      # promtool check + 7 alert rule test groups
make lint
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). To change the 3D animation,
edit `docs/3d/index.html` and run `python3 scripts/render_animation.py` ([docs/ANIMATION.md](docs/ANIMATION.md)).

## License

GPL-3.0-or-later (Ansible requires it for collection modules; the probe and exporter use the same license to
keep one).
