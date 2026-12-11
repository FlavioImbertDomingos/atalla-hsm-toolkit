# atalla-exporter

The Prometheus exporter part of the Atalla toolkit. See the repository README for the whole
picture and `docs/METRICS.md` for every metric.

```bash
pip install .
ATALLA_HOST=10.30.40.11 ATALLA_EXPECT_MFK_CHECK=08D7B4 atalla-exporter   # one HSM
ATALLA_EXPORTER_CONFIG=atalla-exporter.yml atalla-exporter               # a fleet
curl -s localhost:9742/metrics | grep ^atalla_
```
