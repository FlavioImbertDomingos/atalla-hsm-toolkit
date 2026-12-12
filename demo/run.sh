#!/bin/sh
# The demo story, in order. Every step is a real command you would run against a real fleet.
# Runs in the compose "demo" container, or anywhere with Python 3 + ansible-core and three mocks:
#
#   HSM1=127.0.0.1:17001 HSM2=127.0.0.1:17002 HSM3=127.0.0.1:17003 \
#   CTL1=http://127.0.0.1:17081 CTL2=http://127.0.0.1:17082 CTL3=http://127.0.0.1:17083 sh demo/run.sh
set -eu
step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
note() { printf '\033[0;33m    %s\033[0m\n' "$*"; }
must_fail() { if "$@"; then echo "expected this to fail: $*"; exit 1; fi; }
# Printed after each planned refusal, so red Ansible output is not mistaken for a broken demo.
refused() { printf '\033[1;32m    REFUSED, AS DESIGNED: %s\033[0m\n' "$*"; }

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
PROBE="python3 $ROOT/probe/probe_atalla.py"
CTL="python3 $HERE/mockctl.py"
HSM1="${HSM1:-mock-hsm-1:7000}"; HSM2="${HSM2:-mock-hsm-2:7000}"; HSM3="${HSM3:-mock-hsm-3:7000}"
CTL1="${CTL1:-http://mock-hsm-1:7080}"; CTL2="${CTL2:-http://mock-hsm-2:7080}"; CTL3="${CTL3:-http://mock-hsm-3:7080}"
MFK=08D7B4        # check digits on the MFK ceremony record
NEW_MFK=422A26    # check digits on the ceremony record of the new MFK
WORK="${WORK:-$(mktemp -d)}"
STATE="${PROBE_STATE:-$WORK/probe-auth-prod.json}"
export ANSIBLE_COLLECTIONS_PATH="${ANSIBLE_COLLECTIONS_PATH:-$ROOT}"
# Ansible's own SSH agent code imports DSA and triggers a cryptography deprecation warning; it is noise here.
export PYTHONWARNINGS="${PYTHONWARNINGS:-ignore}"
export ANSIBLE_LOCALHOST_WARNING=false ANSIBLE_INVENTORY_UNPARSED_WARNING=false ANSIBLE_RETRY_FILES_ENABLED=0

host() { echo "${1%:*}"; }
port() { echo "${1##*:}"; }
cat > "$WORK/inventory.yml" <<EOF
auth_prod:
  hosts:
    phx-hsm-01: {atalla_host: $(host "$HSM1"), atalla_port: $(port "$HSM1")}
    phx-hsm-02: {atalla_host: $(host "$HSM2"), atalla_port: $(port "$HSM2")}
    dal-hsm-01: {atalla_host: $(host "$HSM3"), atalla_port: $(port "$HSM3")}
EOF
INV="-i $WORK/inventory.yml -e atalla_fleet=auth_prod"
for c in "$CTL1" "$CTL2" "$CTL3"; do $CTL "$c" reset >/dev/null; done
printf '\n\033[1;33mSteps 4, 6, 9, 11 and 12 fail on purpose. Red Ansible output followed by a green\n'
printf '"REFUSED, AS DESIGNED" line is a safety check stopping a bad change.\033[0m\n'

step "1. Facts: what is in the fleet? (00 echo, 9A ID, 9A KEY)"
ansible-playbook flavioimbertdomingos.atalla.facts $INV

step "2. Fleet check: same MFK everywhere, and it is the one on the ceremony record"
ansible-playbook flavioimbertdomingos.atalla.fleet_compare $INV -e atalla_expected_mfk_check=$MFK
cat /tmp/atalla-fleet-report.md

step "3. Synthetic transaction from the auth host: provision test keys once, then echo, MFK, stored key, generate, PIN translate"
$PROBE --host "$(host "$HSM1")" --port "$(port "$HSM1")" --provision --state-file "$STATE" --expect-mfk-check $MFK
for h in "$HSM1" "$HSM2" "$HSM3"; do
  $PROBE --host "$(host "$h")" --port "$(port "$h")" --state-file "$STATE" --expect-mfk-check $MFK --generate --pin
done
note "One state file for the fleet: units that share an MFK open each other's AKBs."

