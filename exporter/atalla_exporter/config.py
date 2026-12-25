"""Configuration: environment variables for one HSM, or a YAML file for a fleet.

One HSM:
    ATALLA_HOST=10.30.40.11 ATALLA_NAME=phx-hsm-01 ATALLA_EXPECT_MFK_CHECK=08D7B4 atalla-exporter

A fleet (ATALLA_EXPORTER_CONFIG=/config/atalla-exporter.yml):
    exporter: {port: 9742}
    hsms:
      - name: phx-hsm-01
        host: 10.30.40.11
        fleet: auth-prod                 # HSMs in one fleet must hold the same MFK
        expect_mfk_check: 08D7B4         # from the MFK ceremony record
        tls: true
        ca_cert: /config/ca.pem

The Atalla host port has no login, so there are no passwords here. Access is controlled by the
network, TLS (optionally with a client certificate) and which commands the security officers
enabled. The exporter only sends read-only commands: 00 echo, 9A status, and optionally 7E on
one test key.

MFK check digits are published as labels by default. A site whose policy keeps them out of
monitoring sets `check_digits: masked` and a key file: labels then carry a keyed hash (HMAC-SHA256)
instead. Equal check digits still give equal labels, so the fleet checks keep working, but the
values can't be read back. A plain hash would not do: six hex digits are only 16.7 million values.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import yaml


class ConfigError(Exception):
    """Raised when the configuration is missing something we need."""


@dataclass
class HsmConfig:
    name: str
    host: str
    port: int = 7000
    status_port: int = 7001  # 0 = do not check
    fleet: str = ""
    expect_mfk_check: str = ""
    tls: bool = False
    verify_tls: bool = True
    ca_cert: str | None = None
    client_cert: str | None = None
    client_key: str | None = None
    timeout: float = 5.0
    collect_identity: bool = True
    collect_selftest: bool = False  # 9A CRYPTO; turn on if the security policy allows it
    test_akb: str = ""  # optional: a test key in the key database ...
    test_akb_check_digits: str = ""  # ... and its recorded check digits (7E each scrape)
    labels: dict[str, str] = field(default_factory=dict)


@dataclass
class ExporterConfig:
    hsms: list[HsmConfig]
    port: int = 9742
    listen_address: str = "0.0.0.0"
    log_level: str = "INFO"
    max_workers: int = 8
    check_digits: str = "full"  # full | masked
    check_digits_key: bytes = b""  # HMAC key for masked labels, read from check_digits_key_file


CHECK_DIGITS_MODES = ("full", "masked")


def _check_digits_setting(mode, key_file) -> tuple[str, bytes]:
    mode = str(mode or "full").strip().lower()
    if mode not in CHECK_DIGITS_MODES:
        raise ConfigError(f"check_digits must be one of {', '.join(CHECK_DIGITS_MODES)}, not {mode!r}")
    if mode == "full":
        return mode, b""
    if not key_file:
        raise ConfigError("check_digits: masked needs check_digits_key_file")
    with open(key_file, "rb") as fh:
        key = fh.read().strip()
    if len(key) < 16:
        raise ConfigError(f"{key_file}: the masking key must be at least 16 bytes")
    return mode, key


def _truthy(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def hsm_from_dict(entry: dict) -> HsmConfig:
    name = entry.get("name")
    if not name:
        raise ConfigError("every hsm entry needs a 'name'")
    if not entry.get("host"):
        raise ConfigError(f"[{name}] needs a 'host'")
    akb, akb_cd = str(entry.get("test_akb") or ""), str(entry.get("test_akb_check_digits") or "")
    if bool(akb) != bool(akb_cd):
        raise ConfigError(f"[{name}] test_akb and test_akb_check_digits go together")
    if entry.get("test_akb_file"):
        import json

        with open(entry["test_akb_file"]) as fh:  # the probe's --provision state file
            st = json.load(fh)
        akb, akb_cd = st["test_akb"], st["test_akb_check_digits"]
    return HsmConfig(
        name=str(name),
        host=str(entry["host"]),
        port=int(entry.get("port", 7000)),
        status_port=int(entry.get("status_port", 7001)),
        fleet=str(entry.get("fleet", "")),
        expect_mfk_check=str(entry.get("expect_mfk_check", "") or "").upper(),
        tls=_truthy(entry.get("tls"), False),
        verify_tls=_truthy(entry.get("verify_tls"), True),
        ca_cert=entry.get("ca_cert"),
        client_cert=entry.get("client_cert"),
        client_key=entry.get("client_key"),
        timeout=float(entry.get("timeout", 5.0)),
        collect_identity=_truthy(entry.get("collect_identity"), True),
        collect_selftest=_truthy(entry.get("collect_selftest"), False),
        test_akb=akb,
        test_akb_check_digits=akb_cd.upper(),
        labels={str(k): str(v) for k, v in (entry.get("labels") or {}).items()},
    )


def load_from_file(path: str) -> ExporterConfig:
    with open(path) as fh:
        raw = yaml.safe_load(fh) or {}
    hsms = raw.get("hsms") or []
    if not hsms:
        raise ConfigError(f"{path}: 'hsms' list is empty")
    ex = raw.get("exporter") or {}
    mode, key = _check_digits_setting(
        os.environ.get("ATALLA_CHECK_DIGITS", ex.get("check_digits")),
        os.environ.get("ATALLA_CHECK_DIGITS_KEY_FILE", ex.get("check_digits_key_file")),
    )
    return ExporterConfig(
        hsms=[hsm_from_dict(h) for h in hsms],
        port=int(os.environ.get("ATALLA_EXPORTER_PORT", ex.get("port", 9742))),
        listen_address=str(ex.get("listen_address", "0.0.0.0")),
        log_level=os.environ.get("ATALLA_EXPORTER_LOG_LEVEL", ex.get("log_level", "INFO")),
        max_workers=int(ex.get("max_workers", 8)),
        check_digits=mode,
        check_digits_key=key,
    )


def load_from_env() -> ExporterConfig:
    host = os.environ.get("ATALLA_HOST")
    if not host:
        raise ConfigError("No configuration found. Set ATALLA_HOST or point ATALLA_EXPORTER_CONFIG at a YAML file.")
    entry = {
        "name": os.environ.get("ATALLA_NAME", host),
        "host": host,
        "port": os.environ.get("ATALLA_PORT", 7000),
        "status_port": os.environ.get("ATALLA_STATUS_PORT", 7001),
        "fleet": os.environ.get("ATALLA_FLEET", ""),
        "expect_mfk_check": os.environ.get("ATALLA_EXPECT_MFK_CHECK", ""),
        "tls": os.environ.get("ATALLA_TLS"),
        "verify_tls": os.environ.get("ATALLA_VERIFY_TLS"),
        "ca_cert": os.environ.get("ATALLA_CA_CERT"),
        "client_cert": os.environ.get("ATALLA_CLIENT_CERT"),
        "client_key": os.environ.get("ATALLA_CLIENT_KEY"),
        "timeout": os.environ.get("ATALLA_TIMEOUT", 5),
        "collect_selftest": os.environ.get("ATALLA_COLLECT_SELFTEST"),
        "test_akb_file": os.environ.get("ATALLA_TEST_AKB_FILE"),
    }
    mode, key = _check_digits_setting(
        os.environ.get("ATALLA_CHECK_DIGITS"), os.environ.get("ATALLA_CHECK_DIGITS_KEY_FILE")
    )
    return ExporterConfig(
        hsms=[hsm_from_dict(entry)],
        check_digits=mode,
        check_digits_key=key,
        port=int(os.environ.get("ATALLA_EXPORTER_PORT", 9742)),
        listen_address=os.environ.get("ATALLA_EXPORTER_LISTEN", "0.0.0.0"),
        log_level=os.environ.get("ATALLA_EXPORTER_LOG_LEVEL", "INFO"),
    )


def load() -> ExporterConfig:
    path = os.environ.get("ATALLA_EXPORTER_CONFIG")
    return load_from_file(path) if path else load_from_env()
