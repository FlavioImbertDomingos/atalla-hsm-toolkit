# flavioimbertdomingos.atalla

Ansible for Utimaco Atalla payment HSMs, over the host command port. Part of
[atalla-hsm-toolkit](https://github.com/FlavioImbertDomingos/atalla-hsm-toolkit), which also has the synthetic
probe, the Prometheus exporter and a mock HSM to run all of it without hardware.

## Modules

| Module | Commands | Changes anything? |
| --- | --- | --- |
| `atalla_facts` | `00`, `9A ID`, `9A KEY`, `9A CRYPTO` | no |
| `atalla_key_check` | `7E` per key | no |
| `atalla_mfk_translate` | `9A KEY`, `9E` per key | no change on the HSM; returns new key material, optional 0600 file |
| `atalla_mfk_promote` | `9A KEY`, `9F` | yes, guarded: `confirm: true`, pending MFK must match the ceremony record; idempotent |
| `atalla_command` | any (refuses `9F`) | whatever `changed` says |

All modules take the same connection options (`host`, `port` 7000, `tls`, `validate_certs`, `ca_path`,
`client_cert`, `client_key`, `timeout`), run on the controller, and are in the action group
`flavioimbertdomingos.atalla.atalla` for `module_defaults`.

## Playbooks

| Playbook | What it does |
| --- | --- |
| `facts` | identity and MFK state of every unit in `atalla_fleet` |
| `fleet_compare` | every unit against a reference unit and the MFK ceremony record; Markdown and JSON report; fails on any difference |
| `key_inventory_check` | every key in a YAML inventory, on every unit; Markdown matrix report; fails on any key that does not reconcile |
| `mfk_rotation` | preflight, translate (`9E`), promote (`9F`, one unit at a time, needs `atalla_confirm_promote=YES`), verify. See `docs/MFK-CHANGE.md` in the repository |
| `probes` | role `atalla_probe` on `atalla_probe_hosts` |
| `exporter` | role `atalla_exporter` on `atalla_exporter_hosts` |

Inventory: each HSM is an inventory host. Set `atalla_host` (default: the inventory name), and where needed
`atalla_port`, `atalla_tls`, `atalla_validate_certs`, `atalla_ca_path`, `atalla_client_cert`,
`atalla_client_key`.

```yaml
auth_prod:
  hosts:
    phx-hsm-01: {atalla_host: 10.30.40.11}
    phx-hsm-02: {atalla_host: 10.30.40.12}
    dal-hsm-01: {atalla_host: 10.60.40.11}
  vars:
    atalla_tls: true
    atalla_ca_path: /etc/pki/hsm-ca.pem
```

```bash
ansible-playbook flavioimbertdomingos.atalla.fleet_compare -i inventory.yml -e atalla_fleet=auth_prod -e atalla_expected_mfk_check=08D7B4
ansible-playbook flavioimbertdomingos.atalla.key_inventory_check -i inventory.yml -e atalla_fleet=auth_prod -e atalla_key_inventory=/secure/keys.yml
```

## Roles

`atalla_probe` copies `probe_atalla.py` to the auth hosts, provisions its test keys once per state file
(refusing on a unit with the wrong MFK), runs it once per HSM, fails the play if any HSM fails, and installs
an `atalla-probe@<name>.timer` per HSM. Variables are in `roles/atalla_probe/defaults/main.yml`.

`atalla_exporter` installs atalla-exporter into a virtualenv, writes its config from `atalla_exporter_hsms`,
runs it as a hardened systemd service and checks that every configured HSM reports `atalla_up 1`.

## Before using it on a real HSM

The command field layouts follow the toolkit's mock. Check them against the Atalla command reference for your
software version first (`docs/REAL-HSM.md` in the repository). Not affiliated with Utimaco.

## License

GPL-3.0-or-later.
