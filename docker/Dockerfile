# syntax=docker/dockerfile:1.7
# Builder and runtime share one Python base digest (docker/Dockerfile.wheels; tests/test_private_wheels.py).
ARG PYTHON_IMAGE=python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f

# The tested gillbates-* wheels arrive as the named context `wheels` (ci.yml job `wheels`, or
# ./wheel-artifact/wheels locally); this empty stage only keeps the file parseable.
FROM scratch AS wheels

# uv only exports the locked public requirements here; it never reaches the runtime stage.
FROM ${UV_IMAGE} AS uv
FROM ${PYTHON_IMAGE} AS requirements
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
COPY --from=uv /uv /usr/local/bin/uv
RUN --mount=type=bind,source=pyproject.toml,target=/src/pyproject.toml \
    --mount=type=bind,source=uv.lock,target=/src/uv.lock \
    cd /src \
    && uv export --frozen --no-dev --no-emit-project --no-annotate --no-header | { grep -v '^gillbates-' || true; } > /requirements.txt \
    && test -s /requirements.txt

FROM ${PYTHON_IMAGE} AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Debian's apt post-invoke hook deletes downloaded .deb files after every install,
# which would empty the BuildKit apt cache mounts before they pay off.
RUN rm -f /etc/apt/apt.conf.d/docker-clean \
    && echo 'Binary::apt::APT::Keep-Downloaded-Packages "true";' > /etc/apt/apt.conf.d/keep-cache

# A cached layer can hide new Debian fixes; Trivy gates fixable findings.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get upgrade -y

FROM base AS builder

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

WORKDIR /build

# Create isolated virtual environment, so it can be copied into the runtime
# stage as one self-contained directory.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Public dependencies install from the hashed uv.lock export (wheels only, so no compiler is
# needed); the gillbates-* wheels come from the `wheels` context, selected by uv.lock.
RUN --mount=type=bind,from=wheels,target=/tmp/libs-wheels \
    --mount=type=bind,from=requirements,source=/requirements.txt,target=/tmp/requirements.txt \
    --mount=type=bind,source=tools/private_wheels.py,target=/tmp/private_wheels.py \
    --mount=type=bind,source=uv.lock,target=/tmp/uv.lock \
    python -m pip install --require-hashes --only-binary :all: --no-deps -r /tmp/requirements.txt \
    && python /tmp/private_wheels.py --lock /tmp/uv.lock wheels /tmp/libs-wheels > /tmp/wheel-paths \
    && python -m pip install --no-deps $(cat /tmp/wheel-paths) \
    && rm -f /tmp/wheel-paths \
    && python -m pip check \
    && find /opt/venv -type d -name __pycache__ -path '*/gillbates_*' -prune -exec rm -rf {} + \
    && python -m pip uninstall -y --root-user-action=ignore pip

FROM base AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PORT=8000

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update \
    && apt-get upgrade -y \
    && apt-get install --no-install-recommends -y acl ca-certificates gosu

RUN groupadd --system --gid 1000 app \
    && useradd --system --uid 1000 --gid app --home /app --shell /usr/sbin/nologin app

WORKDIR /app

# Copy the checked, pre-compiled virtual environment from builder. pip was
# removed in the builder, so it does not add a redundant runtime layer.
COPY --from=builder /opt/venv /opt/venv

# The runtime stage starts from `base`, so /usr/local still carries pip; strip it too, because
# scanners read its vendored bom.cdx.json as application dependencies.
RUN /usr/local/bin/python3 -m pip uninstall -y --root-user-action=ignore pip

# Code stays root-owned and not writable by the app user (only /app/data is). Modes are
# normalized because Git keeps only the exec bit; COPY --chmod=0644 on a tree drops traversal.
COPY app ./app
COPY run.py ./run.py
COPY pyproject.toml ./pyproject.toml
COPY --chmod=0755 docker/entrypoint.sh /usr/local/bin/entrypoint.sh

RUN find app -type d -exec chmod 0755 {} + \
    && find app -type f -exec chmod 0644 {} + \
    && chmod 0644 run.py pyproject.toml \
    && python -m compileall -q app run.py \
    && install -d -o app -g app -m 0700 /app/data

# Copied late to keep the application layer cached; CHANGELOG.md is a runtime asset
# (the About page reads it from /app), so the image must carry it.
COPY --chmod=0644 BUILD_INFO ./BUILD_INFO
COPY --chmod=0644 CHANGELOG.md ./CHANGELOG.md

# NOTE: No USER directive here - entrypoint runs as root to fix
# volume permissions, then drops to app user before exec.

# Build metadata last: these values change on every build, so anything after them
# would lose its layer cache.
ARG APP_VERSION=dev
ARG GIT_SHA=unknown
ARG BUILD_DATE=unknown

ENV GIT_SHA="$GIT_SHA" \
    BUILD_DATE="$BUILD_DATE"

LABEL org.opencontainers.image.version=$APP_VERSION \
      org.opencontainers.image.revision=$GIT_SHA \
      org.opencontainers.image.created=$BUILD_DATE

EXPOSE 8000

# Runs as the uid the main process drops to; -I strips PYTHONPATH, user-site and the CWD
# from sys.path. The check does not follow redirects and requires 200.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD gosu 1000:1000 python -I -c "\
import http.client as h, os, sys; \
port = os.environ.get('PORT', '8000'); \
connection = h.HTTPConnection('127.0.0.1', int(port), timeout=3); \
connection.request('GET', '/api/v1/health'); \
response = connection.getresponse(); \
sys.exit(0 if response.status == 200 else 1)"

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]

CMD ["python", "run.py"]
