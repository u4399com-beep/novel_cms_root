# Novel CMS

A multi-site novel content management system with AI-powered translation capabilities.

## Architecture

```
novel_cms_root/
├── cmd/
│   └── go_main/              # Go API server entry point
├── config/                   # YAML configuration files
│   ├── global.yaml           # Global server/storage/spider/translation config
│   ├── site_default.yaml     # Default site configuration
│   ├── libretranslate.yaml   # LibreTranslate connection settings
│   └── pg_connect.yaml       # PostgreSQL connection settings
├── service/
│   ├── go_service/
│   │   └── config/           # Go config loader with typed structs
│   └── python_spider_ai/
│       ├── ai_translate/     # AI translation worker (LibreTranslate)
│       │   ├── worker.py     # Main worker with 3-level cache, chunker
│       │   ├── cache.py      # L1 (memory LRU) + L2 (PostgreSQL) cache
│       │   └── chunker.py    # Paragraph-aware text chunker
│       ├── spider_engine/    # Web novel spider engine
│       │   ├── main.py       # Centralized entry point
│       │   ├── fetcher.py    # SmartFetcher with fingerprints/proxies
│       │   ├── parser.py     # XPath/CSS/Regex rule parser
│       │   └── scheduler.py  # Priority task scheduler
│       ├── content_clean/    # Content cleaning
│       │   └── cleaner.py    # Ad removal, whitespace, encoding fixes
│       ├── task_queue/       # Translation task queue
│       │   └── priority_queue.py  # Redis-backed priority queue
│       └── pg_connect/       # PostgreSQL writer
│           └── writer.py     # Batch insert/upsert operations
├── build/
│   ├── makefile              # Build, test, run targets
│   └── shell/
│       ├── start_all.sh      # Start all services
│       ├── stop_all.sh       # Graceful shutdown
│       └── backup_pg.sh      # pg_dump + rsync backup
└── .vscode/                  # VSCode editor configuration
```

## Tech Stack

| Component           | Technology                           |
|---------------------|--------------------------------------|
| API Server          | Go 1.22 + Chi router                 |
| Database            | PostgreSQL 16 + asyncpg/pgx          |
| Cache               | Redis 7 + go-redis/redis-py          |
| AI Translation      | LibreTranslate (local Docker)        |
| Web Spider          | Python 3 + httpx + lxml              |
| Logging             | zerolog (Go) + stdlib logging (Py)   |
| Config              | YAML                                 |

## Prerequisites

- Go 1.22+
- Python 3.10+
- PostgreSQL 16+
- Redis 7+
- Docker (for LibreTranslate)
- `pg_dump`, `rsync` (for backups)

## Quick Start

### 1. Clone and configure

```bash
cd novel_cms_root

# Edit database credentials
vim config/pg_connect.yaml

# Edit other settings as needed
vim config/global.yaml
```

### 2. Start LibreTranslate

```bash
docker run -d --name libretranslate --restart unless-stopped \
    -p 5000:5000 libretranslate/libretranslate:latest
```

### 3. Install dependencies

```bash
# Go dependencies
make install-go-deps

# Python dependencies
make install-py-deps
```

### 4. Initialize database

```bash
make db-init
```

### 5. Build and run

```bash
# Build Go binary
make build-go

# Start all services
./build/shell/start_all.sh
```

### 6. Verify

```bash
# Health check
curl http://localhost:8080/health

# List novels
curl http://localhost:8080/api/v1/novel/list

# Check LibreTranslate
curl http://localhost:5000/languages
```

## API Endpoints

