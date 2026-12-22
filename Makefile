PY ?= .venv/bin/python
SRC := src tests scripts

.PHONY: help install fmt lint types test test-postgres simulate eval check serve

help:  ## List targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

install:  ## Editable install with dev tools
	$(PY) -m pip install -e ".[dev]"

fmt:  ## Format and auto-fix
	$(PY) -m ruff format $(SRC)
	$(PY) -m ruff check --fix $(SRC)

lint:  ## Lint and format check
	$(PY) -m ruff format --check $(SRC)
	$(PY) -m ruff check $(SRC)

types:  ## Strict type check
	$(PY) -m mypy

test:  ## Run the test suite
	$(PY) -m pytest -q

test-postgres:  ## The service tests on an embedded PostgreSQL (pip install -e ".[postgres]")
	ENSEMBLE_TEST_POSTGRES=1 $(PY) -m pytest -q tests/server tests/robustness/test_upgrades.py

simulate:  ## Three simulated agents colliding and coordinating
	$(PY) scripts/simulate.py --speed 0.3

eval:  ## Merge prediction vs real git merges, and live-mode latency
	$(PY) scripts/eval_merge_prediction.py --scenarios 200 --require 0.95
	$(PY) scripts/eval_live.py --runs 30

check: lint types test  ## Everything CI runs

serve:  ## Local server on :8787
	$(PY) -m ensemble serve
