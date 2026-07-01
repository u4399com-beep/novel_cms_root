#!/usr/bin/env bash
#
# backup_pg.sh — pg_dump PostgreSQL database + rsync chapter files
#
# Usage: ./backup_pg.sh [--full] [--wal]
#
set -euo pipefail

# Cleanup on interrupt
trap 'echo "[backup_pg.sh] Interrupted, cleaning up...\"; exit 1" INT TERM

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONFIG_DIR="$PROJECT_ROOT/config"
DATA_DIR="$PROJECT_ROOT/data"
LOG_DIR="$DATA_DIR/log"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_info()  { echo -e "${GREEN}[INFO]${NC}  $(date '+%Y-%m-%d %H:%M:%S') $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $(date '+%Y-%m-%d %H:%M:%S') $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $(date '+%Y-%m-%d %H:%M:%S') $*"; }

# Parse arguments
FULL_BACKUP=false
WAL_BACKUP=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --full) FULL_BACKUP=true; shift ;;
        --wal)  WAL_BACKUP=true; shift ;;
        *)      log_error "Unknown option: $1"; exit 1 ;;
    esac
done

# ---------------------------------------------------------------------------
# Load PG config from YAML (simple regex-based parsing)
# ---------------------------------------------------------------------------
load_pg_config() {
    PG_CONF="$CONFIG_DIR/pg_connect.yaml"
    if [ ! -f "$PG_CONF" ]; then
        log_error "PostgreSQL config not found: $PG_CONF"
        exit 1
    fi

    PG_HOST=$(grep -E '^\s*host:' "$PG_CONF"        | head -1 | sed 's/.*host:\s*"\(.*\)".*/\1/' | tr -d ' ')
    PG_PORT=$(grep -E '^\s*port:' "$PG_CONF"        | head -1 | sed 's/.*port:\s*\([0-9]*\).*/\1/' | tr -d ' ')
    PG_DB=$(grep -E '^\s*dbname:' "$PG_CONF"        | head -1 | sed 's/.*dbname:\s*"\(.*\)".*/\1/' | tr -d ' ')
    PG_USER=$(grep -E '^\s*user:' "$PG_CONF"        | head -1 | sed 's/.*user:\s*"\(.*\)".*/\1/' | tr -d ' ')
    PG_PASS=$(grep -E '^\s*password:' "$PG_CONF"    | head -1 | sed 's/.*password:\s*"\(.*\)".*/\1/' | tr -d ' ')
    PG_DUMP=$(grep -E '^\s*pg_dump_path:' "$PG_CONF" | head -1 | sed 's/.*pg_dump_path:\s*"\(.*\)".*/\1/' | tr -d ' ')
    BACKUP_DIR=$(grep -E '^\s*backup_dir:' "$PG_CONF" | head -1 | sed 's/.*backup_dir:\s*"\(.*\)".*/\1/' | tr -d ' ')
    RETENTION=$(grep -E '^\s*retention_days:' "$PG_CONF" | head -1 | sed 's/.*retention_days:\s*\([0-9]*\).*/\1/' | tr -d ' ')

    PG_HOST="${PG_HOST:-localhost}"
    PG_PORT="${PG_PORT:-5432}"
    PG_DB="${PG_DB:-novel_cms}"
    PG_USER="${PG_USER:-novel_admin}"
    PG_DUMP="${PG_DUMP:-/usr/bin/pg_dump}"
    BACKUP_DIR="${BACKUP_DIR:-/data/backup_pg/}"
    RETENTION="${RETENTION:-30}"
}

# ---------------------------------------------------------------------------
# Ensure ~/.pgpass is configured
# ---------------------------------------------------------------------------
setup_pgpass() {
    local pgpass_file="$HOME/.pgpass"
    local pgpass_entry="${PG_HOST}:${PG_PORT}:${PG_DB}:${PG_USER}:${PG_PASS}"

    # Create .pgpass if it doesn't exist
    if [ ! -f "$pgpass_file" ]; then
        touch "$pgpass_file"
        chmod 600 "$pgpass_file"
    fi

    # Check if entry already exists
    if ! grep -qF "${PG_HOST}:${PG_PORT}:${PG_DB}:${PG_USER}" "$pgpass_file" 2>/dev/null; then
        echo "$pgpass_entry" >> "$pgpass_file"
        log_info "Added PostgreSQL credentials to $pgpass_file"
    fi

    # Ensure correct permissions
    chmod 600 "$pgpass_file"
}

