#!/usr/bin/env python3
"""Generates grafana/dashboards/atalla-hsm.json. Edit this file, not the JSON:

    python grafana/build_dashboard.py

Every metric from atalla-exporter, every recording rule and the synthetic probe's hsm_probe_*
series have a place on the dashboard (docs/MONITORING.md lists the rows). Status panels carry a
text value (UP, DOWN, MATCH, ...) as well as a colour, so nothing depends on colour alone.
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).parent / "dashboards" / "atalla-hsm.json"
DS = {"type": "prometheus", "uid": "${datasource}"}
LOKI = {"type": "loki", "uid": "${loki}"}
REPO = "https://github.com/FlavioImbertDomingos/atalla-hsm-toolkit/blob/main/docs/"
F = 'fleet=~"$fleet", hsm=~"$hsm"'
P = 'probe="atalla", hsm=~"$hsm"'

GREEN, RED, AMBER, BLUE, GREY = "green", "red", "orange", "blue", "text"
_ids = iter(range(1, 1000))


# ----------------------------------------------------------------- building blocks
def target(expr, legend="", instant=False, table=False, ref="A"):
    t = {"datasource": DS, "expr": expr, "legendFormat": legend or "__auto", "refId": ref}
    if instant:
        t["instant"] = True
        t["range"] = False
    if table:
        t["format"] = "table"
    return t


def thr(*steps):
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in steps]}


def vmap(*pairs):
    """vmap((1, "UP", GREEN), (0, "DOWN", RED)) -> a Grafana value mapping."""
    return [{"type": "value", "options": {str(v): {"text": t, "color": c, "index": i}
                                          for i, (v, t, c) in enumerate(pairs)}}]


UPDOWN = vmap((1, "UP", GREEN), (0, "DOWN", RED))
OKFAIL = vmap((1, "OK", GREEN), (0, "FAIL", RED))
MATCH = vmap((1, "MATCH", GREEN), (0, "MISMATCH", RED))
PASSFAIL = vmap((1, "PASS", GREEN), (0, "FAIL", RED))
PENDING = vmap((0, "none", GREEN), (1, "LOADED", AMBER))
# A tile with nothing to report returns a sentinel through "or vector(...)", so it can show a neutral word
# instead of the colour of its lowest threshold (red), which would look like a failure.
NOT_SET = -99999
NOTLS = vmap((NOT_SET, "no TLS", "transparent"))
NOTLS_CELL = [{"type": "special", "options": {"match": "null+nan", "result": {"text": "no TLS", "color": "transparent", "index": 0}}}]


def panel(kind, title, x, y, w, h, targets, desc, defaults=None, options=None, **extra):
    p = {"id": next(_ids), "type": kind, "title": title, "description": desc,
         "gridPos": {"x": x, "y": y, "w": w, "h": h}, "datasource": DS, "targets": targets,
         "fieldConfig": {"defaults": defaults or {}, "overrides": extra.pop("overrides", [])},
         "options": options or {}}
    p.update(extra)
    return p


def stat(title, expr, x, y, desc, w=3, h=4, unit=None, steps=None, mappings=None, decimals=None, nodata="n/a"):
    d = {"thresholds": thr(*(steps or [(GREEN, None)])), "noValue": nodata, "color": {"mode": "thresholds"}}
    if unit:
        d["unit"] = unit
    if mappings:
        d["mappings"] = mappings
    if decimals is not None:
        d["decimals"] = decimals
    return panel("stat", title, x, y, w, h, [target(expr, instant=True)], desc, d,
                 {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                  "colorMode": "background", "graphMode": "none", "textMode": "value", "justifyMode": "center",
                  "wideLayout": True})


def timeseries(title, targets, x, y, desc, w=12, h=8, unit=None, steps=None, min_=None, max_=None, bars=False):
    d = {"custom": {"drawStyle": "bars" if bars else "line", "lineWidth": 2, "fillOpacity": 60 if bars else 0,
                    "showPoints": "never", "spanNulls": False},
         "color": {"mode": "palette-classic"}}
    if unit:
        d["unit"] = unit
    if min_ is not None:
        d["min"] = min_
    if max_ is not None:
        d["max"] = max_
    if steps:
        d["thresholds"] = thr(*steps)
        d["custom"]["thresholdsStyle"] = {"mode": "line+area" if len(steps) > 2 else "line"}
    for i, t in enumerate(targets):
        t["refId"] = chr(65 + i)
    return panel("timeseries", title, x, y, w, h, targets, desc, d,
                 {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                  "tooltip": {"mode": "multi", "sort": "desc"}})


def timeline(title, expr, legend, x, y, desc, mappings, w=12, h=6):
    # colour mode "fixed": with "thresholds" Grafana 12 draws threshold buckets (-inf..+inf) and ignores the mappings
    d = {"mappings": mappings, "color": {"mode": "fixed", "fixedColor": GREY},
         "custom": {"fillOpacity": 85, "lineWidth": 0}}
    return panel("state-timeline", title, x, y, w, h, [target(expr, legend)], desc, d,
                 {"showValue": "auto", "mergeValues": True, "rowHeight": 0.8, "alignValue": "center",
                  "legend": {"showLegend": False}, "tooltip": {"mode": "single"}})


def bargauge(title, expr, legend, x, y, desc, unit, steps, w=8, h=6, min_=0, max_=None, names="left"):
    d = {"unit": unit, "min": min_, "thresholds": thr(*steps), "color": {"mode": "thresholds"}}
    if max_ is not None:
        d["max"] = max_
    return panel("bargauge", title, x, y, w, h, [target(expr, legend, instant=True)], desc, d,
                 {"orientation": "horizontal", "displayMode": "basic", "showUnfilled": True, "valueMode": "color",
                  "namePlacement": names, "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}})


def table(title, targets, x, y, desc, transformations, overrides, w=24, h=7, defaults=None):
    for i, t in enumerate(targets):
        t["refId"] = chr(65 + i)
    d = {"custom": {"align": "center", "cellOptions": {"type": "auto"}, "minWidth": 64}, "noValue": "-"}
    d.update(defaults or {})
    return panel("table", title, x, y, w, h, targets, desc, d,
                 {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
                 transformations=transformations, overrides=overrides)


def colored(name, mappings=None, unit=None, steps=None, decimals=None):
    props = [{"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}}]
    if mappings:
        props.append({"id": "mappings", "value": mappings})
    if unit:
        props.append({"id": "unit", "value": unit})
    if steps:
        props.append({"id": "thresholds", "value": thr(*steps)})
        props.append({"id": "color", "value": {"mode": "thresholds"}})
    if decimals is not None:
        props.append({"id": "decimals", "value": decimals})
    return {"matcher": {"id": "byName", "options": name}, "properties": props}


def row(title, y):
    return {"id": next(_ids), "type": "row", "title": title, "collapsed": False, "panels": [],
            "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}}


# ----------------------------------------------------------------- the dashboard
panels = []
y = 0

# --- overview: one tile per question an on-call engineer asks first
panels.append(row("Fleet overview", y))
y += 1
panels += [
    stat("HSMs answering", f"sum(atalla_up{{{F}}})", 0, y,
         "Units that answered the 00 echo on the host port in the last scrape.", steps=[(RED, None), (GREEN, 1)]),
    stat("HSMs down", f"count(atalla_up{{{F}}} == 0) or vector(0)", 3, y,
         "Units whose host port did not answer. AtallaHostPortDown fires after 2 minutes.",
         steps=[(GREEN, None), (RED, 1)]),
    stat("MFKs per fleet", 'max(atalla:fleet_distinct_mfk{fleet=~"$fleet"})', 6, y,
         "Distinct MFK check digits in a fleet. Must be 1; 2 or more fires AtallaFleetMfkDiverged.",
         steps=[(GREEN, None), (RED, 2)]),
    stat("MFK vs ceremony", f"min(atalla_mfk_check_match{{{F}}})", 9, y,
         "Every unit's MFK check digits against expect_mfk_check (the ceremony record).",
         mappings=MATCH, steps=[(RED, None), (GREEN, 1)]),
    stat("Pending MFK", f"sum(atalla_pmfk_loaded{{{F}}})", 12, y,
         "Units with a pending MFK loaded. Expected only during an MFK change window.",
         mappings=vmap((0, "none", GREEN)), steps=[(GREEN, None), (AMBER, 1)]),
    stat("Self test", f"min(atalla_selftest_ok{{{F}}})", 15, y,
         "9A CRYPTO on every unit that has collect_selftest enabled.", mappings=PASSFAIL,
         steps=[(RED, None), (GREEN, 1)]),
    stat("Stored key check", f"min(atalla_key_check_ok{{{F}}}) or vector({NOT_SET})", 18, y,
         "The exporter's test AKB still gives its recorded check digits (7E) on every unit that has one. "
         "\"not set\" means no unit has a test_akb configured.",
         mappings=vmap((1, "OK", GREEN), (0, "FAIL", RED), (NOT_SET, "not set", "transparent")),
         steps=[(RED, None), (GREEN, 1)]),
    stat("Alerts firing", 'count(ALERTS{alertname=~"Atalla.*", alertstate="firing"}) or vector(0)', 21, y,
         "Atalla alerts firing now. The table below lists them.", steps=[(GREEN, None), (AMBER, 1), (RED, 3)]),
]
y += 4
panels += [
    stat("Synthetic transactions", f"min(hsm_probe_up{{{P}}})", 0, y,
         "Worst result of probe_atalla.py across every auth host and HSM.", w=4, mappings=OKFAIL,
         steps=[(RED, None), (GREEN, 1)]),
    stat("Oldest probe run", f"max(time() - hsm_probe_last_run_timestamp_seconds{{{P}}})", 4, y,
         "Seconds since the stalest probe timer ran. Over 900 s fires AtallaSyntheticProbeStale.", w=4,
         unit="s", steps=[(GREEN, None), (AMBER, 300), (RED, 900)]),
    stat("Echo round trip (worst)", f'max(atalla_command_latency_seconds{{{F}, command="00"}})', 8, y,
         "Slowest 00 echo in the last scrape. Over 500 ms for 5 minutes fires AtallaHostPortSlow.", w=4,
         unit="s", steps=[(GREEN, None), (AMBER, 0.2), (RED, 0.5)]),
    stat("Host port availability", f"avg(avg_over_time(atalla_up{{{F}}}[$__range]))", 12, y,
         "Share of scrapes in the selected time range where the echo answered, all units together.", w=4,
         unit="percentunit", decimals=2, steps=[(RED, None), (AMBER, 0.99), (GREEN, 0.999)]),
    stat("Error replies", f"sum(increase(atalla_command_errors_total{{{F}}}[$__range])) or vector(0)", 16, y,
         "Error replies (<00#TTFF#>) to the exporter in the selected range: disabled commands or rejected keys.",
         w=4, decimals=0, steps=[(GREEN, None), (AMBER, 1)]),
    stat("TLS days left (soonest)", f"min(atalla:tls_certificate_days_until_expiry{{{F}}}) or vector({NOT_SET})", 20, y,
         "Days until the first host port certificate expires. Warning under 30, critical under 7.", w=4,
         unit="suffix: days", decimals=0, steps=[(RED, None), (AMBER, 7), (GREEN, 30)], mappings=NOTLS),
]
y += 4

panels.append(table(
    "Firing alerts",
    [target('ALERTS{alertname=~"Atalla.*", alertstate="firing"}', instant=True, table=True)],
    0, y, "Atalla alerts firing now, from Prometheus. Each one's description says what to do (docs/MONITORING.md).",
    [{"id": "organize", "options": {
        "excludeByName": {"Time": True, "Value": True, "__name__": True, "alertstate": True, "job": True,
                          "instance": True},
        "indexByName": {"severity": 0, "alertname": 1, "fleet": 2, "hsm": 3}}}],
    [colored("severity", mappings=vmap(("critical", "critical", RED), ("warning", "warning", AMBER)))],
    h=6, defaults={"noValue": ""}))
y += 6

# --- one row per HSM with everything known about it
status_targets = [
    target(f"max by (hsm, fleet) (atalla_up{{{F}}})", instant=True, table=True),
    target(f'max by (hsm, mfk) (label_replace(atalla_mfk_info{{{F}}}, "mfk", "$1", "check_digits", "(.*)"))',
           instant=True, table=True),
    target(f"max by (hsm) (atalla_mfk_check_match{{{F}}})", instant=True, table=True),
    target(f'max by (hsm, pending) (label_replace(atalla_pmfk_info{{{F}}}, "pending", "$1", "check_digits", "(.*)"))'
           f' or max by (hsm, pending) (label_replace(atalla_pmfk_loaded{{{F}}} == 0, "pending", "none", "", ""))',
           instant=True, table=True),
    target(f"max by (hsm) (atalla_selftest_ok{{{F}}})", instant=True, table=True),
    target(f"max by (hsm) (atalla_key_check_ok{{{F}}})", instant=True, table=True),
    target(f"max by (hsm) (atalla_status_port_up{{{F}}})", instant=True, table=True),
    target(f'max by (hsm) (atalla_command_latency_seconds{{{F}, command="00"}})', instant=True, table=True),
    target(f"min by (hsm) (atalla:tls_certificate_days_until_expiry{{{F}}})", instant=True, table=True),
    target(f"avg by (hsm) (avg_over_time(atalla_up{{{F}}}[$__range]))", instant=True, table=True),
    target(f"max by (hsm, product, software, serial) (atalla_info{{{F}}})", instant=True, table=True),
]
names = {"Value #A": "Host port", "Value #C": "vs ceremony", "Value #E": "Self test", "Value #F": "Key check",
         "Value #G": "Status port", "Value #H": "Echo", "Value #I": "TLS days", "Value #J": "Availability",
         "mfk": "MFK", "pending": "Pending MFK", "hsm": "HSM", "fleet": "Fleet", "software": "Software",
         "serial": "Serial", "product": "Model"}
order = ["HSM", "Fleet", "Host port", "MFK", "vs ceremony", "Pending MFK", "Self test", "Key check", "Status port",
         "Echo", "Availability", "TLS days", "Model", "Software", "Serial"]
panels.append(table(
    "HSM status", status_targets, 0, y,
    "One row per unit: host port, MFK and pending MFK check digits (9A KEY), ceremony match, self test, "
    "stored key check, status port, echo time, availability over the selected range, TLS days, identity (9A ID). "
    "Every unit in a fleet should show the same MFK.",
    [{"id": "joinByField", "options": {"byField": "hsm", "mode": "outer"}},
     {"id": "organize", "options": {"renameByName": names}},
     {"id": "filterFieldsByName", "options": {"include": {"names": order}}},
     {"id": "organize", "options": {"indexByName": {n: i for i, n in enumerate(order)}}}],
    [colored("Host port", UPDOWN), colored("vs ceremony", MATCH), colored("Self test", PASSFAIL),
     colored("Key check", OKFAIL), colored("Status port", UPDOWN),
     colored("Echo", unit="s", steps=[(GREEN, None), (AMBER, 0.2), (RED, 0.5)]),
     colored("Availability", unit="percentunit", decimals=2, steps=[(RED, None), (AMBER, 0.99), (GREEN, 0.999)]),
     colored("TLS days", mappings=NOTLS_CELL, unit="suffix: d", decimals=0, steps=[(RED, None), (AMBER, 7), (GREEN, 30)]),
     {"matcher": {"id": "byName", "options": "MFK"},
      "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}}, {"id": "color", "value": {
          "mode": "fixed", "fixedColor": "text"}}]},
     {"matcher": {"id": "byName", "options": "Pending MFK"},
      "properties": [{"id": "custom.cellOptions", "value": {"type": "color-text"}},
                     {"id": "color", "value": {"mode": "fixed", "fixedColor": AMBER}}]}],
    h=7))
y += 7

# --- host port over time
panels.append(row("Host port", y))
y += 1
panels += [
    timeline("Host port (00 echo)", f"atalla_up{{{F}}}", "{{hsm}}", 0, y,
             "UP when the echo answered. A DOWN bar is a scrape where the host port refused, hung up or timed out.",
             UPDOWN, h=5),
    timeline("Status port", f"atalla_status_port_up{{{F}}}", "{{hsm}}", 12, y,
             "TCP connect to the status port (7001 by default, config.prm).", UPDOWN, h=5),
]
y += 5
panels += [
    timeseries("Echo round trip (00)", [target(f'atalla_command_latency_seconds{{{F}, command="00"}}', "{{hsm}}")],
               0, y, "Round trip of the 00 echo per unit. The line at 500 ms is the AtallaHostPortSlow threshold.",
               unit="s", min_=0, steps=[(GREEN, None), (RED, 0.5)]),
    timeseries("Round trip by command", [target(f'max by (command) (atalla_command_latency_seconds{{{F}}})',
                                                "{{command}}")],
               12, y, "Slowest unit per command: 00, 9A ID, 9A KEY, 9A CRYPTO, 7E.", unit="s", min_=0),
]
y += 8
panels += [
    timeseries("Connect time (TCP + TLS)", [target(f"atalla_connect_seconds{{{F}}}", "{{hsm}}")], 0, y,
               "Time to open the host port connection, including the TLS handshake when tls is on.", unit="s",
               min_=0, w=8),
    timeseries("Error replies (10 m increase)",
               [target(f"sum by (hsm, command, code) (increase(atalla_command_errors_total{{{F}}}[10m]))",
                       "{{hsm}} {{command}} error {{code}}")], 8, y,
               "Error replies by unit, command and error code. 08 in the mock is 'disabled by policy'; check the "
               "command reference for your software version.", min_=0, w=8, bars=True),
    timeseries("Scrape time per unit", [target(f"atalla_scrape_duration_seconds{{{F}}}", "{{hsm}}")], 16, y,
               "How long the exporter took for each unit, all commands included.", unit="s", min_=0, w=8),
]
y += 8

# --- keys and certificates
panels.append(row("MFK, keys and certificates", y))
y += 1
panels += [
    timeline("MFK vs ceremony record", f"atalla_mfk_check_match{{{F}}}", "{{hsm}}", 0, y,
             "MATCH when the MFK check digits equal expect_mfk_check. A MISMATCH bar is AtallaMfkMismatch.", MATCH),
    timeline("Pending MFK", f"atalla_pmfk_loaded{{{F}}}", "{{hsm}}", 12, y,
             "LOADED while a pending MFK sits in the unit: between the SCA load and 9F. Over 24 h fires "
             "AtallaPendingMfkLingering.", PENDING),
]
y += 6
panels += [
    timeseries("Distinct MFKs and pending MFKs per fleet",
               [target('atalla:fleet_distinct_mfk{fleet=~"$fleet"}', "{{fleet}} MFKs"),
                target('atalla:fleet_distinct_pmfk{fleet=~"$fleet"}', "{{fleet}} pending MFKs")],
               0, y, "Above 1 means the units of a fleet disagree: AtallaFleetMfkDiverged or "
               "AtallaFleetPendingMfkDiverged.", min_=0, w=8, steps=[(GREEN, None), (RED, 1.5)]),
    timeline("Stored key check (7E)", f"atalla_key_check_ok{{{F}}}", "{{hsm}}", 8, y,
             "OK when the test AKB still opens with its recorded check digits. Only units with test_akb configured.",
             OKFAIL, w=8),
    timeline("Self test (9A CRYPTO)", f"atalla_selftest_ok{{{F}}}", "{{hsm}}", 16, y,
             "Only units with collect_selftest: true.", PASSFAIL, w=8),
]
y += 6
panels += [
    bargauge("TLS certificate days left", f"min by (hsm) (atalla:tls_certificate_days_until_expiry{{{F}}})", "{{hsm}}",
             0, y, "Host port server certificate, per unit. Units not on TLS are not listed.", "suffix: days",
             [(RED, None), (AMBER, 7), (GREEN, 30)], max_=90),
    timeline("Software version", f'max by (hsm, software) (atalla_info{{{F}}}) * 0 + 1', "{{hsm}} {{software}}",
             8, y, "One bar per unit and version (9A ID). Two versions in one fleet for over an hour fires "
             "AtallaSoftwareVersionDrift.", vmap((1, "running", BLUE)), w=8),
    timeseries("Distinct software versions per fleet",
               [target('atalla:fleet_distinct_software{fleet=~"$fleet"}', "{{fleet}}")], 16, y,
               "Should be 1 outside a rolling upgrade.", min_=0, w=8, h=6, steps=[(GREEN, None), (AMBER, 1.5)]),
]
y += 6

# --- synthetic transactions from the auth hosts
panels.append(row("Synthetic transactions (probe_atalla.py on the auth hosts)", y))
y += 1
panels += [
    timeline("Probe result", f"hsm_probe_up{{{P}}}", "{{hsm}} from {{instance}}", 0, y,
             "OK when every step of the last probe run passed, per HSM and auth host.", OKFAIL),
    table("Last run, step by step", [target(f"max by (hsm, step) (hsm_probe_step_ok{{{P}}})", instant=True, table=True)],
          12, y, "Result of each step in the latest run: connect, echo, mfk, selftest, key_check, generate, pin. "
          "Empty means the step was not configured or did not run because an earlier step failed.",
          [{"id": "groupingToMatrix", "options": {"columnField": "step", "rowField": "hsm", "valueField": "Value"}},
           {"id": "organize", "options": {"renameByName": {"hsm\\step": "HSM"}, "indexByName": {
               n: i for i, n in enumerate(["hsm\\step", "connect", "echo", "mfk", "selftest", "key_check",
                                           "generate", "pin"])}}}],
          [{"matcher": {"id": "byType", "options": "number"},
            "properties": [{"id": "custom.cellOptions", "value": {"type": "color-background", "mode": "basic"}},
                           {"id": "mappings", "value": OKFAIL}]}],
          w=12, h=6),
]
y += 6
panels += [
    timeseries("Probe time per HSM", [target(f'max by (hsm) (hsm_probe_step_seconds{{{P}, step="total"}})', "{{hsm}}")],
               0, y, "Total time of one probe run, worst auth host per HSM.", unit="s", min_=0, w=8),
    timeseries("Probe time by step", [target(f'max by (step) (hsm_probe_step_seconds{{{P}, step!="total"}})',
                                             "{{step}}")],
               8, y, "Slowest HSM per step. A step that grows alone points at that operation (PIN translate, key "
               "generation) rather than the network.", unit="s", min_=0, w=8),
    bargauge("Seconds since last probe run", f"max by (hsm, instance) (time() - hsm_probe_last_run_timestamp_seconds"
             f"{{{P}}})", "{{hsm}} from {{instance}}", 16, y,
             "Age of the newest textfile per HSM and auth host. Over 900 s fires AtallaSyntheticProbeStale.", "s",
             [(GREEN, None), (AMBER, 300), (RED, 900)], max_=1200, names="top"),
]
y += 8

# --- the HSM syslog stream in Loki (logging/): master key, policy and key events, and probe results
L = 'job="hsm-syslog", hsm=~"$hsm"'
panels.append(row("HSM audit log (syslog in Loki)", y))
y += 1
audit_ts = timeseries("Logged events by type", [{"datasource": LOKI, "expr": f"sum by (event) (count_over_time({{{L}}}"
                                                  f"[$__auto]))", "legendFormat": "{{event}}", "refId": "A"}],
                      0, y, "Syslog events per type from the HSMs (atalla) and the probes (atalla-probe). Master key "
                      "and policy events also open a Jira audit task (AtallaMasterKeyEvent, AtallaSecurityPolicyChanged).",
                      w=10, h=8, bars=True, min_=0)
audit_ts["datasource"] = LOKI
panels.append(audit_ts)
panels.append({
    "id": next(_ids), "type": "logs", "title": "Master key and security policy events",
    "description": "Every MFK load, promote and restore and every policy change. Each must match an approved change.",
    "gridPos": {"x": 10, "y": y, "w": 14, "h": 8}, "datasource": LOKI,
    "targets": [{"datasource": LOKI, "refId": "A",
                 "expr": f'{{{L}, app="atalla", event=~`mfk\\..*|policy\\.change`}}'}],
    "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True,
                "showLabels": False, "showCommonLabels": False, "dedupStrategy": "none"}})
y += 8
panels.append({
    "id": next(_ids), "type": "logs", "title": "All HSM and probe log lines",
    "description": "The raw stream. Filter by level or event with the labels in the log details.",
    "gridPos": {"x": 0, "y": y, "w": 24, "h": 9}, "datasource": LOKI,
    "targets": [{"datasource": LOKI, "refId": "A", "expr": f"{{{L}}}"}],
    "options": {"showTime": True, "wrapLogMessage": False, "sortOrder": "Descending", "enableLogDetails": True,
                "showLabels": False, "showCommonLabels": False, "dedupStrategy": "none"}})
y += 9

# --- is the monitoring itself healthy
panels.append(row("Exporter health", y))
y += 1
panels += [
    timeline("Exporter target", 'up{job="atalla-exporter"}', "{{instance}}", 0, y,
             "Prometheus scraping atalla-exporter. DOWN means no Atalla metric is current (AtallaExporterTargetDown).",
             UPDOWN, w=8, h=5),
    timeseries("Scrape errors (10 m increase)",
               [target(f"sum by (hsm, step) (increase(atalla_scrape_errors_total{{{F}}}[10m]))", "{{hsm}} {{step}}")],
               8, y, "Transport failures by unit and step (connect, echo, ...), as opposed to error replies.",
               min_=0, w=8, h=5, bars=True),
    stat("Exporter version", "count by (version) (atalla_exporter_build_info)", 16, y,
         "Version of each running atalla-exporter.", w=8, h=5, steps=[(BLUE, None)]),
]
panels[-1]["options"].update(textMode="name", colorMode="none")
panels[-1]["targets"][0]["legendFormat"] = "atalla-exporter {{version}}"

dashboard = {
    "uid": "atalla-hsm",
    "title": "Atalla payment HSMs",
    "description": "Utimaco Atalla fleet: host port, MFK and pending MFK, keys, TLS, synthetic transactions. "
                   "Fed by atalla-exporter and probe_atalla.py (atalla-hsm-toolkit).",
    "tags": ["hsm", "atalla", "payments"],
    "timezone": "browser",
    "schemaVersion": 39,
    "version": 2,
    "refresh": "30s",
    "time": {"from": "now-6h", "to": "now"},
    "graphTooltip": 1,
    "links": [
        {"title": "Metrics and alerts", "type": "link", "url": REPO + "MONITORING.md", "targetBlank": True,
         "icon": "doc"},
        {"title": "MFK change runbook", "type": "link", "url": REPO + "MFK-CHANGE.md", "targetBlank": True,
         "icon": "doc"},
    ],
    "templating": {"list": [
        {"name": "datasource", "label": "Prometheus", "type": "datasource", "query": "prometheus",
         "current": {}, "hide": 0, "refresh": 1},
        {"name": "loki", "label": "Loki", "type": "datasource", "query": "loki", "current": {}, "hide": 0,
         "refresh": 1},
        {"name": "fleet", "label": "Fleet", "type": "query", "datasource": DS,
         "definition": "label_values(atalla_up, fleet)",
         "query": {"query": "label_values(atalla_up, fleet)", "refId": "fleet"},
         "refresh": 2, "includeAll": True, "multi": True, "allValue": ".*",
         "current": {"text": "All", "value": "$__all"}, "sort": 1},
        {"name": "hsm", "label": "HSM", "type": "query", "datasource": DS,
         "definition": 'label_values(atalla_up{fleet=~"$fleet"}, hsm)',
         "query": {"query": 'label_values(atalla_up{fleet=~"$fleet"}, hsm)', "refId": "hsm"},
         "refresh": 2, "includeAll": True, "multi": True, "allValue": ".*",
         "current": {"text": "All", "value": "$__all"}, "sort": 1},
    ]},
    "annotations": {"list": [
        {"name": "Atalla alerts", "datasource": DS, "enable": False, "iconColor": "red",
         "expr": 'ALERTS{alertname=~"Atalla.*", alertstate="firing"}', "step": "60s",
         "titleFormat": "{{alertname}}", "textFormat": "{{fleet}} {{hsm}}"},
        {"name": "MFK changed", "datasource": DS, "enable": True, "iconColor": "purple",
         "expr": f"(atalla_mfk_info{{{F}}} unless atalla_mfk_info{{{F}}} offset 2m) and on (hsm) (atalla_up offset 2m)", "step": "60s",
         "titleFormat": "MFK changed", "textFormat": "{{hsm}} now on MFK {{check_digits}}"},
        {"name": "Pending MFK loaded", "datasource": DS, "enable": True, "iconColor": "orange",
         "expr": f"(atalla_pmfk_info{{{F}}} unless atalla_pmfk_info{{{F}}} offset 2m) and on (hsm) (atalla_up offset 2m)", "step": "60s",
         "titleFormat": "Pending MFK loaded", "textFormat": "{{hsm}} pending {{check_digits}}"},
    ]},
    "panels": panels,
}

if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(dashboard, indent=2) + "\n")
    print(f"wrote {OUT} ({len(panels)} panels)")
