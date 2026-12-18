SHELL := bash

.ONESHELL:
.SHELLFLAGS := -eu -o pipefail -c

MAKEFLAGS += --no-print-directory

.PHONY: check clean compile-requirements image-build image-build-dev lint poetry-lock pre-commit shell test

DEV_IMAGE_NAME := gh-commit-action-dev
PIP_CACHE_VOLUME := gh-commit-action-pip
POETRY_IMAGE_NAME := gh-commit-action-poetry
PYTHON_IMAGE_NAME = $(shell grep -m1 '^FROM python:' Dockerfile | sed 's/^FROM //; s/ AS .*//')
RUNTIME_IMAGE_NAME := gh-commit-action
DOCKER_RUN_DEV = docker run --rm -v "$(CURDIR):/app" -w /app $(DEV_IMAGE_NAME)

check: pre-commit test

clean:
	@rm -rf .mypy_cache .pytest_cache .ruff_cache
	docker image rm -f $(DEV_IMAGE_NAME) $(POETRY_IMAGE_NAME) $(RUNTIME_IMAGE_NAME)
	docker volume rm -f $(PIP_CACHE_VOLUME)

compile-requirements:
	@args=(
		'--init'
		'--rm'
		'-v=$(CURDIR):/app'
		'-v=$(PIP_CACHE_VOLUME):/root/.cache/pip'
		'-w=/app'
		'$(PYTHON_IMAGE_NAME)'
		sh -c '
		set -e
		python -m pip install --root-user-action=ignore pip-tools
		for name in build pre-commit; do
			python -m piptools compile --allow-unsafe --generate-hashes --no-strip-extras \
				--output-file=requirements/$$name.txt requirements/$$name.in
		done
		'
	)
	docker run "$${args[@]}"

image-build:
	@docker build --target=runtime -t $(RUNTIME_IMAGE_NAME) .

image-build-dev:
	@docker build -q --target=dev -t $(DEV_IMAGE_NAME) . 1>/dev/null

lint: pre-commit

poetry-lock:
	@docker build -q --target=poetry -t $(POETRY_IMAGE_NAME) . 1>/dev/null
	docker run --rm -v "$(CURDIR):/app" -w /app $(POETRY_IMAGE_NAME) poetry lock

pre-commit:
	@pre-commit run --all-files --show-diff-on-failure

shell: image-build-dev
	@docker run --rm -it -v "$(CURDIR):/app" -w /app $(DEV_IMAGE_NAME) sh

test: image-build-dev
	@$(DOCKER_RUN_DEV) pytest
