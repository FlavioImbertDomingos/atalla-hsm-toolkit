.PHONY: help up down demo story test sanity lint rules dashboard mocks scenario clean
COLL=ansible_collections/flavioimbertdomingos/atalla

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

up: ## Monitoring stack with three mock HSMs (Grafana :3000, Prometheus :9090)
	docker compose up -d --build

demo: ## The Ansible story against the running stack
	docker compose run --rm demo

down: ## Stop everything
	docker compose down

story: ## The story without Docker (starts three local mocks)
	@pids=""; for i in 1 2 3; do MOCK_PORT=1700$$i MOCK_STATUS_PORT=0 MOCK_CONTROL_PORT=1708$$i MOCK_SERIAL=AT1K-00012$$i python3 mock-atalla/atalla_mock.py >/tmp/atalla-mock$$i.log 2>&1 & pids="$$pids $$!"; done; sleep 1; \
	HSM1=127.0.0.1:17001 HSM2=127.0.0.1:17002 HSM3=127.0.0.1:17003 \
	CTL1=http://127.0.0.1:17081 CTL2=http://127.0.0.1:17082 CTL3=http://127.0.0.1:17083 sh demo/run.sh; rc=$$?; \
	kill $$pids 2>/dev/null; exit $$rc

scenario: ## Break a mock in the stack: make scenario H=3 S=wrong-mfk
	python3 demo/mockctl.py http://localhost:708$(H) scenario $(S)

test: ## Probe, exporter, modules and playbooks against the mock
	python -m pytest -q tests

sanity: ## ansible-test sanity
	cd $(COLL) && ansible-test sanity --requirements --skip-test pylint

lint: ## ruff
	ruff check . && ruff format --check .

rules: ## promtool check + unit tests for the alert rules
	promtool check rules prometheus/alerts/atalla.rules.yml
	promtool test rules prometheus/alerts/atalla.rules.test.yml

dashboard: ## Regenerate the Grafana dashboard JSON
	python3 grafana/build_dashboard.py

clean: ## Stop and delete stored data
	docker compose down -v; find . -name __pycache__ -prune -exec rm -rf {} +; rm -rf $(COLL)/tests/output
