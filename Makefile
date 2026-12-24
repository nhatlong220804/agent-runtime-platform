# Local task runner for Linux/macOS. Windows users: .\task.ps1 <task>
PYTHON ?= python
TAG ?=

.PHONY: help setup lint test test-integration migrate run-api run-worker smoke \
	k8s-apply k8s-status k8s-delete rollback clean

help:
	@echo "setup lint test test-integration migrate run-api run-worker smoke k8s-apply k8s-status k8s-delete rollback clean"

setup:
	test -d .venv || $(PYTHON) -m venv .venv
	$(PYTHON) -m pip install -U pip
	$(PYTHON) -m pip install -e ".[dev]"

lint:
	$(PYTHON) -m ruff check src tests scripts

test:
	$(PYTHON) -m pytest -m "not integration"

test-integration:
	$(PYTHON) -m pytest -m integration

migrate:
	$(PYTHON) -m alembic upgrade head

run-api:
	$(PYTHON) -m uvicorn agent_platform.api.app:create_app --factory --host 0.0.0.0 --port 8000

run-worker:
	$(PYTHON) -m agent_platform.worker

smoke:
	$(PYTHON) scripts/smoke.py

k8s-apply:
	kubectl apply -k deploy/k8s

k8s-status:
	kubectl -n agent-platform get pods,jobs,svc,pvc

k8s-delete:
	kubectl delete -k deploy/k8s

rollback:
	@test -n "$(TAG)" || (echo "usage: make rollback TAG=<image-tag>"; exit 1)
	APP_TAG=$(TAG) docker compose up -d --no-build

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache
