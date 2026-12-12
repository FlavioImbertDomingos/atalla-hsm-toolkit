# HSM logs: collection, storage, search and SIEM

## The design

```
 Atalla units / 360 HSM Monitoring ──┐  syslog, RFC 5424 over TLS (RFC 5425), port 6514
 probe_atalla.py --syslog (auth hosts)┤
                                      ├─> collectors: Grafana Alloy (two, behind one name)
                                      │        └─> Loki: 13 months, searchable in Grafana, log alert rules
                                      │                  └─> Alertmanager (Slack, PagerDuty, Jira audit tasks)
                                      └─> enterprise SIEM (Splunk ES, Sentinel, QRadar...): correlation, SOC,
                                          system of record for audit
```

Every source sends the same stream to two places: the SIEM, which the security operations centre uses and
which is the system of record for audits, and Loki, where the HSM team searches logs next to the metrics on
the same Grafana dashboard. Either the source sends to both, or an rsyslog or syslog-ng relay in front of
the collectors does the fan-out (and terminates mutual TLS, which Alloy's syslog listener does not do).

## What is logged

The mock HSM sends an RFC 5424 message for each security-relevant event, with the fields in structured data
(`[atalla@32473 event="..." ...]`; 32473 is the IANA enterprise number reserved for documentation):

| Event | When |
| --- | --- |
| `mfk.pending_loaded` | a new MFK is loaded as pending from the SCA |
| `mfk.promote` | `9F`: the pending MFK becomes current (old and new check digits) |
| `mfk.restore` | configuration restored from Backup Operator cards |
| `key.translate` | `9E`: a key translated to the pending MFK |
| `command.error` | a key rejected (MAC failed, wrong MFK), a command disabled by policy, no pending MFK |
| `policy.change` | commands enabled or disabled by the security administrators |
| `selftest.fail` | the cryptographic self test failed |

`probe_atalla.py --syslog host:port` (or `ATALLA_PROBE_SYSLOG`, or `atalla_probe_syslog` in the role) sends
one message per run: `probe.ok` or `probe.fail` with the failed steps, and the full JSON result as the line.

This layout is the mock's. I have not found Utimaco documentation of what an AT1000 sends over syslog;
Utimaco's 360 HSM Monitoring provides audit and system logs for its HSMs. Before relying on the rules,
capture real messages from your units or from 360 HSM Monitoring and adjust the Alloy relabel rules, the Loki
rules and the Wazuh decoders to them.

## Why these tools

| Need | Choice | Reason |
| --- | --- | --- |
| Collector | Grafana Alloy | Receives RFC 5424 syslog over TCP and TLS, turns the structured data into labels, and ships to Loki. It is the current Grafana collector (Promtail is end of life) |
| Relay and fan-out | rsyslog or syslog-ng | Already on every RHEL host, disk-assisted queues so nothing is lost while a destination is down, mutual TLS, and a second destination for the SIEM |
| Search next to metrics | Loki | Indexes labels, not text, so 13 months of HSM logs are cheap to keep. The dashboard's audit log row and the log alert rules use it |
| Security system of record | The enterprise SIEM | At a bank this already exists, often Splunk Enterprise Security, Microsoft Sentinel or IBM QRadar. The SOC correlates HSM events with identity, network and change data there, and auditors are pointed at it |
| Retention | Loki 396 days, SIEM per its policy, object storage with object lock | PCI DSS v4.0 10.5.1: 12 months of audit log history, the last three immediately available. Object lock makes the stored copy impossible to change (10.3.2, 10.3.3) |

### Wazuh

Wazuh is an open-source SIEM and XDR platform. It can receive the HSM syslog, decode it and raise alerts, and
`logging/wazuh/` has decoders and rules for these events, mapped to PCI DSS requirements in their groups.

For an enterprise the size of a card issuer, I would not make Wazuh the core of HSM logging. The SOC already
runs a SIEM that is the audit system of record, and a second SIEM for one device class splits the evidence
and the on-call. Wazuh's agent-based features (file integrity, vulnerability detection) also do not apply to
an appliance that runs no agent. It is a good choice for a smaller company with no SIEM, for a lab, or where
Wazuh is already the SIEM. The files here are for that case.

Install: copy `atalla_decoders.xml` to `/var/ossec/etc/decoders/`, `atalla_rules.xml` to
`/var/ossec/etc/rules/`, add `ossec-remote.conf` to `ossec.conf`, restart the manager and test with
`/var/ossec/bin/wazuh-logtest`.

## Log alert rules (Loki ruler)

| Alert | Severity | Fires on |
| --- | --- | --- |
| `AtallaMasterKeyEvent` | warning | any `mfk.pending_loaded`, `mfk.promote` or `mfk.restore`; opens a Jira audit task |
| `AtallaSecurityPolicyChanged` | warning | any `policy.change`; opens a Jira audit task |
| `AtallaRejectedKeysBurst` | warning | more than 5 rejected keys on one unit in 5 minutes, for 2 minutes |
| `AtallaSelfTestFailureLogged` | critical | a failed self test in the log |

## Setting it up

1. Two collector hosts with `logging/alloy/config.alloy` and a server certificate in `/etc/alloy/tls/`; one DNS
   name for both; firewall 6514 to the HSM and auth-host networks only.
2. Loki in its scalable deployment on object storage with object lock, `retention_period: 9504h`, and the
   rules from `logging/loki/rules/` loaded in the ruler, pointing at the Alertmanager cluster.
3. On the HSMs or 360 HSM Monitoring: syslog to the collector name, TLS, and a second destination for the SIEM
   (or one destination: the relay).
4. On the auth hosts: `atalla_probe_syslog: syslog.example.com:6514` for the `atalla_probe` role.
5. In Grafana: a Loki data source; the dashboard's `Loki` selector picks it.

## Tested

`tests/test_logging.py` starts the real Loki 3.7.11 and Alloy 1.22.1 binaries with `loki.yml` and `demo.alloy`,
sends events from the mock HSM and a failing probe run, and checks that Loki stored them with the `hsm`,
`app`, `event` and `level` labels and the message text, that the ruler loaded the rules, and that each rule's
query finds the events it should and nothing else. The production `config.alloy` (TLS listener) was loaded by
Alloy with a test certificate. `tests/test_wazuh.py` checks the Wazuh XML and runs every decoder and rule
pattern against the same real lines, with and without the syslog header; it does not run a Wazuh manager.
