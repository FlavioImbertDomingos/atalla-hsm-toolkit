"""Turns answers from the Atalla host port into Prometheus metrics.

On every scrape each HSM gets, on one short connection:

  00 echo           -> atalla_up, atalla_command_latency_seconds{command="00"}
  9A ID             -> atalla_info{product, software, serial}
  9A KEY            -> atalla_mfk_info{check_digits}, atalla_pmfk_loaded, atalla_mfk_check_match
  9A CRYPTO         -> atalla_selftest_ok                           (optional)
  7E on a test AKB  -> atalla_key_check_ok                          (optional)

plus a TCP connect to the status port and, on TLS, the server certificate's expiry. A failing
command does not hide the others: it is counted in atalla_command_errors_total and the rest of
the scrape goes on. Nothing is cached between scrapes.

MFK check digits are published as a label. They are designed to be shared (they go on ceremony
forms and partner key exchange letters) and they are what lets one PromQL expression find an HSM
whose MFK differs from the rest of its fleet. With `check_digits: masked` the labels carry a keyed
hash instead (see config.py); the comparison with the ceremony record still uses the real values.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, InfoMetricFamily

from . import __version__
from .client import AtallaClient, AtallaCommandError, AtallaProtocolError
from .config import ExporterConfig, HsmConfig

log = logging.getLogger(__name__)
NS = "atalla"


def check_matches(expected: str, actual: str) -> bool:
    e, a = (expected or "").strip().upper(), (actual or "").strip().upper()
    n = min(len(e), len(a))
    return n >= 4 and e[:n] == a[:n]


@dataclass
class ScrapeResult:
    up: bool = False
    duration: float = 0.0
    connect_seconds: float | None = None
    status_port_up: bool | None = None
    latency: dict[str, float] = field(default_factory=dict)
    command_errors: list[tuple[str, str]] = field(default_factory=list)
    scrape_errors: list[str] = field(default_factory=list)
    identity: dict[str, str] | None = None
    mfk: str | None = None
    pmfk: str | None = None
    selftest: bool | None = None
    key_check: bool | None = None
    tls_cert: tuple[str, float] | None = None


def scrape_one(client: AtallaClient) -> ScrapeResult:
    cfg, r = client.cfg, ScrapeResult()
    started = time.perf_counter()
    if cfg.status_port:
        r.status_port_up = client.status_port_up()
    try:
        session, r.connect_seconds = client.open()
    except AtallaProtocolError as exc:
        log.error("[%s] %s", cfg.name, exc)
        r.scrape_errors.append("connect")
        r.duration = time.perf_counter() - started
        return r

    def attempt(step: str, cmd: str, *fields: str) -> list[str] | None:
        try:
            return session.command(cmd, *fields)
        except AtallaCommandError as exc:
            r.command_errors.append((cmd, exc.code))
            log.warning("[%s] %s: %s", cfg.name, step, exc)
        except AtallaProtocolError as exc:
            r.scrape_errors.append(step)
            log.warning("[%s] %s: %s", cfg.name, step, exc)
        return None

    try:
        if attempt("echo", "00", "EXPORTER") is None:
            return r
        r.up = True
        try:
            r.tls_cert = session.peer_certificate_expiry()
        except ValueError as exc:
            log.warning("[%s] cannot read TLS certificate: %s", cfg.name, exc)
        if cfg.collect_identity:
            ident = attempt("identity", "9A", "ID")
            if ident and len(ident) >= 4:
                r.identity = {"product": ident[1], "software": ident[2], "serial": ident[3]}
        key = attempt("mfk", "9A", "KEY")
        if key:
            r.mfk = key[1] if len(key) > 1 else ""
            r.pmfk = key[2] if len(key) > 2 else ""
        if cfg.collect_selftest:
            st = attempt("selftest", "9A", "CRYPTO")
            r.selftest = bool(st and len(st) > 1 and st[1] == "PASS")
        if cfg.test_akb:
            try:
                cd = session.command("7E", cfg.test_akb)[0]
                r.key_check = check_matches(cfg.test_akb_check_digits, cd)
            except AtallaCommandError as exc:
                r.command_errors.append(("7E", exc.code))
                r.key_check = False
            except AtallaProtocolError:
                r.scrape_errors.append("key_check")
    finally:
        r.latency = dict(session.latency)
        session.close()
        r.duration = time.perf_counter() - started
    return r


class AtallaCollector:
    def __init__(self, config: ExporterConfig):
        self.config = config
        self.clients = [AtallaClient(h) for h in config.hsms]
        self._cmd_errors: dict[tuple[str, str, str], int] = defaultdict(int)
        self._scrape_errors: dict[tuple[str, str], int] = defaultdict(int)
        self._lock = threading.Lock()
        self._extra = sorted({k for h in config.hsms for k in h.labels})

    def _cd(self, digits: str) -> str:
        """The check digits as they appear in a label: as is, or a keyed hash when masked."""
        if self.config.check_digits != "masked" or not digits:
            return digits
        mac = hmac.new(self.config.check_digits_key, digits.upper().encode(), hashlib.sha256)
        return "h:" + mac.hexdigest()[:12]

    def describe(self):
        return []

    def collect(self):
        with ThreadPoolExecutor(max_workers=self.config.max_workers) as pool:
            results = list(pool.map(scrape_one, self.clients))
        yield from self.families(list(zip(self.clients, results, strict=True)))

    def _ln(self, extra: list[str]) -> list[str]:
        return ["hsm", "fleet"] + self._extra + extra

    def _lv(self, cfg: HsmConfig, extra: list[str]) -> list[str]:
        return [cfg.name, cfg.fleet] + [cfg.labels.get(k, "") for k in self._extra] + extra

    def families(self, pairs):
        L, V = self._ln, self._lv  # noqa: N806 - short aliases keep the table readable

        build = InfoMetricFamily(f"{NS}_exporter_build", "atalla-exporter build information")
        build.add_metric([], {"version": __version__})
        yield build

        up = GaugeMetricFamily(f"{NS}_up", "1 if the host port answered the 00 echo command", labels=L([]))
        duration = GaugeMetricFamily(f"{NS}_scrape_duration_seconds", "Time to scrape this HSM", labels=L([]))
        connect = GaugeMetricFamily(
            f"{NS}_connect_seconds", "TCP (and TLS) connect time to the host port", labels=L([])
        )
        status = GaugeMetricFamily(
            f"{NS}_status_port_up", "1 if the status port accepts TCP connections", labels=L(["port"])
        )
        latency = GaugeMetricFamily(
            f"{NS}_command_latency_seconds", "Round trip of each command in the last scrape", labels=L(["command"])
        )
        info = GaugeMetricFamily(f"{NS}_info", "HSM identity from 9A ID", labels=L(["product", "software", "serial"]))
        mfk = GaugeMetricFamily(
            f"{NS}_mfk_info", "Check digits of the current MFK (from 9A KEY)", labels=L(["check_digits"])
        )
        pmfk = GaugeMetricFamily(f"{NS}_pmfk_loaded", "1 if a pending MFK is loaded", labels=L([]))
        pmfk_info = GaugeMetricFamily(
            f"{NS}_pmfk_info", "Check digits of the pending MFK, when one is loaded", labels=L(["check_digits"])
        )
        match = GaugeMetricFamily(
            f"{NS}_mfk_check_match",
            "1 if the MFK check digits match the ceremony record (expect_mfk_check)",
            labels=L(["expected"]),
        )
        selftest = GaugeMetricFamily(f"{NS}_selftest_ok", "1 if the 9A CRYPTO self test passed", labels=L([]))
        keycheck = GaugeMetricFamily(
            f"{NS}_key_check_ok",
            "1 if the test AKB still gives its recorded check digits under the current MFK",
            labels=L([]),
        )
        cert = GaugeMetricFamily(
            f"{NS}_tls_certificate_expiry_timestamp_seconds",
            "notAfter of the host port TLS server certificate",
            labels=L(["subject"]),
        )
        cmd_err = CounterMetricFamily(
            f"{NS}_command_errors", "Error replies by command and error code", labels=L(["command", "code"])
        )
        scrape_err = CounterMetricFamily(
            f"{NS}_scrape_errors", "Transport failures during scrapes, by step", labels=L(["step"])
        )

        with self._lock:
            for client, r in pairs:
                cfg = client.cfg
                for cmd, code in r.command_errors:
                    self._cmd_errors[(cfg.name, cmd, code)] += 1
                for step in r.scrape_errors:
                    self._scrape_errors[(cfg.name, step)] += 1

            by_name = {c.cfg.name: c.cfg for c, _ in pairs}
            for (name, cmd, code), n in sorted(self._cmd_errors.items()):
                cmd_err.add_metric(V(by_name[name], [cmd, code]), n)
            for (name, step), n in sorted(self._scrape_errors.items()):
                scrape_err.add_metric(V(by_name[name], [step]), n)

        for client, r in pairs:
            cfg = client.cfg
            up.add_metric(V(cfg, []), 1.0 if r.up else 0.0)
            duration.add_metric(V(cfg, []), r.duration)
            if r.connect_seconds is not None:
                connect.add_metric(V(cfg, []), r.connect_seconds)
            if r.status_port_up is not None:
                status.add_metric(V(cfg, [str(cfg.status_port)]), 1.0 if r.status_port_up else 0.0)
            for cmd, secs in sorted(r.latency.items()):
                latency.add_metric(V(cfg, [cmd]), secs)
            if r.identity:
                info.add_metric(V(cfg, [r.identity["product"], r.identity["software"], r.identity["serial"]]), 1.0)
            if r.mfk is not None:
                mfk.add_metric(V(cfg, [self._cd(r.mfk)]), 1.0)
                pmfk.add_metric(V(cfg, []), 1.0 if r.pmfk else 0.0)
                if r.pmfk:
                    pmfk_info.add_metric(V(cfg, [self._cd(r.pmfk)]), 1.0)
                if cfg.expect_mfk_check:
                    match.add_metric(
                        V(cfg, [self._cd(cfg.expect_mfk_check)]),
                        1.0 if check_matches(cfg.expect_mfk_check, r.mfk) else 0.0,
                    )
            if r.selftest is not None:
                selftest.add_metric(V(cfg, []), 1.0 if r.selftest else 0.0)
            if r.key_check is not None:
                keycheck.add_metric(V(cfg, []), 1.0 if r.key_check else 0.0)
            if r.tls_cert:
                cert.add_metric(V(cfg, [r.tls_cert[0]]), r.tls_cert[1])

        yield from (
            up,
            duration,
            connect,
            status,
            latency,
            info,
            mfk,
            pmfk,
            pmfk_info,
            match,
            selftest,
            keycheck,
            cert,
            cmd_err,
            scrape_err,
        )
