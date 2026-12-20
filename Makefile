# SysTrail - developer Makefile (GNU make).
#
# Run `make` or `make help` for the list of targets. Every target works from the source tree;
# nothing is installed outside it except by `make install` (which delegates to install.sh).
#
# SPDX-License-Identifier: MIT

SHELL        := bash
.SHELLFLAGS  := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS    += --no-builtin-rules --warn-undefined-variables

PYTHON_SYS   ?= python3
VENV         ?= .venv
PYTHON       := $(VENV)/bin/python
STAMP        := $(VENV)/.systrail-stamp
ARGS         ?=
PYTEST_ARGS  ?= -q
DOCS_ARGS    ?=
SHELL_SCRIPTS := install.sh uninstall.sh $(wildcard scripts/lib/*.sh) $(wildcard scripts/*.sh)
VERSION      := $(shell sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)

.PHONY: help venv test coverage lint lint-python lint-shell run dashboard docs install \
        uninstall dry-run dist clean distclean check

help: ## Show this help
	@printf 'SysTrail %s - make targets\n\n' "$(VERSION)"
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "} {printf "  %-12s %s\n", $$1, $$2}'
	@printf '\nVariables: PYTHON_SYS=%s VENV=%s ARGS="%s" PYTEST_ARGS="%s"\n' \
		"$(PYTHON_SYS)" "$(VENV)" "$(ARGS)" "$(PYTEST_ARGS)"
	@printf 'Examples: make test PYTEST_ARGS="-k wizard -vv"   make install ARGS="--yes --no-voices"\n'

# The virtual environment sees the system packages (Qt bindings come from the distribution);
# the project itself is used from the source tree through PYTHONPATH, so no build step and no
# network access are needed when pytest is already available.
$(STAMP): pyproject.toml
	@if [ ! -x "$(PYTHON)" ]; then $(PYTHON_SYS) -m venv --system-site-packages $(VENV); fi
	@$(PYTHON) -c 'import pytest' 2>/dev/null \
		|| $(PYTHON) -m pip install --disable-pip-version-check --quiet "pytest>=7" "pytest-cov>=4"
	@touch $@

venv: $(STAMP) ## Create the development virtual environment (.venv, system site packages)

test: $(STAMP) ## Run the unit tests (PYTEST_ARGS to pass options)
	QT_QPA_PLATFORM=offscreen PYTHONPATH=$(CURDIR) $(PYTHON) -m pytest $(PYTEST_ARGS)

coverage: $(STAMP) ## Run the tests with a coverage report (htmlcov/)
	QT_QPA_PLATFORM=offscreen PYTHONPATH=$(CURDIR) $(PYTHON) -m pytest $(PYTEST_ARGS) --cov=systrail \
		--cov-report=term-missing --cov-report=html

lint: lint-python lint-shell ## Static checks: compileall, pyflakes (if present), bash -n, shellcheck (if present)

lint-python: $(STAMP)
	$(PYTHON) -m compileall -q systrail tests tools
	@if $(PYTHON) -c 'import pyflakes' 2>/dev/null; then \
		echo "pyflakes systrail tests tools"; $(PYTHON) -m pyflakes systrail tests tools; \
	else echo "pyflakes not installed: skipped"; fi

lint-shell:
	@for f in $(SHELL_SCRIPTS); do bash -n "$$f" || exit 1; done; echo "bash -n: OK"
	@if command -v shellcheck >/dev/null; then \
		shellcheck -x $(SHELL_SCRIPTS) && echo "shellcheck: OK"; \
	else echo "shellcheck not installed: skipped"; fi

check: lint test ## lint + test

run: $(STAMP) ## Start the tray from the source tree
	PYTHONPATH=$(CURDIR) $(PYTHON) -m systrail run $(ARGS)

dashboard: $(STAMP) ## Open the dashboard from the source tree
	PYTHONPATH=$(CURDIR) $(PYTHON) -m systrail dashboard $(ARGS)

docs: ## Build docs/SysTrail-Architecture.pdf (tools/md2pdf.py, needs pandoc + Chrome or WeasyPrint)
	$(PYTHON_SYS) tools/md2pdf.py $(DOCS_ARGS)

install: ## Install for the current user with install.sh (ARGS="--yes --no-voices" ...)
	./install.sh $(ARGS)

dry-run: ## Show what install.sh would do, without changing anything
	./install.sh --dry-run --yes $(ARGS)

uninstall: ## Uninstall with uninstall.sh (ARGS="--purge" ...)
	./uninstall.sh $(ARGS)

dist: ## Build the sdist and wheel into dist/ (python -m build, else setuptools)
	@if $(PYTHON_SYS) -c 'import build' 2>/dev/null; then \
		$(PYTHON_SYS) -m build --outdir dist .; \
	else \
		echo "python -m build not available: building the wheel with pip"; \
		$(PYTHON_SYS) -m pip wheel --no-deps --no-build-isolation -w dist . ; \
	fi

clean: ## Remove build artifacts and caches (keeps .venv)
	rm -rf build dist htmlcov .coverage .pytest_cache *.egg-info
	find . -name __pycache__ -type d -not -path './$(VENV)/*' -prune -exec rm -rf {} +

distclean: clean ## clean + remove the virtual environment
	rm -rf $(VENV)
