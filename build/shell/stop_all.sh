#!/usr/bin/env bash
#
# stop_all.sh — Graceful shutdown of all novel_cms services
#
set -euo pipefail

# Cleanup on interrupt
trap 'echo "[stop_all.sh] Interrupted, cleaning up...\"; exit 1" INT TERM

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATA_DIR="$PROJECT_ROOT/data"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log_info()  { echo -e "${GREEN}[INFO]${NC}  $(date '+%Y-%m-%d %H:%M:%S') $*"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $(date '+%Y-%m-%d %H:%M:%S') $*"; }
log_error() { echo -e "${RED}[ERROR]${NC} $(date '+%Y-%m-%d %H:%M:%S') $*"; }

# Graceful kill with timeout
graceful_kill() {
    local pid_file="$1"
    local service_name="$2"
    local timeout="${3:-15}"

    if [ ! -f "$pid_file" ]; then
        log_warn "$service_name PID file not found at $pid_file"
        return 0
    fi

    local pid
    pid=$(cat "$pid_file" 2>/dev/null || true)
    if [ -z "$pid" ]; then
        log_warn "$service_name: empty PID file"
        rm -f "$pid_file"
        return 0
    fi

    if ! kill -0 "$pid" 2>/dev/null; then
        log_info "$service_name (PID $pid) is not running"
        rm -f "$pid_file"
        return 0
    fi

    log_info "Stopping $service_name (PID $pid)..."

    # Send SIGTERM
    kill -TERM "$pid" 2>/dev/null || true

    # Wait for graceful exit
    local waited=0
    while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt "$timeout" ]; do
        sleep 1
        waited=$((waited + 1))
    done

    if kill -0 "$pid" 2>/dev/null; then
        log_warn "$service_name did not stop gracefully, sending SIGKILL"
        kill -KILL "$pid" 2>/dev/null || true
        sleep 1
    fi

    rm -f "$pid_file"
    log_info "$service_name stopped"
}

# ---------------------------------------------------------------------------
# Stop services in reverse order
# ---------------------------------------------------------------------------

main() {
    echo "============================================"
    echo "  Novel CMS — Stopping All Services"
    echo "============================================"
    echo ""

    # 1. Stop AI translation worker
    graceful_kill "$DATA_DIR/ai_translate.pid" "AI Translation Worker" 30

    # 2. Stop spider engine
    graceful_kill "$DATA_DIR/spider_engine.pid" "Spider Engine" 30

    # 3. Stop Go API server
    graceful_kill "$DATA_DIR/go_server.pid" "Go API Server" 15

    # 4. Stop LibreTranslate Docker container
    log_info "Stopping LibreTranslate..."
    if docker ps -q --filter "name=libretranslate" 2>/dev/null | grep -q .; then
        docker stop libretranslate 2>/dev/null || true
        log_info "LibreTranslate Docker container stopped"
    else
        log_info "LibreTranslate Docker container not running"
    fi

    # 5. Stop Redis
    log_info "Stopping Redis..."
    if redis-cli ping &>/dev/null 2>&1; then
        redis-cli shutdown 2>/dev/null || true
        log_info "Redis stopped"
    else
        log_info "Redis not running"
    fi

    # 6. Stop PostgreSQL
    log_info "Stopping PostgreSQL..."
    if command -v pg_ctl &>/dev/null; then
        PGDATA="${PGDATA:-$DATA_DIR/pgdata}"
        pg_ctl -D "$PGDATA" stop -m fast 2>/dev/null || true
        log_info "PostgreSQL stopped"
    elif pg_isready -q 2>/dev/null; then
        log_warn "PostgreSQL is running but pg_ctl not available. Stop manually."
    else
        log_info "PostgreSQL not running"
    fi

    # Cleanup any leftover PID files
    rm -f "$DATA_DIR"/*.pid

    echo ""
    log_info "All services stopped"
}

main "$@"
