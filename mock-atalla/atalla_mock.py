#!/usr/bin/env python3
"""
atalla_mock.py: a stateful pretend Utimaco Atalla payment HSM for demos and tests.

It speaks the Atalla host-command framing on the host port: a command is plain text that starts
with '<', separates fields with '#' and ends with '>'. The first field is the command number and
the response number is the command number with its first character raised by one
(00 -> 10, 7E -> 8E, 9A -> AA, 350 -> 450). Errors come back as <00#TTFF#> where TT is an error
type and FF the field that caused it.

Unlike a pure protocol mock, it does real cryptography so the demo means something:

  * an MFK (24-byte 3DES key) and an optional pending MFK (PMFK)
  * working keys are returned in an AKB-shaped block: 8-char header, the key encrypted under a
    header-dependent variant of the MFK, and a MAC over header + key. Change one header byte or
    present the block to an HSM with a different MFK and the MAC check fails, as on a real AKB.
  * check digits are 3DES(key, 00..00), first 6 hex digits
  * 9E really re-encrypts a block from the MFK to the PMFK, 9F really promotes the PMFK
  * 31 really translates an ISO format 0 PIN block between two PIN keys

The AKB here is simplified (HMAC-SHA-256 instead of the 3DES MAC, a hashed variant instead of
the documented MFK variants). Field layouts below are this mock's, chosen to look like the
commands in the Atalla command reference. Check every layout against the reference manual for
your AT1000 software version before pointing the probe or the collection at a real unit.

Commands
  <00#data#>                       echo                      -> <10#data#>
  <10#HEADER#>                     generate working key      -> <20#AKB#check digits#>
  <7E#AKB#>                        check digits of a key     -> <8E#check digits#>
  <31#KPE_IN#KPE_OUT#PINBLOCK#PAN12#>  translate PIN (fmt 0) -> <41#PINBLOCK#>
  <9A#ID#>                         identity                  -> <AA#ID#product#software#serial#>
  <9A#KEY#>                        master key status         -> <AA#KEY#MFK cd#PMFK cd or empty#>
  <9A#CRYPTO#>                     self test                 -> <AA#CRYPTO#PASS|FAIL#>
  <9E#AKB#>                        translate MFK -> PMFK     -> <AE#AKB under PMFK#check digits#>
  <9F#PMFK cd#>                    promote PMFK to MFK       -> <AF#new MFK cd#>

Mock error types (placeholders; the reference manual lists the real ones)
  01 unknown command     02 bad field (FF = field number)    03 AKB MAC failed / wrong MFK
  06 no pending MFK      07 check digits do not match         08 command disabled by policy
  09 self test failed

Environment
  MOCK_PORT          host port (default 7000)
  MOCK_STATUS_PORT   status port, accepts and closes (default 7001; 0 to disable)
  MOCK_CONTROL_PORT  HTTP control port (default 7080)
  MOCK_MFK           48 hex chars (default a fixed demo key)
  MOCK_PMFK          48 hex chars, a pending MFK loaded at start (optional)
  MOCK_SERIAL        serial number reported by 9A ID (default AT1K-000123)
  MOCK_SOFTWARE      software version reported by 9A ID (default 1.40)
  MOCK_SCENARIO      healthy | wrong-mfk | pmfk-loaded | cmd-disabled | crypto-fail | slow | down
  MOCK_TLS_CERT, MOCK_TLS_KEY   wrap the host port in TLS (both PEM paths)
  MOCK_NAME          hostname used in syslog messages (default: MOCK_SERIAL)
  MOCK_SYSLOG        host:port of a syslog receiver (TCP, RFC 5424, octet counting). When set, the mock
                     sends an audit event for security-relevant activity: master key changes, translated
                     keys, rejected keys and commands, self test failures, configuration restores, policy
                     changes. The message layout is this mock's (SD-ID atalla@32473, 32473 being the IANA
                     number reserved for documentation); check what your units or 360 HSM Monitoring send.

Syslog events (MSGID / event)
  MFK      mfk.pending_loaded  mfk.promote  mfk.restore        KEY   key.translate
  CMD      command.error (code, command)                        SELF  selftest.fail
  POLICY   policy.change (commands disabled or enabled)

Control (HTTP on MOCK_CONTROL_PORT)
  POST /mock/scenario/<name>    switch scenario        GET /mock/state     current state as JSON
  POST /mock/reset              keys back to start     GET /mock/health    200 when listening
  POST /mock/load-pmfk[/<hex>]  load a pending MFK, as the security administrators do from the SCA
"""

