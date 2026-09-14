VENV ?= .venv
PY   := $(VENV)/bin/python
BIN  := $(VENV)/bin

.PHONY: help install lint fmt type test cov check demo eval scorecard clean

help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install: ## Create the venv and install relic with dev extras
	python3 -m venv $(VENV)
	$(PY) -m pip install -U pip
	$(PY) -m pip install -e ".[dev]"

lint: ## Static lint, including the formatting gate CI runs
	$(BIN)/ruff check src tests
	$(BIN)/ruff format --check src tests

fmt: ## Apply formatting and import order
	$(BIN)/ruff format src tests
	$(BIN)/ruff check --fix src tests

type: ## Strict type check, over the source and the tests
	$(BIN)/mypy --strict src tests

test: ## Unit tests
	$(BIN)/pytest

cov: ## Unit tests with coverage gate
	$(BIN)/pytest --cov --cov-report=term-missing --cov-fail-under=80

check: lint type cov ## Everything CI runs

demo: ## Refactor the bundled legacy file with the offline mock provider
	$(PY) -m relic refactor legacy_demo.py --provider mock --dry-run

eval: ## Score every enabled provider over the corpus
	$(PY) -m relic eval

scorecard: ## Print the latest provider scorecard
	$(PY) -m relic scorecard

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
