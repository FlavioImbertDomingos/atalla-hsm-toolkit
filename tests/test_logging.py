"""The log path: mock HSM and probe syslog -> Grafana Alloy (logging/alloy/demo.alloy) -> Loki (logging/loki/loki.yml),
then the labels, the line content and the log alert rules (logging/loki/rules) against what Loki stored.

Needs the loki and alloy binaries (LOKI_BIN / ALLOY_BIN, or on PATH); skips without them. CI downloads them.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import pytest
import yaml
from conftest import ROOT, free_port

LOKI = os.environ.get("LOKI_BIN") or shutil.which("loki")
ALLOY = os.environ.get("ALLOY_BIN") or shutil.which("alloy")
LOG = ROOT / "logging"
pytestmark = pytest.mark.skipif(not (LOKI and ALLOY), reason="loki/alloy not installed")


def get(url):
    return json.loads(urllib.request.urlopen(url, timeout=10).read())


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("logs")
    http, grpc, syslog, alloy_http = free_port(), free_port(), free_port(), free_port()
    cfg = yaml.safe_load((LOG / "loki" / "loki.yml").read_text())
    cfg["server"].update(http_listen_port=http, grpc_listen_port=grpc, log_level="error")
    cfg["common"]["path_prefix"] = str(tmp / "loki")
    cfg["common"]["storage"]["filesystem"] = {
        "chunks_directory": str(tmp / "loki/chunks"),
        "rules_directory": str(tmp / "loki/rules"),
    }
    cfg["compactor"]["working_directory"] = str(tmp / "loki/compactor")
    cfg["ruler"]["storage"]["local"]["directory"] = str(LOG / "loki" / "rules")
    cfg["ruler"]["rule_path"] = str(tmp / "loki/rules-temp")
    cfg["ruler"]["alertmanager_url"] = "http://127.0.0.1:1"  # not under test here
    cfg["limits_config"]["reject_old_samples"] = False
    (tmp / "loki.yml").write_text(yaml.safe_dump(cfg))
    alloy_cfg = (LOG / "alloy" / "demo.alloy").read_text().replace("0.0.0.0:1514", f"127.0.0.1:{syslog}")
    (tmp / "demo.alloy").write_text(alloy_cfg)
    loki_log = open(tmp / "loki.log", "w")  # noqa: SIM115 - stays open while Loki runs
    procs = [subprocess.Popen([LOKI, f"-config.file={tmp / 'loki.yml'}"], stdout=subprocess.DEVNULL, stderr=loki_log)]
    base = f"http://127.0.0.1:{http}"
    for _ in range(120):
        try:
            if urllib.request.urlopen(base + "/ready", timeout=1).status == 200:
                break
        except OSError:
            pass
        time.sleep(0.5)
    else:
        raise RuntimeError((tmp / "loki.log").read_text()[-2000:])
    alloy_log = open(tmp / "alloy.log", "w")  # noqa: SIM115 - stays open while Alloy runs
    procs.append(
        subprocess.Popen(
            [
                ALLOY,
                "run",
                str(tmp / "demo.alloy"),
                f"--storage.path={tmp / 'alloy'}",
                f"--server.http.listen-addr=127.0.0.1:{alloy_http}",
            ],
            env=dict(os.environ, LOKI_PUSH_URL=base + "/loki/api/v1/push"),
            stdout=subprocess.DEVNULL,
            stderr=alloy_log,
        )
    )
    for _ in range(60):
        try:
            import socket

            socket.create_connection(("127.0.0.1", syslog), timeout=1).close()
            break
        except OSError:
            time.sleep(0.5)
    else:
        raise RuntimeError((tmp / "alloy.log").read_text()[-2000:])
    yield base, f"127.0.0.1:{syslog}", tmp
    for p in procs:
        p.terminate()
        p.wait(timeout=10)


def query_range(base, q):
    params = urllib.parse.urlencode(
        {
            "query": q,
            "start": str(int((time.time() - 600) * 1e9)),
            "end": str(int((time.time() + 60) * 1e9)),
            "limit": "1000",
        }
    )
    return get(f"{base}/loki/api/v1/query_range?{params}")["data"]["result"]


def wait_streams(base, q, n=1, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        res = query_range(base, q)
        if sum(len(r["values"]) for r in res) >= n:
            return res
        time.sleep(1)
    raise AssertionError(f"Loki has nothing for {q}")


def test_hsm_and_probe_events_arrive_labelled(atalla, pipeline):
    base, syslog, _ = pipeline
    m = atalla(MOCK_SYSLOG=syslog, MOCK_NAME="phx-hsm-01")
    m.load_pmfk()  # mfk.pending_loaded
    import socket

    with socket.create_connection(("127.0.0.1", m.port)) as s:
        s.sendall(b"<7E#1PUNE000,00,00#>")  # command.error: key rejected
        s.recv(100)
        s.sendall(b"<9F#422A26#>")  # mfk.promote
        s.recv(100)
    m.scenario("cmd-disabled")  # policy.change
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "probe" / "probe_atalla.py"),
            "--host",
            "127.0.0.1",
            "--port",
            str(m.port),
            "--name",
            "phx-hsm-01",
            "--expect-mfk-check",
            "08D7B4",
            "--syslog",
            syslog,
        ],
        capture_output=True,
        timeout=30,
    )  # probe.fail: the MFK is now 422A26

    res = wait_streams(base, '{job="hsm-syslog"}', n=5)
    streams = {(r["stream"].get("app"), r["stream"].get("event")): r for r in res}
    assert {
        ("atalla", "mfk.pending_loaded"),
        ("atalla", "command.error"),
        ("atalla", "mfk.promote"),
        ("atalla", "policy.change"),
        ("atalla-probe", "probe.fail"),
    } <= set(streams)
    for r in res:
        assert r["stream"]["hsm"] == "phx-hsm-01"  # HSM messages: hostname; probe messages: structured data
        assert r["stream"]["job"] == "hsm-syslog" and r["stream"]["collector"] == "demo-collector"
    promote = streams[("atalla", "mfk.promote")]
    assert promote["stream"]["level"] == "warning"
    assert "pending MFK 422A26 promoted to current MFK, replacing 08D7B4" in promote["values"][0][1]
    probe_line = streams[("atalla-probe", "probe.fail")]["values"][0][1]
    assert json.loads(probe_line)["mfk_check_match"] is False


def test_log_alert_rules_load_and_their_queries_find_the_events(pipeline):
    base, _, _ = pipeline
    rules = yaml.safe_load((LOG / "loki" / "rules" / "fake" / "atalla-logs.yml").read_text())
    exprs = {r["alert"]: r["expr"] for g in rules["groups"] for r in g["rules"]}
    assert set(exprs) == {
        "AtallaMasterKeyEvent",
        "AtallaSecurityPolicyChanged",
        "AtallaRejectedKeysBurst",
        "AtallaSelfTestFailureLogged",
    }
    # the ruler accepted the file
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            body = urllib.request.urlopen(base + "/loki/api/v1/rules", timeout=5).read().decode()
            if "AtallaMasterKeyEvent" in body:
                break
        except OSError:
            pass
        time.sleep(1)
    else:
        raise AssertionError("Loki ruler did not load logging/loki/rules")

    def instant(q):
        return get(f"{base}/loki/api/v1/query?" + urllib.parse.urlencode({"query": q}))["data"]["result"]

    deadline = time.time() + 30
    while time.time() < deadline and not instant(exprs["AtallaMasterKeyEvent"]):
        time.sleep(1)
    hits = {(r["metric"]["hsm"], r["metric"]["event"]) for r in instant(exprs["AtallaMasterKeyEvent"])}
    assert hits == {("phx-hsm-01", "mfk.pending_loaded"), ("phx-hsm-01", "mfk.promote")}
    assert [r["metric"]["hsm"] for r in instant(exprs["AtallaSecurityPolicyChanged"])] == ["phx-hsm-01"]
    assert instant(exprs["AtallaRejectedKeysBurst"]) == []  # one rejected key is not a burst
    assert instant(exprs["AtallaSelfTestFailureLogged"]) == []