from __future__ import annotations

import binascii
import hashlib
import hmac
import json
import os
import secrets
import socketserver
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cryptography.hazmat.primitives.ciphers import Cipher, modes

try:  # cryptography >= 43 moved 3DES to the "decrepit" package
    from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
except ImportError:  # pragma: no cover
    from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES

DEFAULT_MFK = "0123456789ABCDEFFEDCBA98765432100123456789ABCDEF"
WRONG_MFK = "89ABCDEF0123456776543210FEDCBA9889ABCDEF01234567"
DEMO_PMFK = "1F2E3D4C5B6A79880F1E2D3C4B5A69781F2E3D4C5B6A7988"
SCENARIOS = ("healthy", "wrong-mfk", "pmfk-loaded", "cmd-disabled", "crypto-fail", "slow", "down")
DISABLED_IN_SCENARIO = {"10", "7E", "31"}
USAGES = set("PMKDEVCGI")  # PIN, MAC, KEK, data, ...  (mock's own subset)


# ------------------------------------------------------------------------- crypto helpers
def tdes(key: bytes, data: bytes, encrypt: bool = True) -> bytes:
    c = Cipher(TripleDES(key), modes.CBC(b"\x00" * 8))
    op = c.encryptor() if encrypt else c.decryptor()
    return op.update(data) + op.finalize()


def check_digits(key: bytes) -> str:
    c = Cipher(TripleDES(key), modes.ECB()).encryptor()
    return (c.update(b"\x00" * 8) + c.finalize()).hex().upper()[:6]


def _variant(mfk: bytes, header: str) -> bytes:
    mask = hashlib.sha256(b"variant" + header.encode()).digest()[:24]
    return bytes(a ^ b for a, b in zip(mfk, mask, strict=True))


def _mac(mfk: bytes, header: str, enc: bytes) -> str:
    mk = hashlib.sha256(b"mac" + mfk).digest()
    return hmac.new(mk, header.encode() + enc, hashlib.sha256).hexdigest().upper()[:16]


def wrap(mfk: bytes, header: str, key: bytes) -> str:
    enc = tdes(_variant(mfk, header), key)
    return f"{header},{enc.hex().upper()},{_mac(mfk, header, enc)}"


class AkbError(Exception):
    pass


def unwrap(mfk: bytes, akb: str) -> tuple[str, bytes]:
    try:
        header, enc_hex, mac = akb.split(",")
        enc = binascii.unhexlify(enc_hex)
    except (ValueError, binascii.Error):
        raise AkbError("format") from None
    if len(header) != 8 or not hmac.compare_digest(mac.upper(), _mac(mfk, header, enc)):
        raise AkbError("mac")
    return header, tdes(_variant(mfk, header), enc, encrypt=False)


def pin_block_fmt0(pin: str, pan12: str) -> bytes:
    p = bytes.fromhex((f"0{len(pin)}{pin}").ljust(16, "F"))
    a = bytes.fromhex("0000" + pan12)
    return bytes(x ^ y for x, y in zip(p, a, strict=True))


# ------------------------------------------------------------------------- syslog audit events
import queue  # noqa: E402
import socket  # noqa: E402
from datetime import UTC, datetime  # noqa: E402

_SYSLOG_Q: queue.Queue = queue.Queue(maxsize=10000)
SEVERITY = {"err": 3, "warning": 4, "notice": 5, "info": 6}


def _sd_escape(v) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"').replace("]", "\\]")


