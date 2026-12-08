# syntax=docker/dockerfile:1.7
FROM ghcr.io/astral-sh/uv:0.13.12@sha256:9a080616fc96583cc7014041433121eec66b0e00d255a25b4d9ba81397716fbb AS uv
FROM debian:bookworm-slim@sha256:734a72b3d6142a71993b4bc580ca01d8ca687f77a2c422d96a961d3376b179bc

# Bookworm's C++ runtime keeps the frozen analyzer compatible with the smoke OS.
RUN apt-get update && apt-get install --no-install-recommends --yes binutils=2.40-2 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /source
COPY pyproject.toml uv.lock README.md LICENSE-MIT LICENSE-APACHE ./
COPY packaging/standalone/pyproject.toml packaging/standalone/uv.lock ./packaging/standalone/
COPY packaging/standalone/hooks ./packaging/standalone/hooks
COPY packaging/standalone/minos_entry.py ./packaging/standalone/minos_entry.py
COPY scripts/build_standalone_cli.sh ./scripts/build_standalone_cli.sh
COPY src ./src
COPY database ./database
ENV UV_PROJECT_ENVIRONMENT=/tmp/minos-builder-environment
