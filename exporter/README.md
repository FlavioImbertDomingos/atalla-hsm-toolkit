# atalla-exporter

The Prometheus exporter part of the Atalla toolkit. See the repository README for the whole
picture and `docs/MONITORING.md` for every metric.

```bash
pip install .
ATALLA_HOST=10.30.40.11 ATALLA_EXPECT_MFK_CHECK=08D7B4 atalla-exporter   # one HSM
ATALLA_EXPORTER_CONFIG=atalla-exporter.yml atalla-exporter               # a fleet
curl -s localhost:9742/metrics | grep ^atalla_
```

## Masking MFK check digits

By default `atalla_mfk_info`, `atalla_pmfk_info` and the `expected` label of
`atalla_mfk_check_match` carry the check digits as they are. Check digits are made to be shared
(ceremony forms, key exchange letters), but some sites keep them out of monitoring. For those:

```yaml
exporter:
  check_digits: masked
  check_digits_key_file: /config/check-digits.key   # 16+ random bytes: openssl rand -hex 32
```

Labels then hold `h:` and the first 12 hex digits of an HMAC-SHA256 of the check digits under that
key. Equal check digits give equal labels, so `AtallaFleetMfkDiverged` and the dashboard's fleet
views work the same way. The comparison with the ceremony record still uses the real values. A
plain unkeyed hash would not hide anything, because six hex digits are only 16.7 million values.
Keep the key in the secret store: anyone with it can test a guess against a label. The same can be
set with `ATALLA_CHECK_DIGITS=masked` and `ATALLA_CHECK_DIGITS_KEY_FILE`, or with the role's
`atalla_exporter_check_digits` and `atalla_exporter_check_digits_key`.
