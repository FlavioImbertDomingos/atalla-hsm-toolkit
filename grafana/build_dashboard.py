#!/usr/bin/env python3
"""Generates grafana/dashboards/atalla-hsm.json. Edit this file, not the JSON:

    python grafana/build_dashboard.py
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).parent / "dashboards" / "atalla-hsm.json"
DS = {"type": "prometheus", "uid": "prometheus"}
_ids = iter(range(1, 1000))


def target(expr, legend="", instant=False, fmt=None):
    t = {"datasource": DS, "expr": expr, "legendFormat": legend or "__auto", "refId": "A"}
    if instant:
        t["instant"] = True
    if fmt:
        t["format"] = fmt
    return t


def thr(*steps):
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for c, v in steps]}


def stat(title, expr, x, y, w=4, h=4, unit=None, steps=None, mappings=None, desc=None):
    d = {"thresholds": thr(*(steps or [("green", None)]))}
    if unit:
        d["unit"] = unit
    if mappings:
        d["mappings"] = mappings
    p = {"id": next(_ids), "type": "stat", "title": title, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "datasource": DS, "targets": [target(expr, instant=True)],
         "fieldConfig": {"defaults": d, "overrides": []},
         "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                     "colorMode": "background", "graphMode": "none", "textMode": "value", "justifyMode": "center"}}
    if desc:
        p["description"] = desc
    return p


def ts(title, targets, x, y, w=12, h=8, unit=None, desc=None, steps=None):
    d = {"custom": {"drawStyle": "line", "lineWidth": 2, "fillOpacity": 5, "showPoints": "never"},
         "color": {"mode": "palette-classic"}}
    if unit:
        d["unit"] = unit
    if steps:
        d["thresholds"] = thr(*steps)
        d["custom"]["thresholdsStyle"] = {"mode": "line"}
    p = {"id": next(_ids), "type": "timeseries", "title": title, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "datasource": DS, "targets": targets, "fieldConfig": {"defaults": d, "overrides": []},
         "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}}}
    if desc:
        p["description"] = desc
    return p


def table(title, targets, x, y, w=24, h=7, organize=None, desc=None):
    for i, t in enumerate(targets):
        t["refId"] = chr(65 + i)
    tr = [{"id": "merge", "options": {}}]
    if organize:
        tr.append({"id": "organize", "options": organize})
    p = {"id": next(_ids), "type": "table", "title": title, "gridPos": {"x": x, "y": y, "w": w, "h": h},
         "datasource": DS, "targets": targets, "transformations": tr,
         "fieldConfig": {"defaults": {}, "overrides": []}, "options": {"showHeader": True}}
    if desc:
        p["description"] = desc
    return p


def row(title, y):
    return {"id": next(_ids), "type": "row", "title": title, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1},
            "collapsed": False, "panels": []}


OKBAD = [{"type": "value", "options": {"0": {"text": "NO", "color": "red"}, "1": {"text": "YES", "color": "green"}}}]
F = 'fleet=~"$fleet", hsm=~"$hsm"'

panels = [
    row("Fleet", 0),
    stat("HSMs answering", f"sum(atalla_up{{{F}}})", 0, 1, steps=[("red", None), ("green", 1)],
         desc="Units that answered the 00 echo on the host port in the last scrape."),
    stat("HSMs down", f"count(atalla_up{{{F}}} == 0) or vector(0)", 4, 1, steps=[("green", None), ("red", 1)]),
    stat("Distinct MFKs in fleet", 'max(atalla:fleet_distinct_mfk{fleet=~"$fleet"})', 8, 1,
         steps=[("green", None), ("red", 2)],
         desc="Must be 1. Two or more means some units hold a different MFK (AtallaFleetMfkDiverged)."),
    stat("MFK matches ceremony", f"min(atalla_mfk_check_match{{{F}}})", 12, 1, mappings=OKBAD,
         steps=[("red", None), ("green", 1)]),
    stat("Pending MFK loaded", f"max(atalla_pmfk_loaded{{{F}}})", 16, 1,
         mappings=[{"type": "value", "options": {"0": {"text": "none", "color": "green"},
                                                 "1": {"text": "LOADED", "color": "orange"}}}],
         steps=[("green", None), ("orange", 1)],
         desc="A pending MFK means an MFK change is in progress (9E then 9F)."),
    stat("Synthetic transactions OK", 'min(hsm_probe_up{probe="atalla", hsm=~"$hsm"})', 20, 1, mappings=OKBAD,
         steps=[("red", None), ("green", 1)]),
    table("HSM inventory", [
        target(f"atalla_info{{{F}}}", instant=True, fmt="table"),
        target(f"atalla_mfk_info{{{F}}}", instant=True, fmt="table"),
    ], 0, 5, h=7, organize={
        "excludeByName": {"Time": True, "Value #A": True, "Value #B": True, "__name__": True, "job": True,
                          "instance": True},
        "renameByName": {"check_digits": "MFK check digits"}},
        desc="Identity from 9A ID and MFK check digits from 9A KEY. Every row in a fleet should show the same MFK."),
    row("Host port", 12),
    ts("Echo round trip (00)", [target(f'atalla_command_latency_seconds{{{F}, command="00"}}', "{{hsm}}")],
       0, 13, unit="s", steps=[("green", None), ("orange", 0.5)]),
    ts("Command round trip by command", [target(f"atalla_command_latency_seconds{{{F}}}", "{{hsm}} {{command}}")],
       12, 13, unit="s"),
    ts("Connect time (TCP + TLS)", [target(f"atalla_connect_seconds{{{F}}}", "{{hsm}}")], 0, 21, unit="s"),
    ts("Error replies (10m increase)", [target(f"increase(atalla_command_errors_total{{{F}}}[10m])",
                                               "{{hsm}} {{command}} err {{code}}")], 12, 21),
    row("Keys and certificates", 29),
    ts("MFK check matches ceremony record", [target(f"atalla_mfk_check_match{{{F}}}", "{{hsm}}")], 0, 30, w=8),
    ts("Stored test key opens (7E)", [target(f"atalla_key_check_ok{{{F}}}", "{{hsm}}")], 8, 30, w=8),
    ts("TLS certificate days left", [target(f"atalla:tls_certificate_days_until_expiry{{{F}}}", "{{hsm}}")],
       16, 30, w=8, unit="d", steps=[("red", None), ("orange", 7), ("green", 30)]),
    row("Synthetic transactions (probe_atalla.py from the auth hosts)", 38),
    ts("Probe result", [target('hsm_probe_up{probe="atalla", hsm=~"$hsm"}', "{{hsm}} from {{instance}}")],
       0, 39, w=8),
    ts("Probe step duration", [target('hsm_probe_step_seconds{probe="atalla", hsm=~"$hsm", step!="total"}',
                                      "{{hsm}} {{step}}")], 8, 39, w=16, unit="s"),
]

dashboard = {
    "uid": "atalla-hsm",
    "title": "Atalla payment HSMs",
    "tags": ["hsm", "atalla", "payments"],
    "timezone": "browser",
    "schemaVersion": 39,
    "version": 1,
    "refresh": "30s",
    "time": {"from": "now-1h", "to": "now"},
    "templating": {"list": [
        {"name": "fleet", "type": "query", "datasource": DS, "query": "label_values(atalla_up, fleet)",
         "refresh": 2, "includeAll": True, "multi": True, "current": {"text": "All", "value": "$__all"}},
        {"name": "hsm", "type": "query", "datasource": DS,
         "query": 'label_values(atalla_up{fleet=~"$fleet"}, hsm)', "refresh": 2, "includeAll": True,
         "multi": True, "current": {"text": "All", "value": "$__all"}},
    ]},
    "annotations": {"list": [{"name": "Atalla alerts", "datasource": DS, "enable": True, "iconColor": "red",
                              "expr": 'ALERTS{alertname=~"Atalla.*", alertstate="firing"}',
                              "titleFormat": "{{alertname}}", "textFormat": "{{hsm}}{{fleet}}"}]},
    "panels": panels,
}

if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(dashboard, indent=2) + "\n")
    print(f"wrote {OUT} ({len(panels)} panels)")
