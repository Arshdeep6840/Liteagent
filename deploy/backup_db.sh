#!/usr/bin/env bash
set -euo pipefail

DB_PATH="${1:-data/liteagent.db}"
BACKUP_DIR="${2:-backups}"
KEEP_COUNT="${3:-7}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$BACKUP_DIR"
BACKUP_FILE="${BACKUP_DIR}/liteagent_${TIMESTAMP}.db"

# Use SQLite's online backup API so active WAL transactions remain consistent
if command -v sqlite3 >/dev/null 2>&1; then
  sqlite3 "$DB_PATH" ".backup '$BACKUP_FILE'"
  INTEGRITY="$(sqlite3 "$BACKUP_FILE" "PRAGMA integrity_check;")"
else
  INTEGRITY="$(python3 - "$DB_PATH" "$BACKUP_FILE" <<'PY'
import sqlite3
import sys

src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
try:
    src.backup(dst)
    row = dst.execute("PRAGMA integrity_check;").fetchone()
    print(row[0] if row else "error")
finally:
    dst.close()
    src.close()
PY
)"
fi

if [[ "$INTEGRITY" != "ok" ]]; then
  echo "Backup integrity check failed: $INTEGRITY" >&2
  rm -f "$BACKUP_FILE"
  exit 1
fi

# Rotate older backups, keeping the newest KEEP_COUNT snapshots
mapfile -t BACKUPS < <(ls -1t "${BACKUP_DIR}"/liteagent_*.db 2>/dev/null || true)
if (( ${#BACKUPS[@]} > KEEP_COUNT )); then
  for OLD in "${BACKUPS[@]:KEEP_COUNT}"; do
    rm -f "$OLD"
  done
fi

echo "Verified WAL snapshot written to $BACKUP_FILE"
