"""Talks to one Atalla host port.

Framing: '<' + command + '#' + fields joined by '#' + '#>'. The reply's first field is the
command with its first character raised by one (00 -> 10, 9A -> AA, 7E -> 8E); an error reply is
<00#TTFF#> (error type, field number). No vendor library and no login: a TCP socket, optionally
TLS 1.2+ with a client certificate.

Each scrape opens one connection, sends a few commands on it and closes it, so the exporter does
not hold one of the HSM's connection slots between scrapes.
"""

from __future__ import annotations

import socket
import ssl
import time
from datetime import UTC

from .config import HsmConfig


class AtallaProtocolError(Exception):
    """Transport or framing problem: the HSM could not be talked to."""


class AtallaCommandError(Exception):
    """The HSM answered with an error reply."""

    def __init__(self, command: str, code: str):
        super().__init__(f"command {command} returned error {code}")
        self.command, self.code = command, code


def response_code(cmd: str) -> str:
    first = cmd[0].upper()
    return ("A" if first == "9" else chr(ord(first) + 1)) + cmd[1:].upper()


def parse_reply(cmd: str, text: str) -> list[str]:
    text = text.strip()
    if not (text.startswith("<") and text.endswith(">")):
        raise AtallaProtocolError(f"malformed reply to {cmd}: {text[:60]!r}")
    fields = text[1:-1].split("#")
    if fields and fields[-1] == "":
        fields = fields[:-1]
    if fields[0] == "00":
        raise AtallaCommandError(cmd, fields[1] if len(fields) > 1 else "????")
    if fields[0].upper() != response_code(cmd):
        raise AtallaProtocolError(f"reply {fields[0]} does not answer command {cmd}")
    return fields[1:]


class Session:
    def __init__(self, sock, timeout: float):
        self.sock, self.timeout = sock, timeout
        self.latency: dict[str, float] = {}

    def command(self, cmd: str, *fields: str) -> list[str]:
        t0 = time.perf_counter()
        self.sock.settimeout(self.timeout)
        try:
            self.sock.sendall(("<" + "#".join((cmd,) + fields) + "#>").encode("ascii"))
            buf = b""
            while not buf.rstrip().endswith(b">"):
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise AtallaProtocolError("connection closed mid-reply")
                buf += chunk
        except (OSError, ssl.SSLError) as exc:
            raise AtallaProtocolError(f"{cmd}: {exc}") from exc
        finally:
            # 9A carries its subcommand in field 1 (ID, KEY, CRYPTO): keep them apart
            name = f"{cmd} {fields[0]}" if cmd == "9A" and fields else cmd
            self.latency[name] = time.perf_counter() - t0
        return parse_reply(cmd, buf.decode("ascii", errors="replace"))

    def peer_certificate_expiry(self) -> tuple[str, float] | None:
        if not isinstance(self.sock, ssl.SSLSocket):
            return None
        der = self.sock.getpeercert(binary_form=True)
        if not der:
            return None
        from cryptography import x509

        cert = x509.load_der_x509_certificate(der)
        return cert.subject.rfc4514_string(), cert.not_valid_after_utc.astimezone(UTC).timestamp()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class AtallaClient:
    def __init__(self, cfg: HsmConfig):
        self.cfg = cfg

    def _tls_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context(cafile=self.cfg.ca_cert)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        if not self.cfg.verify_tls:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        if self.cfg.client_cert:
            ctx.load_cert_chain(self.cfg.client_cert, self.cfg.client_key)
        return ctx

    def open(self) -> tuple[Session, float]:
        t0 = time.perf_counter()
        try:
            sock = socket.create_connection((self.cfg.host, self.cfg.port), timeout=self.cfg.timeout)
            if self.cfg.tls:
                sock = self._tls_context().wrap_socket(sock, server_hostname=self.cfg.host)
        except (OSError, ssl.SSLError) as exc:
            raise AtallaProtocolError(f"connect {self.cfg.host}:{self.cfg.port}: {exc}") from exc
        return Session(sock, self.cfg.timeout), time.perf_counter() - t0

    def status_port_up(self) -> bool:
        try:
            socket.create_connection((self.cfg.host, self.cfg.status_port), timeout=self.cfg.timeout).close()
            return True
        except OSError:
            return False
