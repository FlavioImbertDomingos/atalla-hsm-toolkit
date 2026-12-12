#!/usr/bin/env python3
"""
receivers.py: stand-ins for Slack, PagerDuty, Jira and a dead man's switch, so the Alertmanager
configuration can be exercised end to end without real accounts.

It implements only what Alertmanager calls:

  POST /slack/<channel>                    Slack incoming webhook            -> "ok"
  POST /pagerduty/v2/enqueue               PagerDuty Events API v2           -> 202
  POST /deadman                            dead man's switch heartbeat       -> 200
  Jira REST API v2 under /jira/rest/api/2  (what Alertmanager's jira_configs uses)
    POST /search                           JQL search (project, ALERT{...} label, status, resolution date)
    POST /issue                            create            PUT /issue/<key>        update
    GET  /issue/<key>/transitions          list              POST /issue/<key>/transitions   move

Inspection, for tests and the demo:
  GET /mock/events   every notification received, in order
  GET /mock/issues   the Jira issues with their status and history
  POST /mock/reset

Environment: MOCK_RECEIVERS_PORT (default 9099).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
EVENTS: list[dict] = []
ISSUES: dict[str, dict] = {}
COUNTER = [0]
TRANSITIONS = {
    "open": [{"id": "31", "name": "Resolve"}, {"id": "41", "name": "Won't Fix"}],
    "done": [{"id": "11", "name": "Reopen"}],
}


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def issue_view(i: dict) -> dict:
    done = i["status"] == "Resolved"
    return {
        "key": i["key"],
        "fields": {
            "status": {"name": i["status"], "statusCategory": {"key": "done" if done else "indeterminate"}},
            "resolution": {"name": i["resolution"]} if i["resolution"] else None,
            "labels": i["labels"],
            "summary": i["summary"],
        },
    }


def search(jql: str) -> list[dict]:
    label = re.search(r'labels="([^"]+)"', jql)
    project = re.search(r'project="([^"]+)"', jql)
    reopen = re.search(r"resolutiondate >= -(\d+)m", jql)
    open_only = "statusCategory != Done" in jql
    out = []
    for i in ISSUES.values():
        if label and label.group(1) not in i["labels"]:
            continue
        if project and project.group(1) != i["project"]:
            continue
        done = i["status"] == "Resolved"
        if open_only and done:
            continue
        if reopen and done and time.time() - i["resolved_at"] > int(reopen.group(1)) * 60:
            continue
        if done and i["resolution"] == "Won't Fix" and "resolution !=" in jql:
            continue
        out.append(i)
    out.sort(key=lambda i: (i["status"] == "Resolved", -i.get("resolved_at", 0)))
    return [issue_view(i) for i in out]


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body=None):
        data = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        self.send_response(code)
        if body is not None:
            self.send_header("Content-Type", "application/json" if not isinstance(body, bytes) else "text/plain")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return {"raw": raw.decode(errors="replace")}

    def log_message(self, *args):
        pass

    def do_GET(self):  # noqa: N802
        with LOCK:
            if self.path == "/mock/events":
                return self._send(200, EVENTS)
            if self.path == "/mock/issues":
                return self._send(200, list(ISSUES.values()))
            if self.path == "/health":
                return self._send(200, {"ok": True})
            m = re.fullmatch(r"/jira/rest/api/2/issue/([A-Z]+-\d+)/transitions", self.path)
            if m and m.group(1) in ISSUES:
                i = ISSUES[m.group(1)]
                return self._send(200, {"transitions": TRANSITIONS["done" if i["status"] == "Resolved" else "open"]})
        self._send(404, {"error": "not found"})

    def do_PUT(self):  # noqa: N802
        body = self._body()
        with LOCK:
            m = re.fullmatch(r"/jira/rest/api/2/issue/([A-Z]+-\d+)", self.path)
            if m and m.group(1) in ISSUES:
                i = ISSUES[m.group(1)]
                f = body.get("fields") or {}
                if f.get("summary"):
                    i["summary"] = f["summary"]
                if f.get("description"):
                    i["description"] = f["description"]
                i["history"].append({"at": now(), "action": "updated"})
                EVENTS.append({"at": now(), "service": "jira", "action": "update", "key": i["key"]})
                return self._send(204)
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        body = self._body()
        path = self.path
        with LOCK:
            if path == "/mock/reset":
                EVENTS.clear()
                ISSUES.clear()
                COUNTER[0] = 0
                return self._send(200, {"ok": True})
            if path.startswith("/slack/"):
                EVENTS.append(
                    {
                        "at": now(),
                        "service": "slack",
                        "channel": "#" + path.split("/", 2)[2],
                        "text": body.get("text") or "",
                        "title": (body.get("attachments") or [{}])[0].get("title", ""),
                    }
                )
                return self._send(200, b"ok")
            if path == "/pagerduty/v2/enqueue":
                EVENTS.append(
                    {
                        "at": now(),
                        "service": "pagerduty",
                        "action": body.get("event_action"),
                        "dedup_key": body.get("dedup_key"),
                        "summary": (body.get("payload") or {}).get("summary"),
                        "severity": (body.get("payload") or {}).get("severity"),
                    }
                )
                return self._send(202, {"status": "success", "dedup_key": body.get("dedup_key")})
            if path == "/deadman":
                EVENTS.append({"at": now(), "service": "deadman", "status": body.get("status")})
                return self._send(200, {"ok": True})
            if path == "/jira/rest/api/2/search":
                return self._send(200, {"issues": search(body.get("jql", ""))})
            if path == "/jira/rest/api/2/issue":
                f = body.get("fields") or {}
                COUNTER[0] += 1
                key = f"{(f.get('project') or {}).get('key', 'HSM')}-{COUNTER[0]}"
                ISSUES[key] = {
                    "key": key,
                    "project": (f.get("project") or {}).get("key"),
                    "summary": f.get("summary"),
                    "description": f.get("description"),
                    "labels": f.get("labels") or [],
                    "priority": (f.get("priority") or {}).get("name"),
                    "issuetype": (f.get("issuetype") or {}).get("name"),
                    "status": "Open",
                    "resolution": None,
                    "resolved_at": 0,
                    "history": [{"at": now(), "action": "created"}],
                }
                EVENTS.append(
                    {
                        "at": now(),
                        "service": "jira",
                        "action": "create",
                        "key": key,
                        "summary": f.get("summary"),
                        "priority": ISSUES[key]["priority"],
                    }
                )
                return self._send(201, {"id": str(10000 + COUNTER[0]), "key": key})
            m = re.fullmatch(r"/jira/rest/api/2/issue/([A-Z]+-\d+)/transitions", path)
            if m and m.group(1) in ISSUES:
                i = ISSUES[m.group(1)]
                tid = (body.get("transition") or {}).get("id")
                name = {t["id"]: t["name"] for ts in TRANSITIONS.values() for t in ts}.get(tid)
                if name in ("Resolve", "Won't Fix"):
                    i.update(
                        status="Resolved",
                        resolution="Done" if name == "Resolve" else "Won't Fix",
                        resolved_at=time.time(),
                    )
                elif name == "Reopen":
                    i.update(status="Open", resolution=None, resolved_at=0)
                else:
                    return self._send(400, {"error": f"unknown transition {tid}"})
                i["history"].append({"at": now(), "action": name})
                EVENTS.append({"at": now(), "service": "jira", "action": name.lower(), "key": i["key"]})
                return self._send(204)
        self._send(404, {"error": f"not found: {path}"})


if __name__ == "__main__":
    port = int(os.environ.get("MOCK_RECEIVERS_PORT", "9099"))
    print(f"mock receivers (Slack, PagerDuty, Jira, dead man's switch) on :{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()  # noqa: S104
