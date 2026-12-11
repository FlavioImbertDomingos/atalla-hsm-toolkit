"""Shared fixtures: start the Atalla mock as a subprocess on free ports, switch its scenarios."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MOCK = ROOT / "mock-atalla" / "atalla_mock.py"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Mock:
    def __init__(self, env: dict):
        self.port, self.status_port, self.control_port = free_port(), free_port(), free_port()
        full = dict(
            os.environ,
            MOCK_PORT=str(self.port),
            MOCK_STATUS_PORT=str(self.status_port),
            MOCK_CONTROL_PORT=str(self.control_port),
            MOCK_SLOW_SECONDS="1.2",
            **env,
        )
        self.proc = subprocess.Popen(
            [sys.executable, str(MOCK)], env=full, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        for _ in range(100):
            try:
                self.state()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("mock did not start")

    def _post(self, path):
        req = urllib.request.Request(f"http://127.0.0.1:{self.control_port}{path}", method="POST")
        return json.loads(urllib.request.urlopen(req, timeout=5).read())

    def scenario(self, name):
        return self._post(f"/mock/scenario/{name}")

    def load_pmfk(self, hexkey=""):
        return self._post("/mock/load-pmfk" + (f"/{hexkey}" if hexkey else ""))

    def reset(self):
        return self._post("/mock/reset")

    def state(self):
        return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.control_port}/mock/state", timeout=5).read())

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=5)


@pytest.fixture
def atalla():
    """Factory: atalla(**env) -> Mock. All mocks are stopped after the test."""
    mocks = []

    def start(**env):
        m = Mock({k: str(v) for k, v in env.items()})
        mocks.append(m)
        return m

    yield start
    for m in mocks:
        m.stop()


@pytest.fixture
def tls_files(tmp_path):
    """A self-signed cert/key for 127.0.0.1, valid 30 days."""
    import datetime
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "atalla-mock")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        .sign(key, hashes.SHA256())
    )
    c, k = tmp_path / "cert.pem", tmp_path / "key.pem"
    c.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return str(c), str(k)
