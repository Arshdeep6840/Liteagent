#!/usr/bin/env bash
set -euo pipefail

# Configure Tailscale Serve for private tailnet-only HTTPS access to LiteAgent Hub.
# NEVER use `tailscale funnel` (which exposes the Hub to the public internet).
#
# Tip for 16 GB+ hosts running two-stage routing (fast_model + heavy_model):
#   Set OLLAMA_MAX_LOADED_MODELS=2 in your Ollama environment so both models
#   stay warm in memory without model-swap thrashing.

if ! command -v tailscale >/dev/null 2>&1; then
  echo "Error: tailscale CLI not found. Install Tailscale first: https://tailscale.com/download" >&2
  exit 1
fi

echo "Configuring private Tailscale Serve -> http://127.0.0.1:8000 ..."
tailscale serve --bg http://127.0.0.1:8000

echo "Current Tailscale Serve status:"
tailscale serve status
