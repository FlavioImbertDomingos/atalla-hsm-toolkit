"""The Wazuh decoders and rules: well-formed XML, unique rule IDs, and every PCRE2 pattern run against the lines
the mock HSM and the probe really send. This does not run a Wazuh manager; use wazuh-logtest for that."""

from __future__ import annotations

import re
import socket
import subprocess
import sys
import threading
import xml.etree.ElementTree as ET

from conftest import ROOT

W = ROOT / "logging" / "wazuh"


def parse(name):
    # Wazuh files hold several top-level elements; wrap them to parse
    text = re.sub(r"<!--.*?-->", "", (W / name).read_text(), flags=re.S)
    return ET.fromstring(f"<root>{text}</root>")


def collect_lines(atalla):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    lines = []

    def accept_all():
        srv.settimeout(6)
        try:
            while True:
                c, _ = srv.accept()
                c.settimeout(2)
                buf = b""
                try:
                    while chunk := c.recv(65536):
                        buf += chunk
                except OSError:
                    pass
                while buf:  # octet-counted frames
                    n, rest = buf.split(b" ", 1)
                    lines.append(rest[: int(n)].decode())
                    buf = rest[int(n) :]
        except OSError:
            pass

    t = threading.Thread(target=accept_all)
    t.start()
    target = f"127.0.0.1:{srv.getsockname()[1]}"
    m = atalla(MOCK_SYSLOG=target, MOCK_NAME="phx-hsm-01", MOCK_SERIAL="AT1K-000121")
    m.load_pmfk()
    with socket.create_connection(("127.0.0.1", m.port)) as s:
        s.sendall(b"<7E#1PUNE000,00,00#>")
        s.recv(100)
        s.sendall(b"<9F#422A26#>")
        s.recv(100)
    m.scenario("cmd-disabled")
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
            target,
        ],
        capture_output=True,
        timeout=30,
    )
    m.stop()
    t.join(10)
    return lines


def decode(line, decoders):
    """Apply the decoders the way Wazuh does: the parent prematch gates, every child regex adds fields."""
    parent = next(d for d in decoders if d.get("name") == "atalla" and d.find("parent") is None)
    if not re.search(parent.find("prematch").text, line):
        return None
    fields = {}
    for d in decoders:
        if d.find("parent") is not None and d.find("parent").text == "atalla":
            m = re.search(d.find("regex").text, line)
            if m:
                names = [n.strip() for n in d.find("order").text.split(",")]
                fields.update(zip(names, m.groups(), strict=True))
    return fields


def test_files_are_well_formed_and_rule_ids_unique():
    decoders = parse("atalla_decoders.xml").findall("decoder")
    assert decoders and all(d.find("regex") is not None or d.find("prematch") is not None for d in decoders)
    rules = parse("atalla_rules.xml").findall(".//rule")
    ids = [r.get("id") for r in rules]
    assert len(ids) == len(set(ids)) and all(100700 <= int(i) <= 100799 for i in ids)
    for r in rules:
        for f in r.findall("field"):
            re.compile(f.text)
    parse("ossec-remote.conf")


def test_decoders_and_rules_on_real_lines(atalla):
    decoders = parse("atalla_decoders.xml").findall("decoder")
    rules = parse("atalla_rules.xml").findall(".//rule")
    lines = collect_lines(atalla)
    decoded = [decode(line, decoders) for line in lines]
    assert all(d is not None for d in decoded), lines
    # Wazuh may strip the syslog header before decoding; the patterns must work both ways
    for line in lines:
        assert decode(line.split(" ", 2)[2], decoders) is not None
    by_event = {d["atalla.event"]: d for d in decoded}
    assert {"mfk.pending_loaded", "command.error", "mfk.promote", "policy.change", "probe.fail"} <= set(by_event)
    promote = by_event["mfk.promote"]
    assert promote["atalla.host"] == "phx-hsm-01" and promote["atalla.serial"] == "AT1K-000121"
    assert (promote["atalla.old_mfk"], promote["atalla.new_mfk"]) == ("08D7B4", "422A26")
    assert by_event["command.error"]["atalla.code"] == "0301" and by_event["command.error"]["atalla.command"] == "7E"
    assert (
        by_event["probe.fail"]["atalla.hsm"] == "phx-hsm-01" and by_event["probe.fail"]["atalla.app"] == "atalla-probe"
    )

    def matching_rules(fields):
        out = []
        for r in rules:
            f = r.find("field")
            if r.find("if_sid") is not None and f is not None and re.search(f.text, fields.get(f.get("name"), "")):
                out.append(r.get("id"))
        return out

    assert matching_rules(promote) == ["100710"]
    assert matching_rules(by_event["mfk.pending_loaded"]) == ["100711"]
    assert matching_rules(by_event["policy.change"]) == ["100712"]
    assert matching_rules(by_event["command.error"]) == ["100713"]
    assert matching_rules(by_event["probe.fail"]) == ["100716"]
