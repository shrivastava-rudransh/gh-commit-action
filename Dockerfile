FROM python:3.14.11-alpine3.25@sha256:16db4fe526246b79c545d570d7498eb99a7f35d34d5fce8704d8a071dfd3d30d AS base

ENV APK_CACHE_DIR="/root/.cache/apk" \
    APK_SYMLINK_DIR="/etc/apk/cache" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN mkdir -p ${APK_CACHE_DIR} && \
    ln -fns ${APK_CACHE_DIR} ${APK_SYMLINK_DIR}

RUN --mount=type=cache,target=${APK_CACHE_DIR} \
    apk add git && \
    git config --system --add safe.directory '*'

FROM base AS poetry

ENV PIP_CACHE_DIR="/root/.cache/pip" \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    POETRY_CACHE_DIR="/root/.cache/pypoetry" \
    POETRY_INSTALLER_ONLY_BINARY=:all: \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_CREATE=false

COPY --chmod=444 requirements/build.txt /tmp/
RUN --mount=type=cache,target=${PIP_CACHE_DIR} \
    pip install --only-binary :all: --require-hashes --requirement /tmp/build.txt

WORKDIR /app

FROM poetry AS dev

COPY pyproject.toml poetry.lock* ./
RUN --mount=type=cache,target=${POETRY_CACHE_DIR} \
    poetry install --only dev

FROM base AS runtime

ENV PYTHONPATH="/app"

COPY --chmod=555 src/gh_commit /app/gh_commit

ENTRYPOINT [ "python", "-m", "gh_commit" ]
