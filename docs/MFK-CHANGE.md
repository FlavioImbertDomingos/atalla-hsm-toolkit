# Changing the MFK with the mfk_rotation playbook

The Atalla has a slot for the next master key. A change is three moves: load the new MFK as the pending MFK,
translate every stored key from the current MFK to the pending one (`9E`), then promote the pending MFK to
current (`9F`). The first move is a key ceremony and stays with people. The playbook does the second and third
and checks the ceremony records at every step.

## Before the window

1. Change ticket approved, window agreed with the application owners.
2. Key inventory exported from the key database as YAML: `name`, `akb`, `check_digits`, plus anything you
   track. Run `key_inventory_check` against the fleet. Do not start a change with keys that already fail.
3. The probe's test keys and any monitoring `test_akb` are in the inventory, or someone owns re-provisioning
   them after the change.
4. New MFK generated under dual control, components held by named custodians, check digits recorded.
5. The security administrators load the new MFK as pending on every unit from the SCA. Confirm with the
   `facts` playbook: every unit must show the same pending check digits. The exporter shows it too
   (`atalla_pmfk_info`), and `AtallaFleetPendingMfkDiverged` fires if they differ.

## The run

`mfk-change.yml`:

```yaml
atalla_fleet: auth_prod
atalla_current_mfk_check: 08D7B4
atalla_new_mfk_check: 422A26
atalla_key_inventory: /secure/keys.yml
atalla_key_inventory_out: /secure/keys-422A26.yml
atalla_pre_promote_tasks: /secure/drain.yml       # take the unit out of the switch pool
atalla_post_promote_tasks: /secure/undrain.yml    # put it back
```

```bash
ansible-playbook flavioimbertdomingos.atalla.mfk_rotation -i inventory.yml -e @mfk-change.yml --check
ansible-playbook flavioimbertdomingos.atalla.mfk_rotation -i inventory.yml -e @mfk-change.yml -t preflight,translate
# load keys-422A26.yml into the key database, or stage it for the applications
ansible-playbook flavioimbertdomingos.atalla.mfk_rotation -i inventory.yml -e @mfk-change.yml -e atalla_confirm_promote=YES
```

What each play checks before it acts:

| Play | Stops when |
| --- | --- |
| 1 preflight | a variable is missing; any unit is not on the current MFK with the new one pending (or already promoted); any key in the inventory does not open on a unit still to be promoted |
| 2 translate | the pending MFK's check digits differ from the new ceremony record; any key is rejected or comes back with check digits other than the inventory's. Nothing is written in that case |
| 3 promote | `atalla_confirm_promote` is not `YES`; the translated inventory is missing; the pending MFK does not match; after `9F` the unit does not report the new MFK, or a key in the translated inventory does not open on it |
| 4 verify | any unit is not on the new MFK or still has a pending MFK |

Every play sets `any_errors_fatal`, so one unit failing a check stops the change for all of them. Play 3 runs
with `serial: 1`: one unit is promoted and proven before the next is touched.

The playbook is safe to re-run. Units already on the new MFK pass preflight, translate skips them, and
`atalla_mfk_promote` reports `changed=false` for them. A second run after a complete change reports
`changed=0`.

## After

1. Run `fleet_compare` with `atalla_expected_mfk_check` set to the new value, and `key_inventory_check` with
   the new inventory. Attach both reports and `/tmp/atalla-mfk-change-report.md` to the ticket.
2. Update `expect_mfk_check` in the exporter config and the probe targets, and re-provision the probe's test
   keys if they were not in the inventory. Until then `AtallaMfkMismatch` and the probe alerts fire.
3. Have the Backup Operator card set updated to hold the new MFK.

## What can go wrong, and what the playbook does

A unit was missed by the security administrators: preflight fails on it and nothing happens anywhere.

A unit got a different pending MFK: preflight fails, because its pending check digits differ from the
ceremony record.

A stored key was already damaged: preflight fails it on every unit, and translate would refuse it too.

The run dies halfway through play 3: re-run with the same variables. Promoted units are recognised and
skipped, the rest continue.

An application still sends an old AKB to a promoted unit: the HSM rejects it with a MAC failure. This is why
units are drained before `9F`, and why the new inventory has to reach the key database before they return.
