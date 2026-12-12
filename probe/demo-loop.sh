#!/bin/sh
# Compose "probe" service: what the systemd timers do on an auth host, as a loop.
# Provisions one shared test-key file for the fleet, then probes every HSM every 30 s and
# writes node_exporter textfiles. With ATALLA_PROBE_SYSLOG set, each run also goes to the syslog collector.
set -u
STATE=/state/auth-prod.json
EXPECT="${EXPECT_MFK_CHECK:-08D7B4}"
while true; do
  if [ ! -f "$STATE" ]; then
    python3 /probe/probe_atalla.py --host mock-hsm-1 --provision --state-file "$STATE" --expect-mfk-check "$EXPECT" || true
  fi
  for pair in "1 phx-hsm-01" "2 phx-hsm-02" "3 dal-hsm-01"; do
    set -- $pair
    python3 /probe/probe_atalla.py --host "mock-hsm-$1" --name "$2" --state-file "$STATE" \
      --expect-mfk-check "$EXPECT" --generate --pin --prom-textfile "/textfile/atalla_probe_$2.prom" || true
  done
  sleep "${PROBE_INTERVAL:-30}"
done
