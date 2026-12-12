#!/usr/bin/env python3
"""
probe_atalla.py: synthetic transaction against an Atalla payment HSM host port.

An Atalla needs no vendor library. The application opens a TCP socket (default port 7000,
ideally TLS) and sends text commands: '<', the command number, fields separated by '#', '>'.
The reply carries the command number with its first character raised by one (00 -> 10,
7E -> 8E, 9A -> AA). An error reply is <00#TTFF#>: error type TT, field FF.

This probe makes the same calls an authorization host makes, from the same host, on a timer:

  connect      TCP (and TLS) to the host port
  echo         00, proves the command processor answers
  mfk          9A KEY, returns the MFK and pending MFK check digits. With --expect-mfk-check
               (or ATALLA_EXPECT_MFK_CHECK) the value is compared with the MFK ceremony record;
               a unit loaded with the wrong MFK fails here and the crypto steps are skipped.
  selftest     9A CRYPTO (optional, --selftest)
  key_check    7E on a stored test AKB, compared with its recorded check digits. Proves a key
               the database already holds still opens under the current MFK. This is the step
               that catches an MFK change that missed a key, or a restore onto the wrong MFK.
  generate     10, a fresh working key under the MFK (optional, --generate); key is discarded
  pin          31, translates a fixed encrypted PIN block between two test PIN keys and compares
               the result with the value recorded at provisioning (optional, --pin)

Test keys live in a state file written once with --provision (all key material in it is
encrypted under the MFK, as in any key database, but keep it 0600 anyway):

  ./probe_atalla.py --host 10.30.40.11 --provision --state-file /opt/atalla-probe/hsm1.json
  ./probe_atalla.py --host 10.30.40.11 --state-file /opt/atalla-probe/hsm1.json \\
      --expect-mfk-check 08D7B4 --generate --pin --prom-textfile /var/lib/node_exporter/textfile/atalla.prom

HSMs that share an MFK accept each other's AKBs, so one state file can be used against every
unit in a fleet: if hsm2 fails key_check with a state file provisioned on hsm1, the two do not
hold the same MFK.

Exit code 0 healthy, 1 the HSM answered but a check failed (error reply or a value that does
not match the record), 2 could not talk to the host port.

Field layouts for 9A, 10, 7E and 31 follow this repo's mock. Several Atalla commands select a
method with a field, and layouts change between software versions: check each one against the
Atalla command reference for your AT1000 before trusting the result. The layouts are kept in
COMMANDS below so a site can change them in one place.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import ssl
import sys
import time

# One place to adapt field layouts to a site's command reference.
COMMANDS = {
    "echo": ("00", ["PROBE"]),
    "status_key": ("9A", ["KEY"]),
    "status_id": ("9A", ["ID"]),
    "selftest": ("9A", ["CRYPTO"]),
    "generate": ("10", ["{header}"]),
    "check_digits": ("7E", ["{akb}"]),
    "pin_translate": ("31", ["{kpe_in}", "{kpe_out}", "{pin_block}", "{pan12}"]),
}
TEST_PIN_BLOCK = "0123456789ABCDEF"  # any 8 bytes are a valid encrypted PIN block for translation
TEST_PAN12 = "123456789012"


class Mismatch(Exception):
    """A value from the HSM does not match the record; stop before the crypto steps."""


class AtallaError(Exception):
    """The HSM answered with an error reply <00#TTFF#>."""

    def __init__(self, command: str, code: str):
        super().__init__(f"command {command} returned error {code}")
        self.command, self.code = command, code


def response_code(cmd: str) -> str:
    first = cmd[0].upper()
    return ("A" if first == "9" else chr(ord(first) + 1)) + cmd[1:].upper()


def build(cmd: str, fields: list[str]) -> bytes:
    return ("<" + "#".join([cmd] + fields) + "#>").encode("ascii")


