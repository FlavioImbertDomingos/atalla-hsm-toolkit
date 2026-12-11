# -*- coding: utf-8 -*-
# Copyright (c) 2026 Flavio Domingos
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""Host-port client for the flavioimbertdomingos.atalla collection.

An Atalla takes plain-text commands on a TCP port (7000 by default, TLS optional):

    <CMD#field#field#...#>      ->      <RSP#field#field#...#>

where RSP is CMD with its first character raised by one (00 -> 10, 7E -> 8E, 9A -> AA, 9E -> AE).
An error reply is <00#TTFF#> (error type TT, field FF). There is no login on the host port;
what a client may do is set by the security policy the security administrators load from the SCA.

Stdlib + ansible.module_utils only, so the modules run anywhere Ansible does.
"""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import socket
import ssl
import time

CONNECTION_ARG_SPEC = dict(
    host=dict(type="str", required=True),
    port=dict(type="int", default=7000),
    tls=dict(type="bool", default=False),
    validate_certs=dict(type="bool", default=True),
    ca_path=dict(type="path"),
    client_cert=dict(type="path"),
    client_key=dict(type="path", no_log=False),
    timeout=dict(type="int", default=10),
)


class AtallaTransportError(Exception):
    """Could not talk to the host port (connect, TLS, framing, timeout)."""


class AtallaCommandError(Exception):
    """The HSM answered with an error reply."""

    def __init__(self, command, code):
        super(AtallaCommandError, self).__init__("command %s returned error %s" % (command, code))
        self.command = command
        self.code = code


def response_code(command):
    first = command[0].upper()
    nxt = "A" if first == "9" else chr(ord(first) + 1)
    return nxt + command[1:].upper()


def parse_reply(command, text):
    text = text.strip()
    if not (text.startswith("<") and text.endswith(">")):
        raise AtallaTransportError("malformed reply to %s: %r" % (command, text[:60]))
    fields = text[1:-1].split("#")
    if fields and fields[-1] == "":
        fields = fields[:-1]
    if fields[0] == "00":
        raise AtallaCommandError(command, fields[1] if len(fields) > 1 else "????")
    if fields[0].upper() != response_code(command):
        raise AtallaTransportError("reply %s does not answer command %s" % (fields[0], command))
    return fields[1:]


def check_matches(expected, actual):
    """Ceremony records keep 4 or 6 hex digits; compare on the shorter length, at least 4."""
    e = (expected or "").strip().upper()
    a = (actual or "").strip().upper()
    n = min(len(e), len(a))
    return n >= 4 and e[:n] == a[:n]


class AtallaConnection(object):
    def __init__(self, module):
        self.m = module
        self.sock = None
        self.latency = {}

    def __enter__(self):
        p = self.m.params
        try:
            sock = socket.create_connection((p["host"], p["port"]), timeout=p["timeout"])
            if p["tls"]:
                ctx = ssl.create_default_context(cafile=p["ca_path"])
                if not p["validate_certs"]:
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                if p["client_cert"]:
                    ctx.load_cert_chain(p["client_cert"], p["client_key"])
                sock = ctx.wrap_socket(sock, server_hostname=p["host"])
        except (socket.error, ssl.SSLError) as exc:
            raise AtallaTransportError("connect %s:%s failed: %s" % (p["host"], p["port"], exc))
        self.sock = sock
        return self

    def __exit__(self, *exc):
        try:
            self.sock.close()
        except (socket.error, AttributeError):
            pass
        return False

    def command(self, command, *fields):
        """Send one command; return the reply fields after the response code."""
        msg = "<" + "#".join((command,) + tuple(fields)) + "#>"
        t0 = time.time()
        try:
            self.sock.settimeout(self.m.params["timeout"])
            self.sock.sendall(msg.encode("ascii"))
            buf = b""
            while not buf.rstrip().endswith(b">"):
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise AtallaTransportError("connection closed mid-reply to %s" % command)
                buf += chunk
        except (socket.error, ssl.SSLError) as exc:
            raise AtallaTransportError("%s: %s" % (command, exc))
        self.latency[command] = round(time.time() - t0, 6)
        return parse_reply(command, buf.decode("ascii", "replace"))

    # ---- the few commands the modules share
    def key_status(self):
        """9A KEY -> (MFK check digits, pending MFK check digits or '')."""
        f = self.command("9A", "KEY")
        return (f[1] if len(f) > 1 else ""), (f[2] if len(f) > 2 else "")

    def identity(self):
        f = self.command("9A", "ID")
        return {"product": f[1], "software": f[2], "serial": f[3]} if len(f) >= 4 else {}

    def key_check_digits(self, akb):
        return self.command("7E", akb)[0]
