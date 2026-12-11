"""Entry point: `python -m atalla_exporter` or the `atalla-exporter` console script."""

from __future__ import annotations

import logging
import signal
import sys
import threading

from prometheus_client import REGISTRY, start_http_server

from . import __version__
from .collector import AtallaCollector
from .config import ConfigError, load

log = logging.getLogger("atalla_exporter")


def main() -> int:
    try:
        config = load()
    except (ConfigError, OSError, KeyError, ValueError) as exc:
        print(f"atalla-exporter: configuration error: {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=getattr(logging, config.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log.info("atalla-exporter %s starting; %d HSM(s) configured", __version__, len(config.hsms))
    for h in config.hsms:
        log.info("  - %s -> %s:%d tls=%s fleet=%s", h.name, h.host, h.port, h.tls, h.fleet or "-")
    REGISTRY.register(AtallaCollector(config))
    start_http_server(config.port, addr=config.listen_address)
    log.info("listening on http://%s:%d/metrics", config.listen_address, config.port)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    stop.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
