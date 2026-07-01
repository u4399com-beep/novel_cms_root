# Novel CMS Makefile
# =============================================================================

PROJECT_ROOT := $(shell dirname $(shell dirname $(realpath $(firstword $(MAKEFILE_LIST)))))
BUILD_DIR   := $(PROJECT_ROOT)
GO_BIN      := $(BUILD_DIR)/go_main
GO_SRC      := $(PROJECT_ROOT)/cmd/go_main/main.go
CONFIG_DIR  := $(PROJECT_ROOT)/config

# Python
PYTHON      := python3
PY_SRC_DIR  := $(PROJECT_ROOT)/service/python_spider_ai
PY_SPIDER   := $(PY_SRC_DIR)/spider_engine/main.py
PY_AI_TRANS := $(PY_SRC_DIR)/ai_translate/worker.py

# Docker
DOCKER_IMAGE_LT := libretranslate/libretranslate:latest

.PHONY: all build-go build-c test-all db-init run-dev clean lint

# ---------------------------------------------------------------------------
# Default target
# ---------------------------------------------------------------------------
all: build-go

# ---------------------------------------------------------------------------
# Build Go binary
# ---------------------------------------------------------------------------
build-go:
	@echo "==> Building Go API server..."
	cd $(PROJECT_ROOT) && go build -ldflags="-s -w" -o $(GO_BIN) ./cmd/go_main/
	@echo "==> Go binary: $(GO_BIN)"

# ---------------------------------------------------------------------------
# Build C extensions (placeholder for future C module)
# ---------------------------------------------------------------------------
build-c:
	@echo "==> Building C extensions (placeholder)..."
	@echo "    No C extensions configured yet."
	@echo "    Place C source in $(PROJECT_ROOT)/service/c_ext/"

# ---------------------------------------------------------------------------
# Run all tests
# ---------------------------------------------------------------------------
test-all:
	@echo "==> Running Go tests..."
	cd $(PROJECT_ROOT) && go test ./... -v -race -count=1 2>&1 || true
	@echo ""
	@echo "==> Running Python tests..."
	cd $(PROJECT_ROOT) && $(PYTHON) -m pytest $(PY_SRC_DIR)/ -v --tb=short 2>&1 || true
	@echo ""
	@echo "==> Tests complete"

# ---------------------------------------------------------------------------
# Run Go tests only
# ---------------------------------------------------------------------------
test-go:
	cd $(PROJECT_ROOT) && go test ./... -v -race -count=1

# ---------------------------------------------------------------------------
# Run Python tests only
# ---------------------------------------------------------------------------
test-py:
	cd $(PROJECT_ROOT) && $(PYTHON) -m pytest $(PY_SRC_DIR)/ -v --tb=short

