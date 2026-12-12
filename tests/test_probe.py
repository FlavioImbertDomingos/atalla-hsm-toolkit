"""probe_atalla.py against the mock: every step, every failure it is meant to catch."""

from __future__ import annotations

import json
import os
import subprocess
import sys

from conftest import ROOT

PROBE = str(ROOT / "probe" / "probe_atalla.py")
MFK_CD = "08D7B4"  # check digits of the mock's default MFK


def run(mock, *args, env=None):
    p = subprocess.run(
        [sys.executable, PROBE, "--host", "127.0.0.1", "--port", str(mock.port), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    return p.returncode, json.loads(p.stdout)


def provisioned(mock, tmp_path):
    state = str(tmp_path / "probe.json")
    rc, out = run(mock, "--provision", "--state-file", state)
    assert rc == 0 and out["ok"], out
    return state


def test_healthy_full_run(atalla, tmp_path):
    m = atalla()
    state = provisioned(m, tmp_path)
    assert oct(os.stat(state).st_mode & 0o777) == "0o600"
    rc, out = run(m, "--state-file", state, "--expect-mfk-check", MFK_CD, "--generate", "--pin", "--selftest")
    assert rc == 0 and out["ok"], out
    assert out["mfk_check_match"] is True and out["pmfk_check_digits"] == ""
    assert set(out["steps"]) == {"connect", "echo", "mfk", "selftest", "key_check", "generate", "pin"}
    assert all(v == "ok" for v in out["steps"].values())


def test_echo_only_without_state(atalla):
    rc, out = run(atalla())
    assert rc == 0 and list(out["steps"]) == ["connect", "echo", "mfk"]


def test_wrong_mfk_fails_on_check_digits_and_skips_crypto(atalla, tmp_path):
    m = atalla()
    state = provisioned(m, tmp_path)
    m.scenario("wrong-mfk")
    rc, out = run(m, "--state-file", state, "--expect-mfk-check", MFK_CD, "--generate", "--pin")
    assert rc == 1 and out["mfk_check_match"] is False and out["steps"]["mfk"] == "mismatch"
    assert "key_check" not in out["steps"] and "pin" not in out["steps"]


def test_wrong_mfk_without_ceremony_value_is_still_caught_by_the_stored_key(atalla, tmp_path):
    m = atalla()
    state = provisioned(m, tmp_path)
    m.scenario("wrong-mfk")
    rc, out = run(m, "--state-file", state)
    assert rc == 1 and out["steps"]["key_check"].startswith("error 03")


def test_second_hsm_with_other_mfk_rejects_fleet_state_file(atalla, tmp_path):
    hsm1 = atalla()
    hsm2 = atalla(MOCK_MFK="00112233445566778899AABBCCDDEEFF0011223344556677")
    state = provisioned(hsm1, tmp_path)
    assert run(hsm1, "--state-file", state)[0] == 0
    rc, out = run(hsm2, "--state-file", state)
    assert rc == 1 and out["steps"]["key_check"] == "error 0301"


def test_pending_mfk_is_reported(atalla, tmp_path):
    m = atalla()
    m.scenario("pmfk-loaded")
    rc, out = run(m, "--expect-mfk-check", MFK_CD)
    assert rc == 0 and out["pmfk_check_digits"]


def test_disabled_command_is_a_failed_step(atalla, tmp_path):
    m = atalla()
    state = provisioned(m, tmp_path)
    m.scenario("cmd-disabled")
    rc, out = run(m, "--state-file", state, "--generate")
    assert rc == 1 and out["steps"]["key_check"] == "error 0800"


def test_selftest_failure(atalla):
    m = atalla()
    m.scenario("crypto-fail")
    rc, out = run(m, "--selftest")
    assert rc == 1 and out["steps"]["selftest"] == "fail"


def test_expected_check_from_environment(atalla):
    m = atalla()
    rc, out = run(m, env=dict(os.environ, ATALLA_EXPECT_MFK_CHECK="FFFF"))
    assert rc == 1 and out["mfk_check_match"] is False


def test_short_ceremony_value_matches():
    sys.path.insert(0, str(ROOT / "probe"))
    import probe_atalla as p

    assert p.check_matches("08D7", "08D7B4")
    assert not p.check_matches("08D", "08D7B4")  # fewer than 4 digits proves nothing
    assert p.response_code("9A") == "AA" and p.response_code("350") == "450" and p.response_code("7E") == "8E"


def test_hung_up_listener_is_exit_2(atalla):
    m = atalla()
    m.scenario("down")
    rc, out = run(m, "--timeout", "2")
    assert rc == 2 and "protocol" in out["error"]


def test_unreachable_is_exit_2(atalla):
    m = atalla()
    m.stop()
    rc, out = run(m, "--timeout", "1")
    assert rc == 2 and out["error"].startswith("connect:")


def test_slow_hsm_still_passes_but_latency_shows(atalla):
    m = atalla()
    m.scenario("slow")
    rc, out = run(m)
    assert rc == 0 and out["latency_s"]["echo"] > 1.0


def test_tls(atalla, tls_files):
    cert, key = tls_files
    m = atalla(MOCK_TLS_CERT=cert, MOCK_TLS_KEY=key)
    rc, out = run(m, "--tls", "--cafile", cert, "--expect-mfk-check", MFK_CD)
    assert rc == 0 and out["ok"], out
    rc, out = run(m, "--expect-mfk-check", MFK_CD, "--timeout", "2")  # plain TCP to a TLS port
    assert rc == 2


def test_prometheus_textfile(atalla, tmp_path):
    m = atalla()
    state = provisioned(m, tmp_path)
    prom = tmp_path / "atalla.prom"
    rc, _ = run(
        m, "--name", "phx-hsm-01", "--state-file", state, "--expect-mfk-check", MFK_CD, "--prom-textfile", str(prom)
    )
    text = prom.read_text()
    assert rc == 0
    assert 'hsm_probe_up{probe="atalla",hsm="phx-hsm-01",host="127.0.0.1"} 1' in text
    assert 'hsm_probe_mfk_check_match{probe="atalla",hsm="phx-hsm-01",host="127.0.0.1"} 1' in text
    assert 'step="key_check"' in text and "hsm_probe_pmfk_loaded" in text


def test_provision_refuses_wrong_mfk(atalla, tmp_path):
    m = atalla()
    m.scenario("wrong-mfk")
    state = tmp_path / "s.json"
    rc, out = run(m, "--provision", "--state-file", str(state), "--expect-mfk-check", MFK_CD)
    assert rc == 1 and "refusing" in out["error"] and not state.exists()


def test_syslog_one_rfc5424_message_per_run(atalla):
    import socket
    import threading

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    got = []

    def accept():
        c, _ = srv.accept()
        got.append(c.recv(65536).decode())
        c.close()

    t = threading.Thread(target=accept)
    t.start()
    m = atalla()
    m.scenario("wrong-mfk")
    rc, _ = run(
        m, "--name", "dal-hsm-01", "--expect-mfk-check", MFK_CD, "--syslog", f"127.0.0.1:{srv.getsockname()[1]}"
    )
    t.join(5)
    assert rc == 1
    length, msg = got[0].split(" ", 1)
    assert int(length) == len(msg.encode())
    assert (
        msg.startswith("<131>1 ")
        and ' atalla-probe - PROBE [probe@32473 event="probe.fail" hsm="dal-hsm-01" ok="0" failed="mfk"]' in msg
    )
    assert json.loads(msg.split("] ", 1)[1])["mfk_check_match"] is False
