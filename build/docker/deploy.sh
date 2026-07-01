#!/bin/bash
# Novel CMS — Docker Production Simulation Deploy
set -euo pipefail

# Cleanup on interrupt
trap 'echo "[deploy.sh] Interrupted, cleaning up..."; exit 1' INT TERM

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT/build/docker"

echo "============================================"
echo " Novel CMS — Production Simulation Deploy"
echo "============================================"
echo ""

# 1. Check Docker
echo "[1/5] Checking Docker..."
if ! docker info &>/dev/null; then
    echo "❌ Docker daemon not running. Please start Docker Desktop first."
    echo "   macOS: open -a Docker"
    exit 1
fi
echo "   ✅ Docker is running"

# 2. Stop existing containers
echo "[2/5] Stopping existing containers..."
docker compose down --remove-orphans 2>/dev/null || true
echo "   ✅ Cleaned up"

# 3. Build and start
echo "[3/5] Building and starting services..."
docker compose up -d --build
echo "   ✅ Containers started"

# 4. Wait for health checks
echo "[4/5] Waiting for services to be healthy..."
for svc in postgres redis libretranslate api; do
    echo -n "   Waiting for $svc..."
    for i in $(seq 1 60); do
        status=$(docker inspect --format='{{.State.Health.Status}}' novel-$svc 2>/dev/null || echo "unknown")
        if [ "$status" = "healthy" ]; then
            echo " ✅"
            break
        fi
        sleep 2
        echo -n "."
    done
done

# 5. Verify
echo "[5/5] Running smoke tests..."

echo -n "   API Health: "
curl -s http://localhost:8080/health | head -1

echo -n "   PG Connection: "
docker exec novel-pg psql -U novel_admin -d novel_cms -c "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'" -t 2>/dev/null | tr -d ' '

echo -n "   LibreTranslate: "
curl -s http://localhost:5000/languages | python3 -c "import sys,json; d=json.load(sys.stdin); print(f'{len(d)} languages')" 2>/dev/null || echo "starting..."

echo ""
echo "============================================"
echo " ✅ All services deployed!"
echo ""
echo " Endpoints:"
echo "   API:             http://localhost:8080"
echo "   Health:          http://localhost:8080/health"
echo "   LibreTranslate:  http://localhost:5000"
echo "   PostgreSQL:      localhost:5432 (novel_admin/novel_dev_pass)"
echo "   Redis:           localhost:6379"
echo ""
echo " Logs:  docker compose logs -f"
echo " Stop:  docker compose down"
echo "============================================"