# ---------------------------------------------------------------------------
# Initialize database (create tables, indexes, seed data)
# ---------------------------------------------------------------------------
db-init:
	@echo "==> Initializing database..."
	@if [ -f $(PROJECT_ROOT)/build/sql/init.sql ]; then \
		PGPASSWORD="" psql -h localhost -p 5432 -U novel_admin -d novel_cms \
			-f $(PROJECT_ROOT)/build/sql/init.sql; \
	else \
		echo "    No init.sql found. Creating minimal schema..."; \
		PGPASSWORD="" psql -h localhost -p 5432 -U novel_admin -d novel_cms <<'EOSQL' ; \
		CREATE TABLE IF NOT EXISTS novel ( \
			novel_id SERIAL PRIMARY KEY, \
			novel_name VARCHAR(500) NOT NULL, \
			author VARCHAR(200) DEFAULT '', \
			cover_url TEXT DEFAULT '', \
			description TEXT DEFAULT '', \
			category VARCHAR(100) DEFAULT '', \
			status VARCHAR(50) DEFAULT 'ongoing', \
			site_id INT DEFAULT 0, \
			novel_url TEXT DEFAULT '', \
			is_active BOOLEAN DEFAULT true, \
			last_check_at TIMESTAMPTZ, \
			check_interval_seconds INT DEFAULT 3600, \
			created_at TIMESTAMPTZ DEFAULT NOW(), \
			updated_at TIMESTAMPTZ DEFAULT NOW() \
		); \
		CREATE TABLE IF NOT EXISTS chapter ( \
			chapter_id SERIAL PRIMARY KEY, \
			novel_id INT NOT NULL REFERENCES novel(novel_id), \
			chapter_index INT DEFAULT 0, \
			chapter_name VARCHAR(1000) DEFAULT '', \
			chapter_url TEXT DEFAULT '', \
			created_at TIMESTAMPTZ DEFAULT NOW(), \
			updated_at TIMESTAMPTZ DEFAULT NOW(), \
			UNIQUE(novel_id, chapter_url) \
		); \
		CREATE TABLE IF NOT EXISTS chapter_content ( \
			chapter_id INT NOT NULL, \
			novel_id INT NOT NULL, \
			content TEXT DEFAULT '', \
			title VARCHAR(1000) DEFAULT '', \
			ai_trans_content JSONB DEFAULT '{}', \
			created_at TIMESTAMPTZ DEFAULT NOW(), \
			updated_at TIMESTAMPTZ DEFAULT NOW(), \
			PRIMARY KEY (chapter_id, novel_id) \
		); \
		CREATE TABLE IF NOT EXISTS translation_cache ( \
			source_hash VARCHAR(64) NOT NULL, \
			target_lang VARCHAR(10) NOT NULL, \
			source_lang VARCHAR(10) DEFAULT 'zh', \
			source_text TEXT DEFAULT '', \
			translated_text TEXT DEFAULT '', \
			created_at TIMESTAMPTZ DEFAULT NOW(), \
			expires_at TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days', \
			PRIMARY KEY (source_hash, target_lang) \
		); \
		CREATE TABLE IF NOT EXISTS spider_rule ( \
			rule_id SERIAL PRIMARY KEY, \
			site_id INT NOT NULL, \
			rule_type VARCHAR(20) DEFAULT 'xpath', \
			field_name VARCHAR(100) NOT NULL, \
			rule_value TEXT NOT NULL, \
			element_attribute VARCHAR(100) DEFAULT '', \
			default_value TEXT DEFAULT '', \
			post_process VARCHAR(50) DEFAULT '', \
			is_active BOOLEAN DEFAULT true, \
			created_at TIMESTAMPTZ DEFAULT NOW() \
		); \
		CREATE TABLE IF NOT EXISTS spider_site ( \
			site_id SERIAL PRIMARY KEY, \
			site_name VARCHAR(200) NOT NULL, \
			site_url VARCHAR(1000) NOT NULL, \
			is_active BOOLEAN DEFAULT true, \
			created_at TIMESTAMPTZ DEFAULT NOW() \
		); \
		CREATE TABLE IF NOT EXISTS site_config ( \
			site_id SERIAL PRIMARY KEY, \
			site_name VARCHAR(200) NOT NULL, \
			site_domain VARCHAR(500) NOT NULL, \
			config_json JSONB DEFAULT '{}', \
			is_active BOOLEAN DEFAULT true, \
			created_at TIMESTAMPTZ DEFAULT NOW(), \
			updated_at TIMESTAMPTZ DEFAULT NOW() \
		); \
		EOSQL ; \
	fi
	@echo "==> Database initialized"

# ---------------------------------------------------------------------------
# Run in development mode (all services in foreground)
# ---------------------------------------------------------------------------
run-dev:
	@echo "==> Starting Novel CMS in development mode..."
	@echo "    Press Ctrl+C to stop all services"
	@echo ""
	$(PROJECT_ROOT)/build/shell/start_all.sh
	@echo ""
	@echo "==> Services running. Logs in $(PROJECT_ROOT)/data/log/"
	@echo "    Tail logs: tail -f $(PROJECT_ROOT)/data/log/*.log"

# ---------------------------------------------------------------------------
# Start LibreTranslate Docker container
# ---------------------------------------------------------------------------
start-libretranslate:
	@echo "==> Starting LibreTranslate via Docker..."
	@if docker ps -q --filter "name=libretranslate" | grep -q .; then \
		echo "    LibreTranslate is already running."; \
	elif docker ps -aq --filter "name=libretranslate" | grep -q .; then \
		docker start libretranslate; \
	else \
		docker run -d --name libretranslate --restart unless-stopped \
			-p 5000:5000 $(DOCKER_IMAGE_LT); \
	fi
	@echo "    LibreTranslate: http://localhost:5000"

# ---------------------------------------------------------------------------
# Stop LibreTranslate Docker container
# ---------------------------------------------------------------------------
stop-libretranslate:
	@echo "==> Stopping LibreTranslate..."
	docker stop libretranslate 2>/dev/null || true

# ---------------------------------------------------------------------------
# Install Python dependencies
# ---------------------------------------------------------------------------
install-py-deps:
	@echo "==> Installing Python dependencies..."
	$(PYTHON) -m pip install -r $(PROJECT_ROOT)/requirements.txt 2>/dev/null || \
	$(PYTHON) -m pip install \
		httpx \
		redis \
		asyncpg \
		pyyaml \
		lxml \
		cssselect \
		pytest \
		pytest-asyncio

# ---------------------------------------------------------------------------
# Install Go dependencies
# ---------------------------------------------------------------------------
install-go-deps:
	@echo "==> Installing Go dependencies..."
	cd $(PROJECT_ROOT) && go mod tidy && go mod download

# ---------------------------------------------------------------------------
# Lint
# ---------------------------------------------------------------------------
lint:
	@echo "==> Linting Go code..."
	cd $(PROJECT_ROOT) && go vet ./... 2>&1 || true
	@echo ""
	@echo "==> Linting Python code..."
	cd $(PROJECT_ROOT) && $(PYTHON) -m flake8 $(PY_SRC_DIR)/ --max-line-length=120 2>&1 || true

# ---------------------------------------------------------------------------
# Clean
# ---------------------------------------------------------------------------
clean:
	@echo "==> Cleaning build artifacts..."
	rm -f "$(GO_BIN)"
	rm -rf "$(PROJECT_ROOT)/data/log/"*.log
	@echo "==> Clean complete"

# ---------------------------------------------------------------------------
# Help
# ---------------------------------------------------------------------------
help:
	@echo "Novel CMS Makefile"
	@echo ""
	@echo "Usage: make [target]"
	@echo ""
	@echo "Targets:"
	@echo "  all              Build everything (default: build-go)"
	@echo "  build-go         Build the Go API server binary"
	@echo "  build-c          Build C extensions (placeholder)"
	@echo "  test-all         Run all tests (Go + Python)"
	@echo "  test-go          Run Go tests only"
	@echo "  test-py          Run Python tests only"
	@echo "  db-init          Initialize PostgreSQL database schema"
	@echo "  run-dev          Start all services in development mode"
	@echo "  install-py-deps  Install Python dependencies"
	@echo "  install-go-deps  Install Go dependencies"
	@echo "  lint             Lint Go and Python code"
	@echo "  clean            Remove build artifacts"
	@echo "  start-libretranslate  Start LibreTranslate Docker container"
	@echo "  stop-libretranslate   Stop LibreTranslate Docker container"
	@echo "  help             Show this help message"
