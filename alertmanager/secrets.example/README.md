# Alertmanager secrets

Alertmanager reads these files from `/etc/alertmanager/secrets/`. Each file holds one value with no
trailing newline. Keep them out of git (the repo ignores `alertmanager/secrets/`), and deliver them with
whatever the platform uses: a Kubernetes secret, a Vault agent template, CyberArk.

| File | What it holds | Where it comes from |
| --- | --- | --- |
| `slack_hsm_alerts_url` | Slack incoming webhook URL for #hsm-alerts | Slack app "Incoming Webhooks", one URL per channel |
| `slack_key_custodians_url` | Slack incoming webhook URL for #hsm-key-custodians | same, second channel |
| `pagerduty_routing_key` | Events API v2 integration key of the HSM service | PagerDuty service, Integrations, "Events API V2" |
| `jira_api_token` | API token of the Jira service account `svc-alertmanager` | Jira Cloud: id.atlassian.com API tokens; Data Center: a personal access token |
| `deadman_url` | Heartbeat URL of a dead man's switch | PagerDuty, Healthchecks.io or Dead Man's Snitch; it pages when the Watchdog alert stops arriving |

The Jira service account needs: browse and create issues in project HSM, edit them, and the Resolve and
Reopen transitions in the workflow. Rename `resolve_transition`, `reopen_transition` and `issue_type` in
`alertmanager.yml` if your workflow uses other names.