step "4. Break it: dal-hsm-01 was restored from the wrong Backup Operator cards (different MFK)"
$CTL "$CTL3" scenario wrong-mfk
must_fail ansible-playbook flavioimbertdomingos.atalla.fleet_compare $INV -e atalla_expected_mfk_check=$MFK
refused "the fleet check stopped: dal-hsm-01 holds MFK EB7A8D, not 08D7B4 from the ceremony record."
cat /tmp/atalla-fleet-report.md
note "The probe on the auth host sees it too, even without the ceremony value: the stored test key no longer opens."
set +e
$PROBE --host "$(host "$HSM3")" --port "$(port "$HSM3")" --state-file "$STATE"; rc=$?
set -e
[ "$rc" -eq 1 ] || { echo "expected probe exit 1, got $rc"; exit 1; }
refused "the probe exited 1: dal-hsm-01 rejected the stored test key (7E error 0301, AKB MAC failed)."
$CTL "$CTL3" scenario healthy

step "5. Key inventory: every key opens on every unit with its recorded check digits (7E)"
ansible-playbook "$HERE/make_inventory.yml" $INV -e inventory_out="$WORK/keys.yml" >/dev/null
ansible-playbook flavioimbertdomingos.atalla.key_inventory_check $INV -e atalla_key_inventory="$WORK/keys.yml"
cat /tmp/atalla-key-inventory-report.md

ROT="$INV -e atalla_current_mfk_check=$MFK -e atalla_new_mfk_check=$NEW_MFK -e atalla_key_inventory=$WORK/keys.yml -e atalla_key_inventory_out=$WORK/keys-$NEW_MFK.yml"

step "6. MFK change, preflight: nobody has loaded the new MFK yet, so the playbook refuses"
must_fail ansible-playbook flavioimbertdomingos.atalla.mfk_rotation $ROT -t preflight
refused "preflight stopped: no unit has the new MFK pending yet, so nothing was touched."

step "7. The security administrators load the new MFK as pending on every unit (SCA, dual control)"
for c in "$CTL1" "$CTL2" "$CTL3"; do $CTL "$c" load-pmfk; done

step "8. Dry run (--check): preflight, translate verified with 7E, promote reported, nothing changes"
ansible-playbook flavioimbertdomingos.atalla.mfk_rotation $ROT --check

step "9. Real run without the confirmation: keys translated with 9E, then it stops before 9F"
must_fail ansible-playbook flavioimbertdomingos.atalla.mfk_rotation $ROT
refused "every key was translated with 9E and verified, then the play stopped before 9F: no atalla_confirm_promote=YES."
head -4 "$WORK/keys-$NEW_MFK.yml"

step "10. Real run with atalla_confirm_promote=YES: 9F one unit at a time, new keys proven on each"
ansible-playbook flavioimbertdomingos.atalla.mfk_rotation $ROT -e atalla_confirm_promote=YES
cat /tmp/atalla-mfk-change-report.md

step "11. After the change: fleet on the new MFK, new inventory reconciles, old one does not"
ansible-playbook flavioimbertdomingos.atalla.fleet_compare $INV -e atalla_expected_mfk_check=$NEW_MFK
ansible-playbook flavioimbertdomingos.atalla.key_inventory_check $INV -e atalla_key_inventory="$WORK/keys-$NEW_MFK.yml"
must_fail ansible-playbook flavioimbertdomingos.atalla.key_inventory_check $INV -e atalla_key_inventory="$WORK/keys.yml" >/dev/null
refused "the old inventory (under 08D7B4) no longer opens on any unit."

step "12. The probe's own test keys are keys too: they fail until re-provisioned under the new MFK"
set +e
$PROBE --host "$(host "$HSM1")" --port "$(port "$HSM1")" --state-file "$STATE" --expect-mfk-check $NEW_MFK; rc=$?
set -e
[ "$rc" -eq 1 ] || { echo "expected probe exit 1, got $rc"; exit 1; }
refused "the probe's old test keys fail under the new MFK. Re-provisioning them now."
rm -f "$STATE"
$PROBE --host "$(host "$HSM1")" --port "$(port "$HSM1")" --provision --state-file "$STATE" --expect-mfk-check $NEW_MFK
$PROBE --host "$(host "$HSM2")" --port "$(port "$HSM2")" --state-file "$STATE" --expect-mfk-check $NEW_MFK --generate --pin

if [ "${DEMO_RESET_AT_END:-1}" = 1 ]; then
  step "Done. Putting the mocks back on the original MFK so the dashboards go green again."
  for c in "$CTL1" "$CTL2" "$CTL3"; do $CTL "$c" reset; done
  rm -f "$STATE"
fi
printf '\n\033[1;32mAll 12 steps ran as expected.\033[0m\n'
