# Alerting: PagerDuty, Slack and Jira

Prometheus evaluates the metric rules (`prometheus/alerts/atalla.rules.yml`) and the Loki ruler evaluates the
log rules (`logging/loki/rules/`). Both send to one Alertmanager, which decides who hears about each alert and
where it is recorded.

```
 Prometheus rules ─┐                      ┌─ PagerDuty      critical: page on-call, auto-resolve
                   ├─> Alertmanager (HA) ─┼─ Slack          #hsm-alerts (all), #hsm-key-custodians (key alerts)
 Loki log rules ───┘                      ├─ Jira           incident per alert and fleet: open, update, resolve, reopen
                                          │                 audit task per MFK or policy event: closed by a person
                                          └─ dead man's     Watchdog every minute; silence means alerting is down
                                             switch
```

## Why these tools

| Need | Tool | Reason |
| --- | --- | --- |
| Paging | PagerDuty | On-call schedules, escalation and acknowledgement. Alertmanager sends trigger and resolve with a stable dedup key, so a page closes itself when the alert clears |
| Team channel | Slack | Where the HSM team works; one incoming webhook per channel |
| Tickets and audit trail | Jira (Software or Service Management) | Alertmanager 0.35 has a native Jira receiver that creates one issue per alert group, updates it, moves it to Resolved when the alert clears and reopens it if the alert returns within 24 hours. The ticket history is the record of when a control failed, who looked and when it recovered (PCI DSS v4.0 10.7.2 and 10.7.3 ask for exactly that). The older JIRAlert bridge is deprecated in favour of it |
| Alerting on alerting | Dead man's switch | An always-firing Watchdog alert goes to PagerDuty's heartbeat, Healthchecks.io or Dead Man's Snitch every minute. If Prometheus or Alertmanager dies, the heartbeat stops and the switch pages |

ServiceNow is the other common ticketing choice in banks. Alertmanager has no native ServiceNow receiver;
use its webhook receiver with ServiceNow's event management or a small bridge, and keep the same routing tree.

## Routing

| Alert | PagerDuty | Slack #hsm-alerts | Slack #hsm-key-custodians | Jira incident | Jira audit task |
| --- | --- | --- | --- | --- | --- |
| critical (host port down, MFK mismatch, fleet MFK diverged, self test, stored key, TLS under 7 days, probe failing) | yes | yes | key alerts | yes | |
| warning (slow host port, error replies, pending MFK lingering, TLS under 30 days, probe stale, rejected keys burst) | | yes | key alerts | yes | |
| `AtallaMasterKeyEvent`, `AtallaSecurityPolicyChanged` (from the HSM log) | | yes | MFK events | | yes |
| `Watchdog` | | | | | dead man's switch only |

`amtool config routes test` checks this table in `tests/test_alerting.py`.

Incident tickets close themselves: they track a condition, and the condition has an end. Audit tasks do not:
every master key load, promote or restore and every security policy change has to be matched to an approved
change by a person, who links the change ticket and closes the task. An event with no approved change is a
security incident.

Inhibition keeps one cause from producing a page per symptom: a dead host port silences the latency, error,
probe and status port alerts for that HSM; an MFK mismatch silences the stored key, probe, error and rejected
key alerts it explains.

Grouping differs by destination on purpose. PagerDuty and Slack group by alert, fleet and HSM, so on-call
sees each unit by name. Jira incidents group by alert and fleet only: when a network fault takes down 30
units of one fleet at once, that is one ticket listing all 30 (summary `[CRITICAL] AtallaHostPortDown on 30
units in fleet auth-prod`), not 30 tickets. A single unit still gets a ticket named after it. To go back to
one ticket per unit, remove `group_by` from the `jira-hsm` route.

## Message content

`alertmanager/templates/atalla.tmpl` holds every message. Slack gets the summary, description, severity,
fleet, HSM and start time of each alert with links to the dashboard and to the runbook. PagerDuty gets a
one-line description, the HSM as component, the fleet as group and the dashboard as a link. Jira gets a
summary like `[CRITICAL] AtallaMfkMismatch on dal-hsm-01`, priority High or Medium, labels for search
(`atalla`, the alert name, `severity-critical`, `fleet-auth-prod`), and a description with every label and
the runbook link. Set `atalla.grafana_url` in the template to your Grafana.

## Setting it up

1. Create the PagerDuty service with an Events API v2 integration, the two Slack incoming webhooks, the Jira
   service account with an API token, and the dead man's switch.
2. Put the five values in files (`alertmanager/secrets.example/README.md` lists them) and mount them at
   `/etc/alertmanager/secrets/`. No secret is written in `alertmanager.yml`.
3. In `alertmanager.yml`, set `jira_api_url`, the Jira project, issue types and transition names to match
   your workflow.
4. Run two or three Alertmanager replicas with `--cluster.peer` and list all of them in every Prometheus and
   in the Loki ruler. Notifications are deduplicated across the cluster.
5. Check with `amtool check-config alertmanager.yml` and send a test alert:
   `amtool alert add alertname=AtallaTest severity=warning hsm=test --annotation=summary=test`.

## Tested

`tests/test_alerting.py` starts the real Alertmanager 0.35.1 binary with `alertmanager.demo.yml` against
`mock-receivers/receivers.py`, which implements the Slack webhook, the PagerDuty Events API v2 and the Jira
REST calls Alertmanager makes. It checks that a critical alert pages, posts to both channels and opens a
ticket with the right summary, priority and labels; that resolving it resolves the page and the ticket; that
the same alert firing again reopens the same ticket instead of opening a second; that a warning opens a
ticket and posts without paging; that an MFK event opens an audit task that stays open after the alert
clears; and that the Watchdog reaches only the dead man's switch. `alertmanager.demo.yml` must equal
`alertmanager.yml` apart from the `global` block, or the test fails. Real Slack, PagerDuty and Jira accounts
were not used.

In the compose demo, http://localhost:9099/mock/events lists every notification and
http://localhost:9099/mock/issues every Jira issue with its history.
