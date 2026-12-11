"""atalla-exporter against one or two mocks: metrics, fleet labels, every scenario."""

from __future__ import annotations

import sys

import pytest
from conftest import ROOT

sys.path.insert(0, str(ROOT / "exporter"))

from atalla_exporter.collector import AtallaCollector  # noqa: E402
from atalla_exporter.config import ConfigError, ExporterConfig, hsm_from_dict, load_from_file  # noqa: E402
from prometheus_client import CollectorRegistry, generate_latest  # noqa: E402

MFK_CD = "08D7B4"


def scrape(*hsms: dict) -> str:
    reg = CollectorRegistry()
    reg.register(AtallaCollector(ExporterConfig(hsms=[hsm_from_dict(h) for h in hsms])))
    return generate_latest(reg).decode()


def entry(mock, name="hsm1", **kw):
    return dict(
        name=name,
        host="127.0.0.1",
        port=mock.port,
        status_port=mock.status_port,
        fleet="auth-prod",
        expect_mfk_check=MFK_CD,
        timeout=3,
        **kw,
    )


def value(text: str, prefix: str) -> float:
    for line in text.splitlines():
        if line.startswith(prefix):
            return float(line.rsplit(" ", 1)[1])
    raise AssertionError(f"{prefix} not in output")


def test_healthy(atalla):
    m = atalla()
    out = scrape(entry(m, collect_selftest=True))
    assert value(out, 'atalla_up{fleet="auth-prod",hsm="hsm1"}') == 1
    assert 'atalla_info{fleet="auth-prod",hsm="hsm1",product="AT1000",serial="AT1K-000123",software="1.40"} 1.0' in out
    assert f'atalla_mfk_info{{check_digits="{MFK_CD}",fleet="auth-prod",hsm="hsm1"}} 1.0' in out
    assert value(out, 'atalla_mfk_check_match{expected="08D7B4"') == 1
    assert value(out, 'atalla_pmfk_loaded{fleet="auth-prod",hsm="hsm1"}') == 0
    assert value(out, "atalla_selftest_ok{") == 1
    assert value(out, "atalla_status_port_up{") == 1
    assert 'atalla_command_latency_seconds{command="00"' in out
    assert "atalla_command_errors_total" not in out.replace("# HELP atalla_command_errors_total", "").replace(
        "# TYPE atalla_command_errors_total", ""
    )


def test_wrong_mfk_and_fleet_divergence(atalla):
    a, b = atalla(), atalla()
    b.scenario("wrong-mfk")
    out = scrape(entry(a, "hsm1"), entry(b, "hsm2"))
    assert value(out, 'atalla_mfk_check_match{expected="08D7B4",fleet="auth-prod",hsm="hsm1"}') == 1
    assert value(out, 'atalla_mfk_check_match{expected="08D7B4",fleet="auth-prod",hsm="hsm2"}') == 0
    cds = {
        line.split('check_digits="')[1].split('"')[0]
        for line in out.splitlines()
        if line.startswith("atalla_mfk_info{")
    }
    assert len(cds) == 2  # what the AtallaFleetMfkDiverged alert counts


def test_pmfk_loaded(atalla):
    m = atalla()
    m.scenario("pmfk-loaded")
    out = scrape(entry(m))
    assert value(out, "atalla_pmfk_loaded{") == 1
    assert "atalla_pmfk_info{check_digits=" in out


def test_key_check_with_probe_state(atalla):
    import socket

    m = atalla()
    with socket.create_connection(("127.0.0.1", m.port)) as s:
        s.sendall(b"<10#1DUNE000#>")
        akb, cd = s.recv(4096).decode().strip("<>").split("#")[1:3]
    out = scrape(entry(m, test_akb=akb, test_akb_check_digits=cd))
    assert value(out, "atalla_key_check_ok{") == 1
    m.scenario("wrong-mfk")
    out = scrape(entry(m, test_akb=akb, test_akb_check_digits=cd))
    assert value(out, "atalla_key_check_ok{") == 0
    assert value(out, 'atalla_command_errors_total{code="0301",command="7E"') == 1


def test_disabled_and_selftest_fail(atalla):
    m = atalla()
    m.scenario("crypto-fail")
    out = scrape(entry(m, collect_selftest=True))
    assert value(out, "atalla_selftest_ok{") == 0 and value(out, "atalla_up{") == 1


def test_down_and_unreachable(atalla):
    m = atalla()
    m.scenario("down")
    out = scrape(entry(m))
    assert value(out, "atalla_up{") == 0
    assert value(out, 'atalla_scrape_errors_total{fleet="auth-prod",hsm="hsm1",step="echo"}') == 1
    m.stop()
    out = scrape(entry(m))
    assert value(out, "atalla_up{") == 0 and value(out, "atalla_status_port_up{") == 0
    assert 'step="connect"' in out


def test_one_dead_hsm_does_not_hide_the_other(atalla):
    a, b = atalla(), atalla()
    b.stop()
    out = scrape(entry(a, "hsm1"), entry(b, "hsm2"))
    assert value(out, 'atalla_up{fleet="auth-prod",hsm="hsm1"}') == 1
    assert value(out, 'atalla_up{fleet="auth-prod",hsm="hsm2"}') == 0


def test_tls_certificate_expiry(atalla, tls_files):
    import time

    cert, key = tls_files
    m = atalla(MOCK_TLS_CERT=cert, MOCK_TLS_KEY=key)
    out = scrape(entry(m, tls=True, ca_cert=cert))
    assert value(out, "atalla_up{") == 1
    days = (value(out, "atalla_tls_certificate_expiry_timestamp_seconds{") - time.time()) / 86400
    assert 29 < days < 31


def test_config_file_and_errors(tmp_path, monkeypatch):
    cfg = tmp_path / "c.yml"
    cfg.write_text("exporter: {port: 9999}\nhsms:\n  - {name: a, host: 10.0.0.1, fleet: f, labels: {site: phx}}\n")
    c = load_from_file(str(cfg))
    assert c.port == 9999 and c.hsms[0].labels == {"site": "phx"} and c.hsms[0].port == 7000
    with pytest.raises(ConfigError):
        hsm_from_dict({"name": "x"})
    with pytest.raises(ConfigError):
        hsm_from_dict({"name": "x", "host": "h", "test_akb": "1DUNE000,AA,BB"})
