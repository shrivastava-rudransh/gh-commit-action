SHELL := bash

.ONESHELL:
.SHELLFLAGS := -eu -o pipefail -c

MAKEFLAGS += --no-print-directory

.PHONY: check clean image-dev image-runtime lint lock lock-requirements shell test

DEV_IMAGE := gh-commit-action-dev
PIP_CACHE_VOLUME := gh-commit-action-pip
POETRY_IMAGE := gh-commit-action-poetry
RUNTIME_IMAGE := gh-commit-action
PYTHON_IMAGE = $(shell grep -m1 '^FROM python:' Dockerfile | sed 's/^FROM //; s/ AS .*//')
DEV_RUN = docker run --rm -v "$(CURDIR):/app" -w /app $(DEV_IMAGE)

check: lint test

clean:
	@rm -rf .mypy_cache .pytest_cache .ruff_cache
	docker image rm -f $(DEV_IMAGE) $(POETRY_IMAGE) $(RUNTIME_IMAGE) >/dev/null 2>&1 || true
	docker volume rm -f $(PIP_CACHE_VOLUME) >/dev/null 2>&1 || true

image-dev:
	@docker build -q --target=dev -t $(DEV_IMAGE) . 1>/dev/null

image-runtime:
	@docker build --target=runtime -t $(RUNTIME_IMAGE) .

lint:
	@pre-commit run --all-files --show-diff-on-failure

lock:
	@docker build -q --target=poetry -t $(POETRY_IMAGE) . 1>/dev/null
	docker run --rm -v "$(CURDIR):/app" -w /app $(POETRY_IMAGE) poetry lock

lock-requirements:
	@args=(
		'--init'
		'--rm'
		'-v=$(CURDIR):/app'
		'-v=$(PIP_CACHE_VOLUME):/root/.cache/pip'
		'-w=/app'
		'$(PYTHON_IMAGE)'
		sh -c 'pip install --root-user-action=ignore pip-tools && for name in build pre-commit; do pip-compile --allow-unsafe --generate-hashes --no-strip-extras --output-file=requirements/$$name.txt requirements/$$name.in; done'
	)
	docker run "$${args[@]}"

shell: image-dev
	@docker run --rm -it -v "$(CURDIR):/app" -w /app $(DEV_IMAGE) sh

test: image-dev
	@$(DEV_RUN) pytest
