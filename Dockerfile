# syntax=docker/dockerfile:1.7

ARG TARGETPLATFORM=linux/amd64
ARG PYTHON_IMAGE=docker.io/library/python:3.14.10-alpine3.23@sha256:373c4d777c20616b78ca24018e710e3fc8c97eac8d4584ef92a57006303e9936
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.12@sha256:9a080616fc96583cc7014041433121eec66b0e00d255a25b4d9ba81397716fbb

FROM --platform=$TARGETPLATFORM ${UV_IMAGE} AS uv

FROM --platform=$TARGETPLATFORM ${PYTHON_IMAGE} AS wheel-builder
COPY --from=uv /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /build
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY database ./database
RUN --mount=type=cache,target=/root/.cache/uv \
    uv build --wheel --no-sources --out-dir /dist && \
    uv pip install --python /app/.venv/bin/python --no-deps /dist/*.whl

FROM --platform=$TARGETPLATFORM ${PYTHON_IMAGE} AS watcher

ARG VCS_REF=unknown
LABEL org.opencontainers.image.title="Minos watcher" \
      org.opencontainers.image.description="Minos source watcher and scheduler" \
      org.opencontainers.image.licenses="MIT OR Apache-2.0" \
      org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.source="https://github.com/krzysztofbury/minos-health"

ENV HOME=/nonexistent \
    PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY --from=wheel-builder /app/.venv /app/.venv

# CVE-2026-140044 (busybox/ssl_client), CVE-2026-107494/CVE-2026-124709
# (OpenSSL) and CVE-2026-119373/119374/119379/119586/154739/154740
# (sqlite-libs): pin the fixed Alpine 3.23 packages until upstream
# python:3.14-alpine refreshes, then drop this upgrade.
RUN apk add --no-cache \
      "busybox=1.37.0-r34" "busybox-binsh=1.37.0-r34" \
      "libcrypto3=3.5.10-r0" "libssl3=3.5.10-r0" \
      "sqlite-libs=3.54.1-r2" "ssl_client=1.37.0-r34" && \
    addgroup -S -g 10001 minos-watcher && \
    adduser -S -D -H -u 10001 -G minos-watcher -h /nonexistent \
      -s /sbin/nologin minos-watcher && \
    mkdir -p \
      /var/lib/minos/control \
      /var/lib/minos/archive \
      /var/lib/minos/public \
      /var/lib/minos/staging && \
    chown 10001:10001 \
      /var/lib/minos/control \
      /var/lib/minos/archive \
      /var/lib/minos/public \
      /var/lib/minos/staging && \
    chmod 0700 \
      /var/lib/minos/control \
      /var/lib/minos/archive \
      /var/lib/minos/staging && \
    chmod 0755 /var/lib/minos/public && \
    rm -rf \
      /bin/ash \
      /bin/busybox \
      /bin/sh \
      /etc/apk \
      /root/.cache \
      /sbin/apk \
      /usr/local/bin/pip* \
      /usr/local/lib/python3.14/ensurepip \
      /usr/local/lib/python3.14/site-packages/pip* \
      /var/cache/apk

USER 10001:10001
WORKDIR /var/lib/minos
STOPSIGNAL SIGTERM
ENTRYPOINT ["/app/.venv/bin/minos"]
CMD ["watcher", "run"]