# ---------------------------------------------------------------------------
# Full backup
# ---------------------------------------------------------------------------
do_full_backup() {
    load_pg_config
    setup_pgpass

    TIMESTAMP=$(date '+%Y%m%d_%H%M%S')
    BACKUP_FILE="$BACKUP_DIR/novel_cms_full_${TIMESTAMP}.sql.gz"

    mkdir -p "$BACKUP_DIR"

    log_info "Starting full backup to $BACKUP_FILE"

    "$PG_DUMP" \
        --host="$PG_HOST" \
        --port="$PG_PORT" \
        --username="$PG_USER" \
        --dbname="$PG_DB" \
        --no-password \
        --format=custom \
        --compress=9 \
        --verbose \
        --file="$BACKUP_FILE" \
        2>&1 | tee "$LOG_DIR/backup_${TIMESTAMP}.log"

    if [ -f "$BACKUP_FILE" ]; then
        BACKUP_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
        log_info "Full backup completed: $BACKUP_FILE ($BACKUP_SIZE)"
    else
        log_error "Full backup failed"
        return 1
    fi

    # ── Backup integrity verification ──────────────────────────
    log_info "Verifying backup integrity with pg_restore --list..."
    PG_RESTORE="${PG_DUMP/pg_dump/pg_restore}"
    if [ ! -x "$PG_RESTORE" ] && command -v pg_restore &>/dev/null; then
        PG_RESTORE="$(command -v pg_restore)"
    fi
    if [ -x "$PG_RESTORE" ]; then
        if "$PG_RESTORE" --list "$BACKUP_FILE" > /dev/null 2>&1; then
            local obj_count
            obj_count=$("$PG_RESTORE" --list "$BACKUP_FILE" 2>/dev/null | wc -l | tr -d ' ')
            log_info "Backup integrity verified — ${obj_count} database objects in archive"
        else
            log_error "Backup integrity check FAILED — pg_restore --list returned an error"
            return 1
        fi
    else
        log_warn "pg_restore not found; skipping integrity verification"
    fi

    # Cleanup old backups
    log_info "Cleaning up backups older than $RETENTION days..."
    find "$BACKUP_DIR" -name "novel_cms_full_*.sql.gz" -mtime "+$RETENTION" -delete 2>/dev/null || true
}

# ---------------------------------------------------------------------------
# WAL archive
# ---------------------------------------------------------------------------
do_wal_backup() {
    load_pg_config
    log_info "WAL archiving is handled by PostgreSQL config (wal_archive_enabled)."
    log_info "WAL archives should be stored in $BACKUP_DIR/wal/"
}

# ---------------------------------------------------------------------------
# Rsync chapter files
# ---------------------------------------------------------------------------
do_chapter_backup() {
    CHAPTER_DIR="$PROJECT_ROOT/data/chapter_file"
    BACKUP_CHAPTER_DIR="$BACKUP_DIR/chapter_files/"

    if [ ! -d "$CHAPTER_DIR" ]; then
        log_warn "Chapter file directory not found: $CHAPTER_DIR"
        return 0
    fi

    log_info "Syncing chapter files to $BACKUP_CHAPTER_DIR"
    mkdir -p "$BACKUP_CHAPTER_DIR"

    rsync -av --delete "$CHAPTER_DIR/" "$BACKUP_CHAPTER_DIR/" 2>&1 | head -20
    log_info "Chapter files synced"
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

main() {
    echo "============================================"
    echo "  Novel CMS — PostgreSQL Backup"
    echo "============================================"
    echo ""

    load_pg_config

    # Check pg_dump availability
    if [ ! -x "$PG_DUMP" ]; then
        log_error "pg_dump not found at $PG_DUMP"
        if command -v pg_dump &>/dev/null; then
            PG_DUMP="$(command -v pg_dump)"
            log_info "Using pg_dump from PATH: $PG_DUMP"
        else
            log_error "pg_dump not found in PATH either. Aborting."
            exit 1
        fi
    fi

    # Ensure ~/.pgpass is configured before connectivity check
    setup_pgpass

    # Check database connectivity (uses ~/.pgpass, no PGPASSWORD env var)
    if ! psql -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" -d "$PG_DB" -w -c "SELECT 1;" &>/dev/null; then
        log_error "Cannot connect to PostgreSQL. Check your config and ensure PG is running."
        log_error "Verify that ~/.pgpass contains the correct credentials for ${PG_HOST}:${PG_PORT}:${PG_DB}:${PG_USER}"
        exit 1
    fi
    log_info "PostgreSQL connection verified"

    # Perform backups
    if [ "$FULL_BACKUP" = true ] || [ "$WAL_BACKUP" = false ]; then
        do_full_backup
    fi

    if [ "$WAL_BACKUP" = true ]; then
        do_wal_backup
    fi

    # Always sync chapter files
    do_chapter_backup

    echo ""
    log_info "Backup completed"
}

main "$@"