| Method   | Path                                       | Description                |
|----------|--------------------------------------------|----------------------------|
| GET      | `/health`                                  | Health check               |
| GET      | `/api/v1/site/info`                        | Site information           |
| GET      | `/api/v1/site/config`                      | Site configuration         |
| GET      | `/api/v1/novel/list`                       | Novel list (paginated)     |
| GET      | `/api/v1/novel/{novelID}`                  | Novel detail               |
| GET      | `/api/v1/novel/{novelID}/catalog`          | Chapter catalog            |
| GET      | `/api/v1/chapter/{chapterID}`              | Chapter content            |
| GET      | `/api/v1/chapter/{chapterID}/translated/{lang}` | Translated chapter     |
| GET      | `/api/v1/search?q=keyword`                 | Search novels              |
| GET      | `/api/v1/admin/spider/stats`              | Spider statistics          |
| POST     | `/api/v1/admin/spider/task`               | Submit spider task         |
| GET      | `/api/v1/admin/translate/stats`           | Translation stats          |
| POST     | `/api/v1/admin/translate/task`            | Submit translation task    |
| DELETE   | `/api/v1/admin/cache/chapter`             | Invalidate chapter cache   |
| DELETE   | `/api/v1/admin/cache/site`                | Invalidate site cache      |

## Configuration Reference

### global.yaml
- `server` -- HTTP server host, port, timeouts
- `storage` -- Default storage type, file paths, MD5 checks
- `spider` -- Spider engine settings, proxy list
- `ai_translate` -- LibreTranslate URL, concurrency, batch size
- `cache` -- Redis URL, TTL values
- `security` -- Encryption key, allowed file types, upload limits
- `log` -- Log level, format, output destination

### libretranslate.yaml
- `endpoint` -- LibreTranslate HTTP API URL
- `source_lang` -- Source language (default: zh)
- `target_languages` -- Target language codes
- `max_chars_per_request` -- Max characters per translation request (4000)
- `chunk_overlap` -- Overlap between chunks for context preservation
- `rate_limit` -- Max requests per minute and cooldown duration
- `cache_ttl_days` -- Translation cache expiration

### pg_connect.yaml
- PostgreSQL connection parameters
- Connection pool settings
- Backup configuration

## Translation Architecture

The AI translation system uses a 3-level caching strategy:

1. **L1 Cache** -- In-memory OrderedDict LRU (max 2000 entries, 1-hour TTL)
2. **L2 Cache** -- PostgreSQL `translation_cache` table (30-day TTL)
3. **L3 Source** -- LibreTranslate HTTP API

Cache keys are SHA-256 hashes of (normalized_text + target_lang).

### Text Chunking
- Paragraph-aware boundary detection
- 4000-character max per chunk
- 100-character overlap between chunks for context preservation
- Fallback to sentence-boundary splitting for very long paragraphs

### Rate Limiting
- Maximum 50 requests per minute to LibreTranslate
- Automatic cooldown on 429 responses
- Exponential backoff retry (up to 3 attempts)

## Spider Engine

The spider engine supports:
- XPath, CSS selector, and Regex extraction rules
- Browser fingerprint rotation (9 User-Agent profiles)
- Proxy pool with automatic failure detection
- Per-domain rate limiting
- Anti-block detection with 14+ heuristics
- Priority-based task scheduling
- Periodic content update checks

Rules are stored in the `spider_rule` PostgreSQL table and can be configured per source site.

## Backup

```bash
# Full backup
./build/shell/backup_pg.sh --full

# With WAL archiving
./build/shell/backup_pg.sh --full --wal
```

Backups include:
- PostgreSQL full dump (`pg_dump --format=custom`)
- Chapter file synchronization via rsync
- Automatic retention-based cleanup

## Development

### VSCode
Recommended extensions are listed in `.vscode/extensions.json`. Open the project folder and VSCode will prompt to install them.

### Debug configurations (.vscode/launch.json)
- Go: Launch API Server
- Python: Spider Engine
- Python: AI Translation Worker
- Full-stack compound configuration

### Running tests
```bash
make test-all    # Go + Python tests
make test-go     # Go only
make test-py     # Python only
```

### Linting
```bash
make lint
```

## Shutdown

```bash
./build/shell/stop_all.sh
```

Services are stopped in reverse order: AI worker -> Spider engine -> Go API -> LibreTranslate -> Redis -> PostgreSQL. Each service gets a SIGTERM with a grace period before forced SIGKILL.
