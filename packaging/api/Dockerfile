# syntax=docker/dockerfile:1.7
FROM ghcr.io/astral-sh/uv:0.13.12@sha256:9a080616fc96583cc7014041433121eec66b0e00d255a25b4d9ba81397716fbb AS uv
FROM docker.io/library/python:3.14.11-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7 AS builder
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /build
COPY pyproject.toml uv.lock README.md ./
# The same uv-managed Python as development and CI, for the same SQLite: query
# plans differ between versions, and Debian's 3.40 failed search in production
# while every test passed on 3.53 (#294). scripts/smoke_reference_web.py compares.
ENV UV_PYTHON_INSTALL_DIR=/opt/python UV_PYTHON_PREFERENCE=only-managed
RUN --mount=type=cache,target=/root/.cache/uv \
    uv python install 3.14.9 && \
    uv sync --frozen --no-dev --extra reference --extra api --no-install-project --python 3.14.9 && \
    python_home=$(echo /opt/python/cpython-3.14.9-*) && \
    rm -rf "$python_home/lib/python3.14/test" "$python_home/lib/python3.14/idlelib" \
    "$python_home/lib/python3.14/tkinter" "$python_home/lib/python3.14/turtledemo" \
    "$python_home/lib/python3.14/ensurepip" "$python_home/lib/python3.14/site-packages/pip"* \
    "$python_home/lib/libpython3.14.a" "$python_home/lib/tcl"* "$python_home/lib/tk"* \
    "$python_home/lib/itcl"* "$python_home/lib/thread"* "$python_home/lib/libtcl"* \
    "$python_home/lib/libtk"* "$python_home/include" && \
    find "$python_home" -name '*.a' -delete && \
    find "$python_home" -name __pycache__ -prune -exec rm -rf {} +
COPY src ./src
COPY database ./database
RUN --mount=type=cache,target=/root/.cache/uv \
    uv build --wheel --no-sources --out-dir /dist && \
    uv pip install --python .venv/bin/python --no-deps /dist/*.whl

FROM docker.io/library/python:3.14.11-slim-bookworm@sha256:b295aff0442bf828c71e01c8e6f4eab2076635fd84acc31099132efda6baffb7
ARG VCS_REF=unknown
LABEL org.opencontainers.image.revision="${VCS_REF}" \
      org.opencontainers.image.source="https://github.com/krzysztofbury/minos-health" \
      org.opencontainers.image.title="Minos validation reference API" \
      org.opencontainers.image.licenses="MIT OR Apache-2.0"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/nonexistent OTEL_SDK_DISABLED=true
# The pinned base predates the PCRE2, Perl, OpenSSL (CVE-2026-84782), APT
# (CVE-2026-109518, DLA-4880-1), Linux-PAM (CVE-2025-6020), zstd
# (CVE-2026-124851), zlib (CVE-2026-85091), util-linux (CVE-2026-53613) and
# glibc (CVE-2026-136270) and shadow-utils (CVE-2026-150246) security updates.
# Keep the Debian fixes pinned until the upstream base is refreshed. The runtime does not load Debian's libssl:
# the managed Python links its own OpenSSL and SQLite, which the image scan
# does not see (#301). APT never runs in the final image, whose apt binaries
# are removed below, but its package record is what the scan reads.
RUN apt-get update && \
    apt-get install --no-install-recommends -y \
      "libpcre2-8-0=10.42-1+deb12u2" "perl-base=5.36.0-7+deb12u4" \
      "libssl3=3.0.22-1~deb12u2" "openssl=3.0.22-1~deb12u2" \
      "apt=2.6.2" "libapt-pkg6.0=2.6.2" \
      "libpam0g=1.5.2-6+deb12u3" "libpam-modules=1.5.2-6+deb12u3" \
      "libpam-modules-bin=1.5.2-6+deb12u3" "libpam-runtime=1.5.2-6+deb12u3" \
      "libzstd1=1.5.4+dfsg2-5+deb12u1" "zlib1g=1:1.2.13.dfsg-1+deb12u1" \
      "bsdutils=1:2.38.1-5+deb12u4" "libblkid1=2.38.1-5+deb12u4" \
      "libmount1=2.38.1-5+deb12u4" "libsmartcols1=2.38.1-5+deb12u4" \
      "libuuid1=2.38.1-5+deb12u4" "mount=2.38.1-5+deb12u4" \
      "util-linux=2.38.1-5+deb12u4" "util-linux-extra=2.38.1-5+deb12u4" \
      "libc-bin=2.36-9+deb12u15" "libc6=2.36-9+deb12u15" \
      "login=1:4.13.1+dfsg1-0+deb12u1" "passwd=1:4.13.1+dfsg1-0+deb12u1" && \
    rm -rf /var/lib/apt/lists/*
COPY --from=builder /opt/python /opt/python
COPY --from=builder /build/.venv /build/.venv
# The host processor (#141 B3) judges candidates in this image under these
# owner-approved activation policies; they carry no source data or secrets.
COPY manifests/policy /app/policy
# Criterion 4: reviewed questions a candidate must keep answering (#141 C).
COPY tests/evaluation/search-gold-v1.json tests/evaluation/name-to-points-v1.json tests/golden/grouping-cases.json /app/acceptance/
# A validation deployment mounts one pinned, read-only bundle. No raw sources,
# credentials, source archive, compiler or package manager enter this image.
RUN mkdir -p /app/data && \
    rm -rf /usr/local/bin/* /usr/local/lib/python3.14 /usr/local/lib/libpython* \
    /usr/local/include /usr/bin/apt* /bin/sh /bin/bash
USER 10004:10004
WORKDIR /app
ENTRYPOINT ["/build/.venv/bin/uvicorn", "minos.http.app:application", "--factory", "--host", "0.0.0.0", "--port", "8081", "--workers", "1", "--limit-concurrency", "600", "--timeout-keep-alive", "5", "--no-access-log", "--log-level", "critical"]