def parse(cmd: str, raw: bytes) -> list[str]:
    text = raw.decode("ascii").strip()
    if not (text.startswith("<") and text.endswith(">")):
        raise ConnectionError(f"malformed reply to {cmd}: {text[:60]!r}")
    fields = text[1:-1].split("#")
    if fields and fields[-1] == "":
        fields = fields[:-1]
    if fields[0] == "00":  # error reply; an echo answers with 10, so this is never a valid response
        raise AtallaError(cmd, fields[1] if len(fields) > 1 else "????")
    if fields[0].upper() != response_code(cmd):
        raise ConnectionError(f"reply {fields[0]} does not answer command {cmd}")
    return fields[1:]


def transact(sock, cmd: str, fields: list[str], timeout: float) -> list[str]:
    sock.settimeout(timeout)
    sock.sendall(build(cmd, fields))
    buf = b""
    while not buf.rstrip().endswith(b">"):
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("connection closed mid-reply")
        buf += chunk
    return parse(cmd, buf)


def call(sock, name: str, timeout: float, **values) -> list[str]:
    cmd, template = COMMANDS[name]
    return transact(sock, cmd, [f.format(**values) for f in template], timeout)


def check_matches(expected: str, actual: str) -> bool:
    """Ceremony records often keep 4 or 6 hex digits; compare on the shorter length (min 4)."""
    e, a = (expected or "").strip().upper(), (actual or "").strip().upper()
    n = min(len(e), len(a))
    return n >= 4 and e[:n] == a[:n]


def connect(args):
    raw = socket.create_connection((args.host, args.port), timeout=args.timeout)
    if not args.tls:
        return raw
    ctx = ssl.create_default_context(cafile=args.cafile)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    if args.insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    if args.cert:
        ctx.load_cert_chain(args.cert, args.key)
    return ctx.wrap_socket(raw, server_hostname=args.host)


