# Contributing

The most useful contribution is a redacted reply from a real Atalla for any command in
[docs/PROTOCOL.md](docs/PROTOCOL.md), with the software version, so the assumed layouts can be confirmed or
fixed. Never include AKBs from a production key database, clear keys or PIN blocks.

Before a pull request:

```bash
make lint test sanity rules
python3 grafana/build_dashboard.py      # if you changed the dashboard
```

The probe exists twice, in `probe/` and in `roles/atalla_probe/files/`. Edit the one in `probe/` and copy it;
CI fails when they differ.

Prose in the docs: plain sentences, sentence-case headings, no marketing words.
