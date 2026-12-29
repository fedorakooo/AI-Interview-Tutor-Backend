.DEFAULT_GOAL := help
SHELL := /bin/bash

# Let Poetry select a separate environment in each project.
unexport VIRTUAL_ENV

apps := platform-core interview-runtime cv-analysis-worker ai-processing-worker notification-worker
libs := contracts ai-providers jwt-handler
services := $(apps) $(libs)

dir.platform-core := apps/platform-core
dir.interview-runtime := apps/interview-runtime
dir.cv-analysis-worker := workers/cv-analysis
dir.ai-processing-worker := workers/ai-processing
dir.notification-worker := workers/notification
dir.contracts := libs/contracts
dir.ai-providers := libs/ai_providers
dir.jwt-handler := libs/jwt_handler

db.platform-core := platform_core_test
db.interview-runtime := interview_test
db.cv-analysis-worker := cv_analysis_test
db.ai-processing-worker := ai_processing_test
db.notification-worker := notification_test

ifneq ($(origin SERVICE),undefined)
ifneq ($(words $(SERVICE)),1)
$(error Specify one SERVICE from $(services))
endif
ifeq ($(filter $(services),$(SERVICE)),)
$(error Unknown SERVICE. Choose from $(services))
endif
endif

selected := $(if $(SERVICE),$(SERVICE),$(services))
scope := $(if $(SERVICE),$(dir.$(SERVICE)),apps libs workers scripts tests)

.PHONY: help env setup dev lint format format-check typecheck architecture conventions ops check-fast check
.PHONY: test test-unit test-integration test-e2e

help:
	@echo 'make TARGET [SERVICE=name]   Requires Python 3.12 and Poetry'
	@awk '/^[a-z0-9-]+:.*## / {sub(/:/,"",$$1); printf "  %-18s %s\n", $$1, substr($$0,index($$0,"## ")+3)}' Makefile
	@echo 'Services: $(services)'

env: ## Write .env with new keys and passwords. PROVIDER=openai|openrouter|google selects the models
	bash scripts/create_env.sh $(or $(PROVIDER),openai)

setup: ## Install root tools and selected component dependencies
	@command -v poetry >/dev/null || { echo 'Install Poetry 2 before running make setup.' >&2; exit 1; }
	poetry install --no-interaction
	@set -e; for dir in $(foreach s,$(selected),$(dir.$(s))); do \
		echo "Installing $$dir"; (cd "$$dir" && poetry install --no-interaction); \
	done

dev: ## Start the direct-access backend using Docker Compose
	docker compose -f docker-compose.yaml -f docker-compose.dev-direct.yaml up --build -d \
		interview-service platform-core analyze-service ai-processing-service notification-service

lint: ## Check Python with Ruff without applying fixes
	poetry run ruff check --no-fix --extend-exclude .venv $(scope)

format: ## Apply Black to Python files
	poetry run black $(scope)

format-check: ## Check formatting without applying fixes
	poetry run black --check $(scope)

typecheck: ## Run the same repository-wide mypy hooks as CI
	poetry run pre-commit run mypy --all-files

architecture: ## Verify repository-wide architecture rules
	poetry run pytest tests/architecture -q

conventions: ## Verify repository-wide code conventions
	poetry run pytest tests/conventions -q

ops: ## Run operational script tests
	poetry run pytest tests/ops -q

check-fast: lint format-check architecture conventions ## Check lint, formatting, architecture and conventions

check: check-fast ops typecheck test-unit ## Run static checks and unit tests

test: test-unit ## Alias for test-unit

test-unit: ## Run unit tests for selected components
	@set -e; \
	PUBLIC_KEY="$$(cat tests/fixtures/dev_rsa_public.pem)"; \
	PRIVATE_KEY="$$(cat tests/fixtures/dev_rsa_private.pem)"; export PUBLIC_KEY PRIVATE_KEY; \
	for dir in $(foreach s,$(selected),$(dir.$(s))); do \
		echo "Unit tests: $$dir"; \
		case "$$dir" in libs/*) suite=tests ;; *) suite=tests/unit_tests ;; esac; \
		(cd "$$dir" && poetry run pytest "$$suite" -q); \
	done

test-integration: ## Run against local CI services (resets *_test databases)
	$(if $(filter $(libs),$(SERVICE)),$(error No integration suite for $(SERVICE)))
	@set -e; \
	PUBLIC_KEY="$$(cat tests/fixtures/dev_rsa_public.pem)"; \
	PRIVATE_KEY="$$(cat tests/fixtures/dev_rsa_private.pem)"; export PUBLIC_KEY PRIVATE_KEY; \
	export POSTGRES_HOST=localhost POSTGRES_PORT=5432 POSTGRES_USER=postgres POSTGRES_PASSWORD=postgres; \
	export REDIS_HOST=localhost REDIS_PORT=6379 REDIS_PASSWORD="" REDIS_USER=default REDIS_USER_PASSWORD=""; \
	export RABBITMQ_HOST=localhost RABBITMQ_PORT=5672 RABBITMQ_USER=guest RABBITMQ_PASSWORD=guest; \
	export S3_ENDPOINT_URL=http://localhost:4566 S3_ACCESS_KEY=test S3_SECRET_ACCESS_KEY=test; \
	for pair in $(foreach s,$(filter $(apps),$(selected)),$(dir.$(s)):$(db.$(s))); do \
		dir=$${pair%:*}; export POSTGRES_NAME=$${pair#*:}; \
		echo "Integration tests: $$dir ($$POSTGRES_NAME)"; \
		(cd "$$dir" && poetry run pytest tests/integration_tests -q); \
	done

test-e2e: ## Run the disposable Docker Compose end-to-end stack
	bash scripts/run_e2e.sh
