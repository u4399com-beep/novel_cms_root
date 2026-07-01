#!/usr/bin/env bash
#
# start_all.sh — Start all novel_cms services:
#   PostgreSQL, Redis, Go API server, Python spider engine, Python AI translation worker
#
set -euo pipefail

# Cleanup on interrupt
trap 'echo "[start_all.sh] Interrupted, cleaning up...\"; exit 1" INT TERM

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

# Ensure directories exist
mkdir -p "$DATA_DIR" "$LOG_DIR" "$DATA_DIR/redis" "$DATA_DIR/pgdata" "$PROJECT_ROOT/data/chapter_file"

# ---------------------------------------------------------------------------
# 1. PostgreSQL
# ---------------------------------------------------------------------------
start_postgres() {
    log_info "Starting PostgreSQL..."
    if pg_isready -q 2>/dev/null; then
        log_warn "PostgreSQL is already running"
        return 0
    fi

    if command -v pg_ctl &>/dev/null; then
        PGDATA="${PGDATA:-$DATA_DIR/pgdata}"
        if [ ! -f "$PGDATA/PG_VERSION" ]; then
            log_info "Initializing PostgreSQL data directory at $PGDATA"
            initdb -D "$PGDATA" --locale=C.UTF-8 --encoding=UTF8
        fi
        pg_ctl -D "$PGDATA" -l "$LOG_DIR/postgresql.log" start
    elif command -v pg_ctlcluster &>/dev/null; then
        sudo pg_ctlcluster 16 main start 2>/dev/null || sudo pg_ctlcluster 15 main start 2>/dev/null || true
    elif pg_isready -q 2>/dev/null; then
        log_info "PostgreSQL already accepting connections"
    else
        log_warn "Cannot start PostgreSQL automatically. Please start it manually."
        return 1
    fi

    # Wait for PostgreSQL to be ready
    for i in $(seq 1 30); do
        if pg_isready -q 2>/dev/null; then
            log_info "PostgreSQL is ready"
            return 0
        fi
        sleep 1
    done
    log_error "PostgreSQL failed to start within 30 seconds"
    return 1
}

# ---------------------------------------------------------------------------
# 2. Redis
# ---------------------------------------------------------------------------
start_redis() {
    log_info "Starting Redis..."
    if redis-cli ping &>/dev/null; then
        log_warn "Redis is already running"
        return 0
    fi

    if command -v redis-server &>/dev/null; then
        redis-server \
            --daemonize yes \
            --dir "$DATA_DIR/redis" \
            --logfile "$LOG_DIR/redis.log" \
            --port 6379 \
            --save "" \
            --appendonly no
    else
        log_warn "redis-server not found. Please start Redis manually."
        return 1
    fi

    sleep 1
    if redis-cli ping &>/dev/null; then
        log_info "Redis is ready"
    else
        log_error "Redis failed to start"
        return 1
    fi
}

# ---------------------------------------------------------------------------
# 3. LibreTranslate (Docker)
# ---------------------------------------------------------------------------
start_libretranslate() {
    log_info "Checking LibreTranslate..."
    if curl -sf http://localhost:5000/languages >/dev/null 2>&1; then
        log_info "LibreTranslate is already running"
        return 0
    fi

    if command -v docker &>/dev/null; then
        log_info "Starting LibreTranslate via Docker..."
        docker run -d \
            --name libretranslate \
            --restart unless-stopped \
            -p 5000:5000 \
            libretranslate/libretranslate:latest \
            2>/dev/null || docker start libretranslate 2>/dev/null || true
    else
        log_warn "Docker not found. Please start LibreTranslate manually at http://localhost:5000"
        return 1
    fi

    # Wait for health
    for i in $(seq 1 60); do
        if curl -sf http://localhost:5000/languages >/dev/null 2>&1; then
            log_info "LibreTranslate is ready"
            return 0
        fi
        sleep 2
    done
    log_error "LibreTranslate failed to start within 120 seconds"
    return 1
}

# ---------------------------------------------------------------------------
# 4. Go API server
# ---------------------------------------------------------------------------
start_go_server() {
    log_info "Starting Go API server..."

    GO_BIN="$PROJECT_ROOT/build/go_main"
    if [ ! -f "$GO_BIN" ]; then
        log_warn "Go binary not found at $GO_BIN, building..."
        cd "$PROJECT_ROOT"
        go build -o "$GO_BIN" ./cmd/go_main/ 2>&1 | tee "$LOG_DIR/go_build.log"
    fi

    NOVEL_CONFIG_DIR="$CONFIG_DIR" "$GO_BIN" \
        >> "$LOG_DIR/go_server.log" 2>&1 &

    GO_PID=$!
    echo "$GO_PID" > "$DATA_DIR/go_server.pid"
    log_info "Go API server started (PID: $GO_PID)"

    # Wait for health check
    for i in $(seq 1 10); do
        if curl -sf http://localhost:8080/health >/dev/null 2>&1; then
            log_info "Go API server is ready"
            return 0
        fi
        sleep 1
    done
    log_warn "Go API server may still be starting"
}

# ---------------------------------------------------------------------------
# 5. Python spider engine
# ---------------------------------------------------------------------------
start_spider_engine() {
    log_info "Starting Python spider engine..."

    cd "$PROJECT_ROOT"
    PYTHONPATH="$PROJECT_ROOT/service/python_spider_ai:$PYTHONPATH" \
        python3 -m spider_engine.main \
        >> "$LOG_DIR/spider_engine.log" 2>&1 &

    SPIDER_PID=$!
    echo "$SPIDER_PID" > "$DATA_DIR/spider_engine.pid"
    log_info "Spider engine started (PID: $SPIDER_PID)"
}

# ---------------------------------------------------------------------------
# 6. Python AI translation worker
# ---------------------------------------------------------------------------
start_ai_translate() {
    log_info "Starting Python AI translation worker..."

    cd "$PROJECT_ROOT"
    PYTHONPATH="$PROJECT_ROOT/service/python_spider_ai:$PYTHONPATH" \
        python3 -m ai_translate.worker \
        >> "$LOG_DIR/ai_translate.log" 2>&1 &

    AI_PID=$!
    echo "$AI_PID" > "$DATA_DIR/ai_translate.pid"
    log_info "AI translation worker started (PID: $AI_PID)"
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

main() {
    echo "============================================"
    echo "  Novel CMS — Starting All Services"
    echo "============================================"
    echo ""

    start_postgres      || log_warn "PostgreSQL start skipped"
    start_redis          || log_warn "Redis start skipped"
    start_libretranslate || log_warn "LibreTranslate start skipped"
    start_go_server      || log_warn "Go API server start skipped"
    start_spider_engine  || log_warn "Spider engine start skipped"
    start_ai_translate   || log_warn "AI translation worker start skipped"

    echo ""
    echo "============================================"
    echo "  All services started"
    echo "============================================"
    echo ""
    log_info "Service endpoints:"
    log_info "  Go API:             http://localhost:8080"
    log_info "  Health check:       http://localhost:8080/health"
    log_info "  LibreTranslate:     http://localhost:5000"
    log_info "  Python Spider API:  http://localhost:9001 (if running)"
    echo ""
    log_info "Logs: $LOG_DIR"
    log_info "PIDs: $DATA_DIR/*.pid"
}

main "$@"
