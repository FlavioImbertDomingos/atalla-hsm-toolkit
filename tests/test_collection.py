"""The Ansible modules (run the way Ansible runs them) and the playbooks, against the mock."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest
import yaml
from conftest import ROOT

COLL = ROOT / "ansible_collections" / "flavioimbertdomingos" / "atalla"
MODULES = COLL / "plugins" / "modules"
MFK_CD, NEW_CD = "08D7B4", "422A26"  # mock default MFK, mock demo pending MFK
NEED_ANSIBLE = pytest.mark.skipif(not shutil.which("ansible-playbook"), reason="ansible-core not installed")


def module(name: str, args: dict, check_mode: bool = False) -> dict:
    payload = {"ANSIBLE_MODULE_ARGS": dict(args, _ansible_check_mode=check_mode)}
    env = dict(os.environ, PYTHONPATH=str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    p = subprocess.run(
        [sys.executable, str(MODULES / f"{name}.py")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        raise AssertionError(f"module {name} printed no JSON: {p.stdout}\n{p.stderr}") from None


def conn(m):
    return {"host": "127.0.0.1", "port": m.port, "timeout": 5}


def inventory(m, n=3):
    """Generate a key inventory on mock m."""
    keys = []
    for i, header in enumerate(["1PUNE000", "1MUNE000", "1KUNE000"][:n]):
        r = module("atalla_command", dict(conn(m), command="10", fields=[header]))
        keys.append({"name": f"key-{i}", "akb": r["response"][0], "check_digits": r["response"][1], "owner": "test"})
    return keys


# ---------------------------------------------------------------- modules
def test_facts(atalla):
    m = atalla()
    r = module("atalla_facts", dict(conn(m), gather=["identity", "keys", "selftest"]))
    f = r["ansible_facts"]["atalla"]
    assert not r.get("failed") and r["changed"] is False
    assert f["identity"] == {"product": "AT1000", "software": "1.40", "serial": "AT1K-000123"}
    assert f["mfk_check_digits"] == MFK_CD and f["pmfk_loaded"] is False and f["selftest"] == "PASS"


def test_facts_unreachable(atalla):
    m = atalla()
    m.stop()
    r = module("atalla_facts", conn(m))
    assert r["failed"] and "connect" in r["msg"]


def test_facts_tls(atalla, tls_files):
    cert, key = tls_files
    m = atalla(MOCK_TLS_CERT=cert, MOCK_TLS_KEY=key)
    r = module("atalla_facts", dict(conn(m), tls=True, ca_path=cert))
    assert r["ansible_facts"]["atalla"]["mfk_check_digits"] == MFK_CD


def test_command_and_errors(atalla):
    m = atalla()
    r = module("atalla_command", dict(conn(m), command="00", fields=["hi"]))
    assert r["response"] == ["hi"] and r["response_code"] == "10" and r["changed"] is False
    r = module("atalla_command", dict(conn(m), command="7E", fields=["garbage"]))
    assert r["failed"] and r["error_code"] == "0301"
    r = module("atalla_command", dict(conn(m), command="7E", fields=["garbage"], ok_errors=["0301"]))
    assert not r.get("failed") and r["error_code"] == "0301"
    r = module("atalla_command", dict(conn(m), command="9F", fields=[NEW_CD]))
    assert r["failed"] and "atalla_mfk_promote" in r["msg"]


def test_key_check(atalla):
    m = atalla()
    keys = inventory(m)
    r = module("atalla_key_check", dict(conn(m), keys=keys))
    assert r["summary"] == {"ok": 3, "mismatch": 0, "rejected": 0}
    keys[1]["check_digits"] = "FFFFFF"
    keys[2]["akb"] = keys[2]["akb"].replace("1KUNE000", "1KUNE001")  # header tampered: MAC must fail
    r = module("atalla_key_check", dict(conn(m), keys=keys))
    assert r["failed"] and r["summary"] == {"ok": 1, "mismatch": 1, "rejected": 1}
    r = module("atalla_key_check", dict(conn(m), keys=keys, fail_on_mismatch=False))
    assert not r.get("failed")


def test_key_check_other_mfk(atalla):
    keys = inventory(atalla())
    other = atalla(MOCK_MFK="00112233445566778899AABBCCDDEEFF0011223344556677")
    r = module("atalla_key_check", dict(conn(other), keys=keys))
    assert r["failed"] and r["summary"]["rejected"] == 3


def test_translate_and_promote(atalla, tmp_path):
    m = atalla()
    keys = inventory(m)
    # no pending MFK yet
    r = module("atalla_mfk_translate", dict(conn(m), keys=keys, expected_pmfk_check=NEW_CD))
    assert r["failed"] and "no pending MFK" in r["msg"]
    m.load_pmfk()
    # wrong ceremony value for the pending MFK
    r = module("atalla_mfk_translate", dict(conn(m), keys=keys, expected_pmfk_check="ABCDEF"))
    assert r["failed"] and "do not match" in r["msg"]
    # check mode: nothing translated
    r = module("atalla_mfk_translate", dict(conn(m), keys=keys, expected_pmfk_check=NEW_CD), check_mode=True)
    assert r["changed"] is False and r["translated"] == 0 and "translated_keys" not in r
    # translate for real, written 0600
    dest = tmp_path / "new.yml"
    r = module("atalla_mfk_translate", dict(conn(m), keys=keys, expected_pmfk_check=NEW_CD, dest=str(dest)))
    assert r["changed"] and r["translated"] == 3
    assert oct(dest.stat().st_mode & 0o777) == "0o600"
    new = yaml.safe_load(dest.read_text())
    assert [k["check_digits"] for k in new] == [k["check_digits"] for k in keys]
    assert all(n["akb"] != o["akb"] and n["owner"] == "test" for n, o in zip(new, keys, strict=True))
    # new keys do not open yet, old keys do
    assert module("atalla_key_check", dict(conn(m), keys=new))["failed"]
    # promote: refuses without confirm, check mode changes nothing
    r = module("atalla_mfk_promote", dict(conn(m), expected_pmfk_check=NEW_CD))
    assert r["failed"] and "confirm" in r["msg"]
    r = module("atalla_mfk_promote", dict(conn(m), expected_pmfk_check=NEW_CD, confirm=True), check_mode=True)
    assert r["changed"] and m.state()["mfk_check_digits"] == MFK_CD
    r = module("atalla_mfk_promote", dict(conn(m), expected_pmfk_check="ABCD", confirm=True))
    assert r["failed"] and "do not match" in r["msg"]
    r = module("atalla_mfk_promote", dict(conn(m), expected_pmfk_check=NEW_CD, confirm=True))
    assert r["changed"] and r["mfk_check_digits"] == NEW_CD
    assert r["diff"]["before"] == {"mfk": MFK_CD, "pmfk": NEW_CD}
    # idempotent
    r = module("atalla_mfk_promote", dict(conn(m), expected_pmfk_check=NEW_CD, confirm=True))
    assert r["changed"] is False
    # after 9F: new keys open, old keys are rejected
    assert module("atalla_key_check", dict(conn(m), keys=new))["summary"]["ok"] == 3
    assert module("atalla_key_check", dict(conn(m), keys=keys))["summary"]["rejected"] == 3


# ---------------------------------------------------------------- playbooks
def playbook(name, inv, *extra, check=False):
    env = dict(
        os.environ,
        ANSIBLE_COLLECTIONS_PATH=str(ROOT),
        ANSIBLE_LOCALHOST_WARNING="false",
        ANSIBLE_INVENTORY_UNPARSED_WARNING="false",
        ANSIBLE_NOCOLOR="1",
        ANSIBLE_RETRY_FILES_ENABLED="0",
    )
    cmd = ["ansible-playbook", f"flavioimbertdomingos.atalla.{name}", "-i", str(inv), *extra]
    if check:
        cmd.append("--check")
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)


def fleet_inventory(tmp_path, *mocks):
    hosts = {f"hsm-{i + 1}": {"atalla_host": "127.0.0.1", "atalla_port": m.port} for i, m in enumerate(mocks)}
    inv = tmp_path / "inventory.yml"
    inv.write_text(yaml.safe_dump({"auth_prod": {"hosts": hosts}}))
    return inv


@NEED_ANSIBLE
def test_fleet_compare(atalla, tmp_path):
    a, b, c = atalla(), atalla(), atalla()
    inv = fleet_inventory(tmp_path, a, b, c)
    rep = tmp_path / "fleet.md"
    args = [
        "-e",
        "atalla_fleet=auth_prod",
        "-e",
        f"atalla_expected_mfk_check={MFK_CD}",
        "-e",
        f"atalla_compare_report_path={rep}",
        "-e",
        f"atalla_compare_report_json={tmp_path / 'f.json'}",
    ]
    p = playbook("fleet_compare", inv, *args)
    assert p.returncode == 0, p.stdout[-3000:]
    assert rep.read_text().count("| OK |") == 3
    c.scenario("wrong-mfk")
    p = playbook("fleet_compare", inv, *args)
    assert p.returncode != 0
    text = rep.read_text()
    assert "DIFFERS: mfk, mfk_vs_ceremony" in text and text.count("| OK |") == 2
    report = json.loads((tmp_path / "f.json").read_text())
    assert report["hsm-3"]["summary"]["mfk"] == "EB7A8D"


@NEED_ANSIBLE
def test_key_inventory_playbook(atalla, tmp_path):
    a, b = atalla(), atalla(MOCK_MFK="00112233445566778899AABBCCDDEEFF0011223344556677")
    keys = tmp_path / "keys.yml"
    keys.write_text(yaml.safe_dump(inventory(a, 2)))
    inv = fleet_inventory(tmp_path, a, b)
    rep = tmp_path / "keys.md"
    p = playbook(
        "key_inventory_check",
        inv,
        "-e",
        "atalla_fleet=auth_prod",
        "-e",
        f"atalla_key_inventory={keys}",
        "-e",
        f"atalla_inventory_report_path={rep}",
    )
    assert p.returncode != 0
    text = rep.read_text()
    assert "| key-0 |" in text and "REJECTED (error 0301)" in text and " ok |" in text


@NEED_ANSIBLE
def test_mfk_rotation_end_to_end(atalla, tmp_path):
    a, b = atalla(), atalla()
    keys = tmp_path / "keys.yml"
    keys.write_text(yaml.safe_dump(inventory(a)))
    out = tmp_path / "keys-new.yml"
    inv = fleet_inventory(tmp_path, a, b)
    base = [
        "-e",
        "atalla_fleet=auth_prod",
        "-e",
        f"atalla_current_mfk_check={MFK_CD}",
        "-e",
        f"atalla_new_mfk_check={NEW_CD}",
        "-e",
        f"atalla_key_inventory={keys}",
        "-e",
        f"atalla_key_inventory_out={out}",
        "-e",
        f"atalla_rotation_report_path={tmp_path / 'chg.md'}",
    ]
    # preflight fails: nobody loaded the pending MFK
    p = playbook("mfk_rotation", inv, *base)
    assert p.returncode != 0 and "Do not continue" in p.stdout
    # a pending MFK on one unit only still fails
    a.load_pmfk()
    assert playbook("mfk_rotation", inv, *base).returncode != 0
    b.load_pmfk()
    # check mode runs end to end and changes nothing
    p = playbook("mfk_rotation", inv, *base, check=True)
    assert p.returncode == 0, p.stdout[-3000:]
    assert a.state()["mfk_check_digits"] == MFK_CD and not out.exists()
    # without YES it translates and then stops before 9F
    p = playbook("mfk_rotation", inv, *base)
    assert p.returncode != 0 and "atalla_confirm_promote=YES" in p.stdout and out.exists()
    assert a.state()["mfk_check_digits"] == MFK_CD
    # with YES: promoted one by one, new keys proven on each, report written
    p = playbook("mfk_rotation", inv, *base, "-e", "atalla_confirm_promote=YES")
    assert p.returncode == 0, p.stdout[-4000:]
    assert a.state()["mfk_check_digits"] == NEW_CD and b.state()["mfk_check_digits"] == NEW_CD
    assert a.state()["pmfk_check_digits"] is None
    assert f"New MFK check digits: {NEW_CD}" in (tmp_path / "chg.md").read_text()
    # re-run is a no-op
    p = playbook("mfk_rotation", inv, *base, "-e", "atalla_confirm_promote=YES")
    assert p.returncode == 0, p.stdout[-3000:]
    assert "changed=0" in p.stdout.split("PLAY RECAP")[1]


@NEED_ANSIBLE
def test_probe_role_without_systemd(atalla, tmp_path):
    a, b = atalla(), atalla()
    b.scenario("wrong-mfk")
    vars_file = tmp_path / "vars.yml"
    vars_file.write_text(
        yaml.safe_dump(
            {
                "atalla_probe_dir": str(tmp_path / "probe"),
                "atalla_probe_textfile_dir": str(tmp_path / "textfile"),
                "atalla_probe_python": sys.executable,
                "atalla_probe_install_timers": False,
                "atalla_probe_become": False,
                "atalla_probe_targets": [
                    {
                        "name": "hsm-1",
                        "host": "127.0.0.1",
                        "port": a.port,
                        "expect_mfk_check": MFK_CD,
                        "generate": True,
                        "pin": True,
                    },
                    {"name": "hsm-2", "host": "127.0.0.1", "port": b.port, "expect_mfk_check": MFK_CD},
                ],
            }
        )
    )
    inv = tmp_path / "hosts.yml"
    inv.write_text(
        yaml.safe_dump(
            {
                "atalla_probe_hosts": {
                    "hosts": {
                        "localhost": {"ansible_connection": "local", "ansible_python_interpreter": sys.executable}
                    }
                }
            }
        )
    )
    p = playbook("probes", inv, "-e", f"@{vars_file}")
    assert p.returncode != 0 and "Synthetic transaction failed from localhost for:" in p.stdout and "hsm-2" in p.stdout
    prom = (tmp_path / "textfile" / "atalla_probe_hsm-1.prom").read_text()
    assert 'hsm_probe_up{probe="atalla",hsm="hsm-1",host="127.0.0.1"} 1' in prom and 'step="pin"' in prom
    assert "hsm_probe_mfk_check_match" in (tmp_path / "textfile" / "atalla_probe_hsm-2.prom").read_text()
    b.scenario("healthy")
    p = playbook("probes", inv, "-e", f"@{vars_file}")
    assert p.returncode == 0, p.stdout[-3000:]
