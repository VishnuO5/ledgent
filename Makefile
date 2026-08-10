.PHONY: help install lint format typecheck security test test-integration \
        test-all coverage docker-build docker-run compose-up compose-down \
        run run-billing run-notification run-worker ci clean

help:
	@echo "ledgent — common tasks (mirrors .github/workflows/ci.yml)"
	@echo ""
	@echo "  make install          Install dev dependencies into current venv"
	@echo "  make lint             ruff check"
	@echo "  make format           ruff format (rewrites files)"
	@echo "  make typecheck        mypy"
	@echo "  make security         bandit + pip-audit"
	@echo "  make test             fast tier: unit/contract/adversarial/concurrency"
	@echo "  make test-integration real subprocess tier (needs redis-server on PATH)"
	@echo "  make test-all         both tiers"
	@echo "  make coverage         pytest with coverage report"
	@echo "  make docker-build     build all three images locally"
	@echo "  make compose-up       local postgres + redis via docker compose"
	@echo "  make run              uvicorn app.main:app --reload"
	@echo "  make run-billing      uvicorn billing_service.main:app --reload"
	@echo "  make run-notification uvicorn notification_service.main:app --reload"
	@echo "  make run-worker       arq app.queue.worker_settings.WorkerSettings"
	@echo "  make ci               run every CI gate locally, in CI order"

install:
	pip install -r requirements-dev.txt

lint:
	ruff check .

format:
	ruff format .

typecheck:
	mypy

security:
	bandit -q -r app billing_service notification_service scripts
	pip-audit -r requirements.txt

test:
	pytest -v

test-integration:
	pytest -m integration tests/integration -v

test-all: test test-integration

coverage:
	pytest --cov=app --cov=billing_service --cov=notification_service --cov-report=term-missing

docker-build:
	docker build -f docker/Dockerfile -t ledgent:local .
	docker build -f docker/Dockerfile.billing -t ledgent-billing:local .
	docker build -f docker/Dockerfile.notification -t ledgent-notification:local .

docker-run:
	docker run --rm -p 8000:8000 --env-file .env ledgent:local

compose-up:
	docker compose -f docker/docker-compose.yml up -d

compose-down:
	docker compose -f docker/docker-compose.yml down

run:
	uvicorn app.main:app --reload --port 8000

run-billing:
	uvicorn billing_service.main:app --reload --port 8001

run-notification:
	uvicorn notification_service.main:app --reload --port 8002

run-worker:
	arq app.queue.worker_settings.WorkerSettings

# Full local reproduction of the GitHub Actions pipeline, same order,
# stopping at the first failure — exactly what CI does with `needs:`.
ci: lint
	ruff format --check .
	$(MAKE) typecheck
	$(MAKE) security
	$(MAKE) test
	$(MAKE) test-integration
	$(MAKE) docker-build
	@echo "All CI gates passed locally."

clean:
	find . -type d -name __pycache__ -not -path "./.venv/*" -exec rm -rf {} +
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage coverage.xml htmlcov