def audit(msgid: str, event: str, message: str, severity: str = "notice", **params) -> None:
    """Queue one RFC 5424 message: <PRI>1 TIMESTAMP HOST atalla - MSGID [atalla@32473 ...] MSG"""
    if not os.environ.get("MOCK_SYSLOG"):
        return
    pri = 16 * 8 + SEVERITY[severity]  # facility local0
    ts = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    host = os.environ.get("MOCK_NAME") or STATE.serial
    sd = " ".join(f'{k}="{_sd_escape(v)}"' for k, v in {"event": event, "serial": STATE.serial, **params}.items())
    line = f"<{pri}>1 {ts} {host} atalla - {msgid} [atalla@32473 {sd}] {message}"
    try:
        _SYSLOG_Q.put_nowait(line)
    except queue.Full:
        pass


def _syslog_sender():
    target = os.environ.get("MOCK_SYSLOG")
    if not target:
        return
    host, port = target.rsplit(":", 1)
    sock, last = None, 0.0
    while True:
        line = _SYSLOG_Q.get()
        frame = f"{len(line.encode())} {line}".encode()
        # Collectors close idle connections (Alloy after 120 s). A write to a socket the peer already closed
        # still succeeds locally and the message is lost, so reconnect after any idle gap.
        if sock is not None and time.time() - last > 30:
            sock.close()
            sock = None
        for _ in range(3):
            try:
                if sock is None:
                    sock = socket.create_connection((host, int(port)), timeout=5)
                sock.sendall(frame)
                last = time.time()
                break
            except OSError:
                sock = None
                time.sleep(1)


# ------------------------------------------------------------------------- state
class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.scenario = os.environ.get("MOCK_SCENARIO", "healthy")
        self.serial = os.environ.get("MOCK_SERIAL", "AT1K-000123")
        self.software = os.environ.get("MOCK_SOFTWARE", "1.40")
        self.commands = 0
        self.reset()

    def reset(self):
        self.mfk = bytes.fromhex(os.environ.get("MOCK_MFK", DEFAULT_MFK))
        p = os.environ.get("MOCK_PMFK")
        self.pmfk = bytes.fromhex(p) if p else None

    def effective_mfk(self) -> bytes:
        return bytes.fromhex(WRONG_MFK) if self.scenario == "wrong-mfk" else self.mfk

    def effective_pmfk(self) -> bytes | None:
        if self.scenario == "pmfk-loaded" and self.pmfk is None:
            return bytes.fromhex(DEMO_PMFK)
        return self.pmfk

    def as_dict(self):
        p = self.effective_pmfk()
        return {
            "scenario": self.scenario,
            "serial": self.serial,
            "software": self.software,
            "mfk_check_digits": check_digits(self.effective_mfk()),
            "pmfk_check_digits": check_digits(p) if p else None,
            "commands_served": self.commands,
        }


STATE = State()


def err(etype: str, field: int = 0, cmd: str = "") -> str:
    code = f"{etype}{field:02d}"
    if cmd and etype in ("03", "08", "06", "07"):  # the ones a security team wants to see
        meaning = {
            "03": "key rejected (AKB MAC failed or wrong MFK)",
            "08": "command disabled by security policy",
            "06": "no pending MFK",
            "07": "check digits do not match",
        }[etype]
        audit("CMD", "command.error", f"command {cmd} refused: {meaning}", "warning", command=cmd, code=code)
    return f"<00#{code}#>"


def response_code(cmd: str) -> str:
    first = cmd[0]
    nxt = "A" if first == "9" else chr(ord(first) + 1)
    return nxt + cmd[1:]


def answer(line: str) -> str:
    """line is the text between '<' and '>'."""
    fields = line.split("#")
    if fields and fields[-1] == "":
        fields = fields[:-1]
    if not fields or not fields[0]:
        return err("01")
    cmd, args = fields[0].upper(), fields[1:]
    rsp = response_code(cmd)
    s = STATE
    with s.lock:
        s.commands += 1
        if s.scenario == "cmd-disabled" and cmd in DISABLED_IN_SCENARIO:
            return err("08", cmd=cmd)
        mfk, pmfk = s.effective_mfk(), s.effective_pmfk()

        if cmd == "00":
            return f"<{rsp}#{'#'.join(args)}#>"

        if cmd == "9A":
            sub = (args[0] if args else "").upper()
            if sub == "ID":
                return f"<{rsp}#ID#AT1000#{s.software}#{s.serial}#>"
            if sub == "KEY":
                return f"<{rsp}#KEY#{check_digits(mfk)}#{check_digits(pmfk) if pmfk else ''}#>"
            if sub == "CRYPTO":
                if s.scenario == "crypto-fail":
                    audit("SELF", "selftest.fail", "cryptographic self test failed", "err")
                return f"<{rsp}#CRYPTO#{'FAIL' if s.scenario == 'crypto-fail' else 'PASS'}#>"
            return err("02", 1)

        if cmd == "10":
            header = args[0].upper() if args else ""
            if len(header) != 8 or header[0] != "1" or header[1] not in USAGES:
                return err("02", 1)
            key = secrets.token_bytes(16)
            key24 = key + key[:8]
            return f"<{rsp}#{wrap(mfk, header, key24)}#{check_digits(key24)}#>"

        if cmd == "7E":
            if not args:
                return err("02", 1)
            try:
                _, key = unwrap(mfk, args[0])
            except AkbError:
                return err("03", 1, cmd)
            return f"<{rsp}#{check_digits(key)}#>"

        if cmd == "31":
            if len(args) < 4:
                return err("02", len(args) + 1)
            try:
                h_in, k_in = unwrap(mfk, args[0])
            except AkbError:
                return err("03", 1)
            try:
                h_out, k_out = unwrap(mfk, args[1])
            except AkbError:
                return err("03", 2)
            if h_in[1] != "P" or h_out[1] != "P":
                return err("02", 1 if h_in[1] != "P" else 2)
            try:
                block = binascii.unhexlify(args[2])
                assert len(block) == 8
            except (binascii.Error, AssertionError):
                return err("02", 3)
            clear = tdes(k_in, block, encrypt=False)
            return f"<{rsp}#{tdes(k_out, clear).hex().upper()}#>"

        if cmd == "9E":
            if pmfk is None:
                return err("06", cmd=cmd)
            if not args:
                return err("02", 1)
            try:
                header, key = unwrap(mfk, args[0])
            except AkbError:
                return err("03", 1, cmd)
            audit(
                "KEY",
                "key.translate",
                f"key {header} translated from MFK {check_digits(mfk)} to pending MFK {check_digits(pmfk)}",
                "info",
                header=header,
                kcv=check_digits(key),
                pmfk=check_digits(pmfk),
            )
            return f"<{rsp}#{wrap(pmfk, header, key)}#{check_digits(key)}#>"

        if cmd == "9F":
            if pmfk is None:
                return err("06", cmd=cmd)
            want = (args[0] if args else "").upper()
            have = check_digits(pmfk)
            if len(want) < 4 or not have.startswith(want[:6]):
                return err("07", 1, cmd)
            audit(
                "MFK",
                "mfk.promote",
                f"pending MFK {have} promoted to current MFK, replacing {check_digits(mfk)}",
                "warning",
                old_mfk=check_digits(mfk),
                new_mfk=have,
            )
            s.mfk, s.pmfk = pmfk, None
            if s.scenario == "pmfk-loaded":
                s.scenario = "healthy"
            return f"<{rsp}#{check_digits(s.mfk)}#>"

        return err("01")


# ------------------------------------------------------------------------- host port
class HostHandler(socketserver.BaseRequestHandler):
    def handle(self):
        if STATE.scenario == "down":
            return  # accept, then hang up: what a dead listener behind a load balancer looks like
        buf = b""
        while True:
            try:
                chunk = self.request.recv(4096)
            except (OSError, ssl.SSLError):
                return
            if not chunk:
                return
            buf += chunk
            while b">" in buf:
                raw, buf = buf.split(b">", 1)
                start = raw.rfind(b"<")
                if start < 0:
                    continue
                reply = answer(raw[start + 1 :].decode("ascii", errors="replace"))
                if STATE.scenario == "slow":
                    time.sleep(float(os.environ.get("MOCK_SLOW_SECONDS", "2.5")))
                self.request.sendall(reply.encode())


class HostServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, handler, tls: ssl.SSLContext | None = None):
        self.tls = tls
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = super().get_request()
        if self.tls:
            sock = self.tls.wrap_socket(sock, server_side=True)
        return sock, addr


class StatusHandler(socketserver.BaseRequestHandler):
    def handle(self):
        pass  # reachability only


# ------------------------------------------------------------------------- control port
class Control(BaseHTTPRequestHandler):
    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        if self.path == "/mock/health":
            return self._send(200, {"ok": True})
        if self.path in ("/mock/state", "/mock/scenario"):
            return self._send(200, dict(STATE.as_dict(), scenarios=list(SCENARIOS)))
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path == "/mock/reset":
            with STATE.lock:
                STATE.reset()
                STATE.scenario = "healthy"
            return self._send(200, STATE.as_dict())
        if self.path.startswith("/mock/load-pmfk"):
            # what the security administrators do from the SCA before an MFK change
            hexkey = self.path.rsplit("/", 1)[1] if self.path.count("/") > 2 else DEMO_PMFK
            try:
                key = bytes.fromhex(hexkey)
                assert len(key) == 24
            except (ValueError, AssertionError):
                return self._send(400, {"error": "pending MFK must be 48 hex characters"})
            with STATE.lock:
                STATE.pmfk = key
            audit(
                "MFK",
                "mfk.pending_loaded",
                f"pending MFK {check_digits(key)} loaded from the SCA",
                "warning",
                pmfk=check_digits(key),
            )
            return self._send(200, STATE.as_dict())
        if self.path.startswith("/mock/scenario/"):
            name = self.path.rsplit("/", 1)[1]
            if name not in SCENARIOS:
                return self._send(400, {"error": f"unknown scenario {name}", "scenarios": list(SCENARIOS)})
            with STATE.lock:
                before, STATE.scenario = STATE.scenario, name
            if name == "wrong-mfk":
                audit(
                    "MFK",
                    "mfk.restore",
                    f"configuration restored from Backup Operator cards, MFK now {check_digits(STATE.effective_mfk())}",
                    "warning",
                    mfk=check_digits(STATE.effective_mfk()),
                )
            if name == "cmd-disabled":
                audit(
                    "POLICY",
                    "policy.change",
                    "security policy changed: commands 10, 7E, 31 disabled",
                    "warning",
                    disabled="10,7E,31",
                )
            if before == "cmd-disabled" and name != "cmd-disabled":
                audit(
                    "POLICY",
                    "policy.change",
                    "security policy changed: commands 10, 7E, 31 enabled",
                    "notice",
                    enabled="10,7E,31",
                )
            return self._send(200, STATE.as_dict())
        self._send(404, {"error": "not found"})

    def log_message(self, *args):
        pass


def tls_context() -> ssl.SSLContext | None:
    cert, key = os.environ.get("MOCK_TLS_CERT"), os.environ.get("MOCK_TLS_KEY")
    if not (cert and key):
        return None
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx


def serve():
    port = int(os.environ.get("MOCK_PORT", "7000"))
    status_port = int(os.environ.get("MOCK_STATUS_PORT", "7001"))
    control_port = int(os.environ.get("MOCK_CONTROL_PORT", "7080"))
    tls = tls_context()
    threading.Thread(target=_syslog_sender, daemon=True).start()
    host = HostServer(("0.0.0.0", port), HostHandler, tls)  # noqa: S104
    threading.Thread(target=host.serve_forever, daemon=True).start()
    if status_port:
        st = HostServer(("0.0.0.0", status_port), StatusHandler)  # noqa: S104
        threading.Thread(target=st.serve_forever, daemon=True).start()
    ctl = ThreadingHTTPServer(("0.0.0.0", control_port), Control)  # noqa: S104
    print(
        f"Atalla mock: host :{port}{' (TLS)' if tls else ''}, status :{status_port}, control :{control_port}, "
        f"scenario={STATE.scenario}, MFK cd={check_digits(STATE.mfk)}",
        flush=True,
    )
    ctl.serve_forever()


if __name__ == "__main__":
    serve()
