# Pointing the toolkit at a real Atalla

Roll out in this order, each step on its own change: the exporter (read-only), the probe, the fleet and key
inventory checks, and only then the MFK change tooling.

## 1. Network and TLS

The tools need TCP to the host port (7000) and, for the exporter, the status port (7001). Ask for TLS on the
host port (set from the SCA) and use it: `tls: true` and `ca_cert` in the exporter, `--tls --cafile` on the
probe, `atalla_tls` and `atalla_ca_path` in the Ansible inventory. If the HSM requires mutual TLS, give the
monitoring host its own client certificate instead of reusing an application's.

## 2. Commands to enable in the security policy

Ask the security administrators to enable, for the monitoring client only:

| Component | Commands |
| --- | --- |
| exporter | `00`, `9A` (`ID`, `KEY`, and `CRYPTO` for the self test), `7E` if you configure a test key |
| probe | `00`, `9A KEY`, `7E`, `10` for `--generate`, `31` for `--pin` |
| fleet and inventory playbooks | `00`, `9A ID`, `9A KEY`, `7E` |
| MFK change | `9E`, `9F`, from the automation host only, during the window |

A command that is not enabled returns an error reply. The exporter counts it in
`atalla_command_errors_total`; the probe reports the failed step with the code.

## 3. Check the field layouts

Every layout the toolkit assumes is in [PROTOCOL.md](PROTOCOL.md). Before trusting a result, send each command
once by hand and compare the reply with the command reference for your software version:

```bash
ansible localhost -m flavioimbertdomingos.atalla.atalla_command -a "host=10.30.40.11 command=9A fields=KEY"
```

Then adapt, in one place per component: `COMMANDS` in `probe/probe_atalla.py`, `scrape_one()` in
`exporter/atalla_exporter/collector.py`, the helpers in `plugins/module_utils/atalla.py`. The PIN translation
(`31`) has a method field and more parameters on a real unit.

## 4. Test keys

Generate the probe's test keys in the test environment first. On production, provision them once per fleet
with `--expect-mfk-check` (the probe refuses to provision on a unit with another MFK) and record them in the
key inventory like any other key, with "monitoring" as the owner. They are working keys with no use outside
the probe: a data key for `--generate` and two PIN keys for `--pin`.

## 5. MFK change tooling

Run the whole `mfk_rotation` playbook in the test environment with a real pending MFK, including an
interrupted run and a re-run, and read [MFK-CHANGE.md](MFK-CHANGE.md). Check whether your security policy
allows `9F` from the host port at all. If `9F` is SCA-only on your units, stop after play 2, promote from the
SCA, then run play 4 with `-t verify`.
