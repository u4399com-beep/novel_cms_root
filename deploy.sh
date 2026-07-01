#!/bin/bash
# =========================================================================
# Novel CMS — One-Click Production Deploy
# Usage: ./deploy.sh
# =========================================================================
set -euo pipefail
trap 'echo "[deploy.sh] Interrupted, cleaning up..."; exit 1' INT TERM

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

echo "╔══════════════════════════════════════════════════════╗"
echo "║     Novel CMS — One-Click Production Deploy         ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""

# ── Check prerequisites ──────────────────────────────────────
echo "[1/6] Checking prerequisites..."

command -v docker >/dev/null 2>&1 || { echo "❌ Docker not installed"; exit 1; }
docker info >/dev/null 2>&1 || { echo "❌ Docker daemon not running"; exit 1; }

if ! docker compose version >/dev/null 2>&1; then
    echo "❌ Docker Compose not available"
    exit 1
fi

# Create .env from .env.prod if not exists
if [ ! -f .env ]; then
    cp .env.prod .env
    echo "   ⚠️  Created .env from .env.prod — edit passwords before production use!"
fi

# Load env
set -a; source .env; set +a
echo "   ✅ Docker $(docker --version | cut -d' ' -f3 | cut -d',' -f1)"

# ── Stop existing ────────────────────────────────────────────
echo "[2/6] Stopping existing containers..."
docker compose -f docker-compose.prod.yml down --remove-orphans 2>/dev/null || true
echo "   ✅ Clean"

# ── Pull images ──────────────────────────────────────────────
echo "[3/6] Pulling base images..."
docker pull postgres:16-alpine 2>&1 | tail -1
docker pull redis:7-alpine 2>&1 | tail -1
docker pull libretranslate/libretranslate:v1.6.0 2>&1 | tail -1
echo "   ✅ Images pulled"

# ── Build API ────────────────────────────────────────────────
echo "[4/6] Building API server..."
docker compose -f docker-compose.prod.yml build api 2>&1 | tail -3
echo "   ✅ API built"

# ── Start services ───────────────────────────────────────────
echo "[5/6] Starting services..."
docker compose -f docker-compose.prod.yml up -d
echo "   ✅ Containers started"

# ── Wait for healthy ─────────────────────────────────────────
echo "[6/6] Waiting for services to be healthy..."
for svc in postgres redis libretranslate api; do
    printf "   %-20s" "$svc..."
    for i in $(seq 1 90); do
        status=$(docker inspect --format='{{.State.Health.Status}}' novel-$svc 2>/dev/null || echo "waiting")
        if [ "$status" = "healthy" ]; then
            echo " ✅"
            break
        fi
        sleep 2
    done
done

# ── Verify ───────────────────────────────────────────────────
echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║             Deployment Complete!                     ║"
echo "╠══════════════════════════════════════════════════════╣"
echo "║  API Health:    http://localhost:${API_PORT:-8080}/health"
echo "║  API Metrics:   http://localhost:${API_PORT:-8080}/metrics"
echo "║  LibreTranslate: http://localhost:${LT_PORT:-5000}/languages"
echo "║  PostgreSQL:     localhost:${PG_PORT:-5432}"
echo "║  Redis:          localhost:${REDIS_PORT:-6379}"
echo "╠══════════════════════════════════════════════════════╣"
echo "║  Logs:   docker compose -f docker-compose.prod.yml logs -f"
echo "║  Stop:   docker compose -f docker-compose.prod.yml down"
echo "║  Status: docker compose -f docker-compose.prod.yml ps"
echo "╚══════════════════════════════════════════════════════╝"
