VENV ?= .venv
PY   := $(VENV)/bin/python
BIN  := $(VENV)/bin

.PHONY: help install lint fmt type test cov check demo demo-watch eval scorecard clean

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

DEMO_REPO ?= /tmp/relic-demo-repo
DEMO_FILES := billing.py readings.py textutil.py

demo-watch: ## Unattended run on a throwaway repo, built from files that ship here
	@rm -rf $(DEMO_REPO)
	@mkdir -p $(DEMO_REPO)
	@cd $(DEMO_REPO) && git init -q -b main . \
	  && git config user.email demo@example.com && git config user.name Demo
	@cd evals/corpus && cp $(DEMO_FILES) $(DEMO_REPO)/
	@cd $(DEMO_REPO) && git add . && git commit -qm "three modules worth looking at"
	$(PY) -m relic watch $(DEMO_REPO) --provider mock --max-files 3
	@echo ""
	@echo "$$ git branch --list"
	@git -C $(DEMO_REPO) branch --list
	@echo "$$ git status --short"
	@git -C $(DEMO_REPO) status --short

eval: ## Score every enabled provider over the corpus
	$(PY) -m relic eval

scorecard: ## Print the latest provider scorecard
	$(PY) -m relic scorecard

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