# ------------------------------------------------------------------------- provisioning
def provision(args) -> tuple[int, dict]:
    """Create the test keys once and record their check digits and the expected PIN translation."""
    with connect(args) as sock:
        t = args.timeout
        mfk_cd = call(sock, "status_key", t)[1]
        if args.expect_mfk_check and not check_matches(args.expect_mfk_check, mfk_cd):
            # test keys made under the wrong MFK would make every later run fail on the right one
            return 1, {
                "probe": "atalla",
                "action": "provision",
                "host": args.host,
                "ok": False,
                "error": f"refusing to provision: MFK check digits {mfk_cd} do not match {args.expect_mfk_check}",
            }
        test_akb, test_cd = call(sock, "generate", t, header=args.key_header)[:2]
        kpe_in = call(sock, "generate", t, header=args.pin_key_header)[0]
        kpe_out = call(sock, "generate", t, header=args.pin_key_header)[0]
        expected = call(
            sock, "pin_translate", t, kpe_in=kpe_in, kpe_out=kpe_out, pin_block=TEST_PIN_BLOCK, pan12=TEST_PAN12
        )[0]
    state = {
        "provisioned_on": args.host,
        "provisioned_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mfk_check_digits": mfk_cd,
        "test_akb": test_akb,
        "test_akb_check_digits": test_cd,
        "kpe_in": kpe_in,
        "kpe_out": kpe_out,
        "pin_block_in": TEST_PIN_BLOCK,
        "pan12": TEST_PAN12,
        "pin_block_out": expected,
    }
    fd = os.open(args.state_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(state, fh, indent=2)
    return 0, {
        "probe": "atalla",
        "action": "provision",
        "host": args.host,
        "ok": True,
        "state_file": args.state_file,
        "mfk_check_digits": mfk_cd,
    }


# ------------------------------------------------------------------------- the probe
def run(args) -> tuple[int, dict]:
    state = {}
    if args.state_file and os.path.exists(args.state_file):
        with open(args.state_file) as fh:
            state = json.load(fh)
    result = {
        "probe": "atalla",
        "name": args.name or args.host,
        "host": args.host,
        "port": args.port,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "ok": False,
        "steps": {},
        "latency_s": {},
    }

    def step(name, fn):
        t0 = time.perf_counter()
        try:
            value = fn()
            result["steps"][name] = "ok"
            return value
        except AtallaError as exc:
            result["steps"][name] = f"error {exc.code}"
            result.setdefault("errors", []).append(f"{name}: {exc}")
            raise
        finally:
            result["latency_s"][name] = round(time.perf_counter() - t0, 6)

    try:
        t0 = time.perf_counter()
        sock = connect(args)
        result["latency_s"]["connect"] = round(time.perf_counter() - t0, 6)
        result["steps"]["connect"] = "ok"
    except (OSError, ssl.SSLError) as exc:
        result["steps"]["connect"] = "failed"
        result["error"] = f"connect: {exc}"
        result["latency_s"]["total"] = 0.0
        return 2, result

    rc = 0
    t = args.timeout
    with sock:
        try:
            step("echo", lambda: call(sock, "echo", t))
            key = step("mfk", lambda: call(sock, "status_key", t))
            result["mfk_check_digits"] = key[1] if len(key) > 1 else ""
            result["pmfk_check_digits"] = key[2] if len(key) > 2 else ""
            if args.expect_mfk_check:
                result["mfk_check_match"] = check_matches(args.expect_mfk_check, result["mfk_check_digits"])
                if not result["mfk_check_match"]:
                    result["steps"]["mfk"] = "mismatch"
                    result["error"] = "MFK check digits do not match the ceremony record"
                    raise Mismatch()

            if args.selftest:
                st = step("selftest", lambda: call(sock, "selftest", t))
                if (st[1] if len(st) > 1 else "") != "PASS":
                    result["steps"]["selftest"] = "fail"
                    rc = 1

            if state.get("test_akb"):
                cd = step("key_check", lambda: call(sock, "check_digits", t, akb=state["test_akb"]))[0]
                if not check_matches(state["test_akb_check_digits"], cd):
                    result["steps"]["key_check"] = "mismatch"
                    rc = 1

            if args.generate:
                step("generate", lambda: call(sock, "generate", t, header=args.key_header))

            if args.pin:
                if not state.get("kpe_in"):
                    raise ValueError("--pin needs a provisioned --state-file")
                out = step(
                    "pin",
                    lambda: call(
                        sock,
                        "pin_translate",
                        t,
                        kpe_in=state["kpe_in"],
                        kpe_out=state["kpe_out"],
                        pin_block=state["pin_block_in"],
                        pan12=state["pan12"],
                    ),
                )[0]
                if out.upper() != state["pin_block_out"].upper():
                    result["steps"]["pin"] = "mismatch"
                    rc = 1
        except Mismatch:
            rc = 1
        except AtallaError:
            rc = 1
        except (OSError, ConnectionError, UnicodeDecodeError) as exc:
            result["error"] = f"protocol: {exc}"
            rc = 2
        except ValueError as exc:
            result["error"] = str(exc)
            rc = 1

    result["ok"] = rc == 0
    result["latency_s"]["total"] = round(sum(result["latency_s"].values()), 6)
    return rc, result


def write_prom(path: str, result: dict) -> None:
    labels = f'probe="atalla",hsm="{result["name"]}",host="{result["host"]}"'
    lines = [
        "# HELP hsm_probe_up 1 if the last synthetic transaction succeeded",
        "# TYPE hsm_probe_up gauge",
        f"hsm_probe_up{{{labels}}} {1 if result['ok'] else 0}",
        "# HELP hsm_probe_step_seconds Duration of each probe step",
        "# TYPE hsm_probe_step_seconds gauge",
    ]
    lines += [f'hsm_probe_step_seconds{{{labels},step="{s}"}} {v}' for s, v in result["latency_s"].items()]
    lines += ["# HELP hsm_probe_step_ok 1 if the step passed, 0 if it ran and failed", "# TYPE hsm_probe_step_ok gauge"]
    lines += [f'hsm_probe_step_ok{{{labels},step="{s}"}} {1 if v == "ok" else 0}' for s, v in result["steps"].items()]
    if "mfk_check_match" in result:
        lines += [
            "# HELP hsm_probe_mfk_check_match 1 if the MFK check digits match the ceremony record",
            "# TYPE hsm_probe_mfk_check_match gauge",
            f"hsm_probe_mfk_check_match{{{labels}}} {1 if result['mfk_check_match'] else 0}",
        ]
    if "pmfk_check_digits" in result:
        lines += [
            "# HELP hsm_probe_pmfk_loaded 1 if a pending MFK is loaded",
            "# TYPE hsm_probe_pmfk_loaded gauge",
            f"hsm_probe_pmfk_loaded{{{labels}}} {1 if result['pmfk_check_digits'] else 0}",
        ]
    lines.append(f"hsm_probe_last_run_timestamp_seconds{{{labels}}} {int(time.time())}")
    tmp = path + ".tmp"
    with open(tmp, "w") as f:  # write then rename so node_exporter never reads half a file
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


def send_syslog(target: str, result: dict) -> None:
    """One RFC 5424 message per run over TCP (octet counting), for the central log store or the SIEM."""
    from datetime import UTC, datetime

    failed = ",".join(k for k, v in result.get("steps", {}).items() if v != "ok")
    pri = 16 * 8 + (6 if result.get("ok") else 3)  # local0.info or local0.err
    ts = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    sd = (
        f'[probe@32473 event="probe.{"ok" if result.get("ok") else "fail"}" hsm="{result.get("name", "")}" '
        f'ok="{1 if result.get("ok") else 0}" failed="{failed}"]'
    )
    line = f"<{pri}>1 {ts} {socket.gethostname()} atalla-probe - PROBE {sd} {json.dumps(result, separators=(',', ':'))}"
    host, port = target.rsplit(":", 1)
    try:
        with socket.create_connection((host, int(port)), timeout=3) as s:
            s.sendall(f"{len(line.encode())} {line}".encode())
    except OSError as exc:
        print(f"probe_atalla: syslog to {target} failed: {exc}", file=sys.stderr)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=7000)
    ap.add_argument("--name", help="label for metrics and logs (default: --host)")
    ap.add_argument(
        "--expect-mfk-check",
        default=os.environ.get("ATALLA_EXPECT_MFK_CHECK"),
        help="MFK check digits from the ceremony record (4+ hex); also $ATALLA_EXPECT_MFK_CHECK",
    )
    ap.add_argument("--state-file", help="JSON file with the test keys (written by --provision)")
    ap.add_argument("--provision", action="store_true", help="create the test keys and write --state-file")
    ap.add_argument("--selftest", action="store_true", help="also run the 9A CRYPTO self test")
    ap.add_argument("--generate", action="store_true", help="also generate a working key (10)")
    ap.add_argument("--pin", action="store_true", help="also translate the test PIN block (31)")
    ap.add_argument("--key-header", default="1DUNE000", help="AKB header for generated test keys")
    ap.add_argument("--pin-key-header", default="1PUNE000", help="AKB header for the test PIN keys")
    ap.add_argument("--prom-textfile", help="write Prometheus metrics here (node_exporter textfile dir)")
    ap.add_argument(
        "--syslog",
        default=os.environ.get("ATALLA_PROBE_SYSLOG"),
        help="host:port of a syslog receiver (TCP, RFC 5424); also $ATALLA_PROBE_SYSLOG",
    )
    ap.add_argument("--tls", action="store_true")
    ap.add_argument("--cafile")
    ap.add_argument("--cert")
    ap.add_argument("--key")
    ap.add_argument("--insecure", action="store_true", help="skip TLS certificate checks (lab only)")
    ap.add_argument("--timeout", type=float, default=5.0)
    args = ap.parse_args(argv)
    if args.provision and not args.state_file:
        ap.error("--provision needs --state-file")
    return args


def main(argv=None):
    args = parse_args(argv)
    if args.provision:
        try:
            rc, result = provision(args)
        except (OSError, ConnectionError, AtallaError) as exc:
            rc, result = (
                2 if not isinstance(exc, AtallaError) else 1,
                {"probe": "atalla", "action": "provision", "host": args.host, "ok": False, "error": str(exc)},
            )
    else:
        rc, result = run(args)
        if args.prom_textfile:
            write_prom(args.prom_textfile, result)
        if args.syslog:
            send_syslog(args.syslog, result)
    print(json.dumps(result, separators=(",", ":")))
    sys.exit(rc)


if __name__ == "__main__":
    main()
