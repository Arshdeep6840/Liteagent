#!/usr/bin/env bash
set -euo pipefail

DB_PATH="${1:-data/liteagent.db}"
BACKUP_DIR="${2:-backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$BACKUP_DIR"
BACKUP_FILE="${BACKUP_DIR}/liteagent_${TIMESTAMP}.db"

# Use SQLite's online .backup API so active WAL transactions remain consistent
sqlite3 "$DB_PATH" ".backup '$BACKUP_FILE'"
echo "Snapshot written to $BACKUP_FILE"
