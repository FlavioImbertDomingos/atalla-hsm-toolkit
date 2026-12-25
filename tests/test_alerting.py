"""Alertmanager configuration: routing, and the real Alertmanager binary against mock Slack, PagerDuty and Jira.

Needs the alertmanager and amtool binaries (ALERTMANAGER_BIN / AMTOOL_BIN, or on PATH); skips without them.
CI downloads them.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from conftest import ROOT, free_port

AM_DIR = ROOT / "alertmanager"
AM = os.environ.get("ALERTMANAGER_BIN") or shutil.which("alertmanager")
AMTOOL = os.environ.get("AMTOOL_BIN") or shutil.which("amtool")
need_am = pytest.mark.skipif(not (AM and AMTOOL), reason="alertmanager/amtool not installed")


def load(name):
    return yaml.safe_load((AM_DIR / name).read_text())


def test_demo_config_is_production_config_with_another_global_block():
    prod, demo = load("alertmanager.yml"), load("alertmanager.demo.yml")
    assert set(prod["global"]) == set(demo["global"])
    prod.pop("global"), demo.pop("global")
    assert prod == demo


def test_every_receiver_reads_its_secret_from_a_file():
    text = (AM_DIR / "alertmanager.yml").read_text()
    import re

    # a secret written inline would be one of these keys; their *_file forms are what we want
    assert not re.search(r"^\s*-?\s*(routing_key|service_key|api_url|password|url):", text, re.M)
    for f in (
        "pagerduty_routing_key",
        "slack_hsm_alerts_url",
        "slack_key_custodians_url",
        "jira_api_token",
        "deadman_url",
    ):
        assert f"/etc/alertmanager/secrets/{f}" in text
        assert (AM_DIR / "demo-secrets" / f).exists()


@need_am
@pytest.mark.parametrize(
    "labels,receivers",
    [
        ("alertname=AtallaHostPortDown severity=critical hsm=a", "pagerduty-hsm,jira-hsm,slack-hsm-alerts"),
        (
            "alertname=AtallaMfkMismatch severity=critical hsm=a",
            "pagerduty-hsm,slack-key-custodians,jira-hsm,slack-hsm-alerts",
        ),
        (
            "alertname=AtallaMasterKeyEvent severity=warning hsm=a",
            "slack-key-custodians,jira-hsm-audit,slack-hsm-alerts",
        ),
        ("alertname=AtallaSecurityPolicyChanged severity=warning hsm=a", "jira-hsm-audit,slack-hsm-alerts"),
        ("alertname=AtallaCommandErrors severity=warning hsm=a", "jira-hsm,slack-hsm-alerts"),
        ("alertname=Something severity=info", "slack-hsm-alerts"),
        ("alertname=Watchdog severity=none", "deadman-switch"),
    ],
)
def test_routing(labels, receivers):
    p = subprocess.run(
        [AMTOOL, "config", "routes", "test", "--config.file", str(AM_DIR / "alertmanager.yml"), *labels.split()],
        capture_output=True,
        text=True,
    )
    assert p.stdout.strip() == receivers, p.stdout + p.stderr


# ----------------------------------------------------------------------------- end to end
@pytest.fixture
def stack(tmp_path):
    """Mock receivers + a real Alertmanager running alertmanager.demo.yml with test timings."""
    rport, aport = free_port(), free_port()
    procs = [
        subprocess.Popen(
            [sys.executable, str(ROOT / "mock-receivers" / "receivers.py")],
            env=dict(os.environ, MOCK_RECEIVERS_PORT=str(rport)),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    ]
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    for f in (AM_DIR / "demo-secrets").iterdir():
        secrets.joinpath(f.name).write_text(f.read_text().replace("mock-receivers:9099", f"127.0.0.1:{rport}"))
    text = (AM_DIR / "alertmanager.demo.yml").read_text()
    text = text.replace("mock-receivers:9099", f"127.0.0.1:{rport}")
    text = text.replace("/etc/alertmanager/secrets", str(secrets))
    text = text.replace("/etc/alertmanager/templates", str(AM_DIR / "templates"))
    cfg = yaml.safe_load(text)

    def fast(route):  # same tree, test-sized timers
        for k, v in (("group_wait", "1s"), ("group_interval", "2s")):
            if k in route:
                route[k] = v
        for r in route.get("routes", []):
            fast(r)

    cfg["route"].update(group_wait="1s", group_interval="2s")
    fast(cfg["route"])
    (tmp_path / "am.yml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    am_log = open(tmp_path / "am.log", "w")  # noqa: SIM115 - stays open while Alertmanager runs
    procs.append(
        subprocess.Popen(
            [
                AM,
                f"--config.file={tmp_path / 'am.yml'}",
                f"--storage.path={tmp_path / 'data'}",
                f"--web.listen-address=127.0.0.1:{aport}",
                "--cluster.listen-address=",
            ],
            stdout=subprocess.DEVNULL,
            stderr=am_log,
        )
    )
    am, rc = f"http://127.0.0.1:{aport}", f"http://127.0.0.1:{rport}"
    for _ in range(100):
        try:
            urllib.request.urlopen(am + "/-/ready", timeout=1)
            urllib.request.urlopen(rc + "/health", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError("alertmanager did not start: " + (tmp_path / "am.log").read_text()[-2000:])
    yield am, rc, tmp_path / "am.log"
    for p in procs:
        p.terminate()
        p.wait(timeout=10)


def post_alert(am, labels, annotations, resolved=False):
    now = datetime.now(UTC)
    alert = {"labels": labels, "annotations": annotations, "startsAt": (now - timedelta(minutes=5)).isoformat()}
    if resolved:
        alert["endsAt"] = (now - timedelta(seconds=1)).isoformat()
    req = urllib.request.Request(
        am + "/api/v2/alerts",
        data=json.dumps([alert]).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    urllib.request.urlopen(req, timeout=5)


def get(url):
    return json.loads(urllib.request.urlopen(url, timeout=5).read())


def wait_for(rc, pred, what, log, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        ev = get(rc + "/mock/events")
        if pred(ev):
            return ev
        time.sleep(0.5)
    raise AssertionError(
        f"timed out waiting for {what}; events: {json.dumps(ev, indent=1)[-3000:]}\n"
        f"alertmanager log: {log.read_text()[-2000:]}"
    )


@need_am
def test_critical_alert_pages_tickets_and_posts_then_resolves_and_reopens(stack):
    am, rc, log = stack
    labels = {
        "alertname": "AtallaMfkMismatch",
        "severity": "critical",
        "fleet": "auth-prod",
        "hsm": "dal-hsm-01",
        "expected": "08D7B4",
    }
    ann = {
        "summary": "Atalla dal-hsm-01 MFK check digits do not match the ceremony record",
        "description": "dal-hsm-01 reports MFK check digits that differ from 08D7B4.",
    }

    # 1. fires: PagerDuty trigger, Jira ticket, Slack in both channels
    post_alert(am, labels, ann)
    ev = wait_for(
        rc,
        lambda e: (
            {("pagerduty", "trigger"), ("jira", "create")} <= {(x["service"], x.get("action")) for x in e}
            and {x.get("channel") for x in e if x["service"] == "slack"} >= {"#hsm-alerts", "#hsm-key-custodians"}
        ),
        "firing notifications",
        log,
    )
    pd = next(x for x in ev if x["service"] == "pagerduty")
    assert pd["severity"] == "critical" and "AtallaMfkMismatch on dal-hsm-01" in pd["summary"]
    slack = next(x for x in ev if x["service"] == "slack")
    assert slack["title"].startswith("[FIRING:1] AtallaMfkMismatch on dal-hsm-01")
    (issue,) = get(rc + "/mock/issues")
    assert issue["summary"] == "[CRITICAL] AtallaMfkMismatch on dal-hsm-01" and issue["priority"] == "High"
    assert issue["issuetype"] == "Incident" and issue["project"] == "HSM"
    assert {"atalla", "AtallaMfkMismatch", "severity-critical", "fleet-auth-prod"} <= set(issue["labels"])
    assert any(lbl.startswith("ALERT{") for lbl in issue["labels"])
    assert "audit record" in issue["description"] and "dal-hsm-01 reports MFK" in issue["description"]

    # 2. resolves: PagerDuty resolve, the same ticket moves to Resolved
    post_alert(am, labels, ann, resolved=True)
    wait_for(
        rc,
        lambda e: (
            any(x["service"] == "pagerduty" and x["action"] == "resolve" for x in e)
            and any(x["service"] == "jira" and x["action"] == "resolve" for x in e)
        ),
        "resolution",
        log,
    )
    (issue,) = get(rc + "/mock/issues")
    assert issue["status"] == "Resolved" and issue["resolution"] == "Done"

    # 3. fires again within 24 h: the same ticket is reopened, no second ticket
    post_alert(am, labels, ann)
    wait_for(rc, lambda e: any(x["service"] == "jira" and x["action"] == "reopen" for x in e), "reopen", log)
    issues = get(rc + "/mock/issues")
    assert len(issues) == 1 and issues[0]["status"] == "Open"
    assert [h["action"] for h in issues[0]["history"]][:1] == ["created"]
    assert "Resolve" in [h["action"] for h in issues[0]["history"]]


@need_am
def test_warning_gets_ticket_and_slack_but_no_page(stack):
    am, rc, log = stack
    post_alert(
        am,
        {
            "alertname": "AtallaCommandErrors",
            "severity": "warning",
            "fleet": "auth-prod",
            "hsm": "phx-hsm-02",
            "command": "7E",
            "code": "0800",
        },
        {"summary": "Atalla phx-hsm-02 returned error 0800 to command 7E", "description": "disabled"},
    )
    ev = wait_for(
        rc,
        lambda e: any(x["service"] == "jira" for x in e) and any(x["service"] == "slack" for x in e),
        "warning notifications",
        log,
    )
    time.sleep(3)
    ev = get(rc + "/mock/events")
    assert not any(x["service"] == "pagerduty" for x in ev)
    assert {x.get("channel") for x in ev if x["service"] == "slack"} == {"#hsm-alerts"}
    (issue,) = get(rc + "/mock/issues")
    assert issue["priority"] == "Medium" and issue["summary"] == "[WARNING] AtallaCommandErrors on phx-hsm-02"


@need_am
def test_watchdog_reaches_the_dead_mans_switch_only(stack):
    am, rc, log = stack
    post_alert(am, {"alertname": "Watchdog", "severity": "none"}, {"summary": "heartbeat"})
    wait_for(rc, lambda e: any(x["service"] == "deadman" for x in e), "heartbeat", log)
    time.sleep(2)
    assert {x["service"] for x in get(rc + "/mock/events")} == {"deadman"}


@need_am
def test_master_key_event_opens_an_audit_task_that_is_not_closed_automatically(stack):
    am, rc, log = stack
    labels = {"alertname": "AtallaMasterKeyEvent", "severity": "warning", "hsm": "phx-hsm-01", "event": "mfk.promote"}
    ann = {"summary": "Master key event on phx-hsm-01: mfk.promote", "description": "phx-hsm-01 logged mfk.promote."}
    post_alert(am, labels, ann)
    wait_for(rc, lambda e: any(x["service"] == "jira" and x["action"] == "create" for x in e), "audit task", log)
    (issue,) = get(rc + "/mock/issues")
    assert issue["summary"] == "[AUDIT] AtallaMasterKeyEvent on phx-hsm-01" and issue["issuetype"] == "Task"
    assert "hsm-audit" in issue["labels"] and "Link the change ticket" in issue["description"]
    post_alert(am, labels, ann, resolved=True)
    time.sleep(5)
    (issue,) = get(rc + "/mock/issues")
    assert issue["status"] == "Open"  # a person closes it after linking the change


@need_am
def test_one_jira_incident_per_fleet_but_one_page_per_unit(stack):
    """Three units of one fleet go down together: three pages, one Jira incident that lists all three."""
    am, rc, log = stack
    now = datetime.now(UTC)
    alerts = [
        {
            "labels": {"alertname": "AtallaHostPortDown", "severity": "critical", "fleet": "auth-prod", "hsm": h},
            "annotations": {"summary": f"Atalla {h} host port is not answering", "description": f"{h} is down."},
            "startsAt": (now - timedelta(minutes=5)).isoformat(),
        }
        for h in ("phx-hsm-01", "phx-hsm-02", "dal-hsm-01")
    ]
    req = urllib.request.Request(
        am + "/api/v2/alerts",
        data=json.dumps(alerts).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    urllib.request.urlopen(req, timeout=5)
    ev = wait_for(
        rc,
        lambda e: (
            sum(1 for x in e if x["service"] == "pagerduty" and x.get("action") == "trigger") == 3
            and any(x["service"] == "jira" and x.get("action") == "create" for x in e)
        ),
        "three pages and a ticket",
        log,
    )
    pages = {x["summary"] for x in ev if x["service"] == "pagerduty"}
    assert all(any(h in p for p in pages) for h in ("phx-hsm-01", "phx-hsm-02", "dal-hsm-01"))
    time.sleep(3)  # one more group interval: still a single ticket
    (issue,) = get(rc + "/mock/issues")
    assert issue["summary"] == "[CRITICAL] AtallaHostPortDown on 3 units in fleet auth-prod"
    assert all(h in issue["description"] for h in ("phx-hsm-01", "phx-hsm-02", "dal-hsm-01"))
