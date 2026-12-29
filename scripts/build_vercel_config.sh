#!/bin/sh
set -eu

API_BASE="${LITEAGENT_API_BASE_URL:-${NEXT_PUBLIC_API_BASE_URL:-}}"
API_BASE="$(printf '%s' "$API_BASE" | sed 's:/*$::')"

# Strip double quotes/backslashes to keep runtime-config.js syntactically safe.
SAFE_API_BASE="$(printf '%s' "$API_BASE" | tr -d '\"\\\n\r')"

cat > client/js/runtime-config.js <<EOF
window.__LITEAGENT_CONFIG__ = {
  apiBaseUrl: "${SAFE_API_BASE}",
};
EOF

echo "Wrote client/js/runtime-config.js (apiBaseUrl=${SAFE_API_BASE:-<same-origin>})"
