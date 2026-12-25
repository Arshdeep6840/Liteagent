FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    jq \
    ripgrep \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd -g 1000 sandbox \
    && useradd -u 1000 -g 1000 -m -s /bin/sh sandbox \
    && mkdir -p /workspace \
    && chown 1000:1000 /workspace

WORKDIR /workspace
USER 1000:1000
