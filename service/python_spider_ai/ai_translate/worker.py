"""
LibreTranslate AI Translation Worker.

Architecture:
  L1 cache: In-memory OrderedDict LRU (max 2000 items, 1h TTL)
  L2 cache: PostgreSQL translation_cache table
  L3:       LibreTranslate HTTP API via httpx.AsyncClient

Features:
  - Terminology dictionary from data/translate_words.txt
  - Paragraph-aware text chunking (4000 char max, 100 char overlap)
  - SHA-256 cache keys on normalized text
  - Rate limiting: max 50 requests/min with 429 auto-cooldown
  - Exponential backoff retry
  - Redis-backed task queue consumption
  - Health check against LibreTranslate /languages endpoint
  - Writes results to PostgreSQL chapter_content.ai_trans_content
"""

import asyncio
import hashlib
import json
import logging
import os
import random
import signal
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import redis.asyncio as aioredis
import asyncpg
import yaml

from .cache import TranslationCacheManager
from .chunker import create_chunker

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration loading
# ---------------------------------------------------------------------------

def load_yaml(path: str) -> Dict[str, Any]:
    """Load a YAML configuration file."""
    with open(path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def load_config() -> Dict[str, Any]:
    """Load all relevant configuration files."""
    base = Path(__file__).resolve().parent.parent.parent.parent

    try:
        global_cfg = load_yaml(str(base / 'config' / 'global.yaml'))
        lt_cfg = load_yaml(str(base / 'config' / 'libretranslate.yaml'))
        pg_cfg = load_yaml(str(base / 'config' / 'pg_connect.yaml'))
    except (FileNotFoundError, yaml.YAMLError) as e:
        logger.error("Configuration file not found: %s", e)
        sys.exit(1)

    return {
        'global': global_cfg,
        'libretranslate': lt_cfg,
        'pg': pg_cfg,
    }


# ---------------------------------------------------------------------------
# Terminology dictionary
# ---------------------------------------------------------------------------

def load_terminology(path: str) -> Dict[str, str]:
    """
    Load a terminology dictionary from a file.
    Format: source_term -> target_term (tab-separated, one per line).
    Comments start with #.
    """
    terms: Dict[str, str] = {}
    if not os.path.exists(path):
        logger.warning("Terminology file not found: %s", path)
        return terms

    with open(path, 'r', encoding='utf-8') as f:
        for line_num, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            parts = line.split('\t')
            if len(parts) >= 2:
                src = parts[0].strip()
                tgt = parts[1].strip()
                if src and tgt:
                    terms[src] = tgt
            else:
                logger.warning("Line %d in %s: invalid format", line_num, path)

    logger.info("Loaded %d terminology entries from %s", len(terms), path)
    return terms


def apply_terminology(text: str, terms: Dict[str, str]) -> str:
    """Apply terminology substitution (longest-match-first to avoid partial matches)."""
    if not terms:
        return text

    # Sort by length descending to avoid partial replacements
    sorted_terms = sorted(terms.items(), key=lambda x: len(x[0]), reverse=True)

    result = text
    for src, tgt in sorted_terms:
        result = result.replace(src, tgt)
    return result


# ---------------------------------------------------------------------------
# LibreTranslate HTTP client
# ---------------------------------------------------------------------------

class LibreTranslateClient:
    """Async HTTP client for LibreTranslate API with rate limiting."""

    def __init__(
        self,
        endpoint: str,
        api_key: str = "",
        source_lang: str = "zh",
        retry_attempts: int = 3,
        max_requests_per_minute: int = 50,
        cooldown_seconds: int = 120,
    ):
        self.endpoint = endpoint.rstrip('/')
        self.api_key = api_key
        self.source_lang = source_lang
        self.retry_attempts = retry_attempts
        self.max_requests_per_minute = max_requests_per_minute
        self.cooldown_seconds = cooldown_seconds

        # Rate limiting state
        self._request_times: List[float] = []
        self._cooldown_until: float = 0.0
        self._lock = asyncio.Lock()

        self._client: Optional[httpx.AsyncClient] = None

    async def start(self):
        """Initialize the HTTP client with connection pooling."""
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0),
            limits=httpx.Limits(
                max_keepalive_connections=20,
                max_connections=50,
                keepalive_expiry=30.0,
            ),
            headers={
                'User-Agent': 'NovelCMS-Translate/1.0',
                'Accept': 'application/json',
            },
        )

    async def close(self):
        """Close the HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None

    async def health_check(self) -> bool:
        """Check if LibreTranslate is available via GET /languages."""
        try:
            resp = await self._client.get(f"{self.endpoint}/languages")
            return resp.status_code == 200
        except Exception:
            return False

    async def _wait_for_rate_limit(self):
        """Enforce rate limiting; wait if needed."""
        async with self._lock:
            now = time.monotonic()

            # Check cooldown
            if now < self._cooldown_until:
                wait = self._cooldown_until - now
                logger.warning("In cooldown, waiting %.1fs", wait)
                await asyncio.sleep(wait)
                self._request_times.clear()
                now = time.monotonic()

            # Remove timestamps older than 1 minute
            cutoff = now - 60.0
            self._request_times = [t for t in self._request_times if t > cutoff]

            if len(self._request_times) >= self.max_requests_per_minute:
                # Wait until the oldest request falls out of the 1-minute window
                wait = self._request_times[0] - cutoff + 0.1
                if wait > 0:
                    logger.debug("Rate limit: waiting %.1fs", wait)
                    await asyncio.sleep(wait)
                    self._request_times = [
                        t for t in self._request_times if t > (time.monotonic() - 60.0)
                    ]

            self._request_times.append(time.monotonic())

    async def translate(self, text: str, target_lang: str) -> Optional[str]:
        """
        Translate text to target_lang via LibreTranslate HTTP API.

        Returns:
            Translated text, or None if all retries failed.
        """
        if not self._client:
            raise RuntimeError("Client not started. Call start() first.")

        payload = {
            'q': text,
            'source': self.source_lang,
            'target': target_lang,
            'format': 'text',
        }
        if self.api_key:
            payload['api_key'] = self.api_key

        url = f"{self.endpoint}/translate"

        for attempt in range(1, self.retry_attempts + 1):
            await self._wait_for_rate_limit()

            try:
                resp = await self._client.post(url, json=payload)

                if resp.status_code == 200:
                    data = resp.json()
                    return data.get('translatedText', '')

                if resp.status_code == 429:
                    # Rate limited — enter cooldown
                    retry_after = int(resp.headers.get('Retry-After', self.cooldown_seconds))
                    async with self._lock:
                        self._cooldown_until = time.monotonic() + retry_after
                    logger.warning(
                        "Got 429, entering cooldown for %ds (attempt %d/%d)",
                        retry_after, attempt, self.retry_attempts,
                    )
                    # Exponential backoff before retry
                    backoff = min(2 ** attempt, 60) + random.uniform(0, 1)
                    await asyncio.sleep(backoff)
                    continue

                if resp.status_code >= 500:
                    logger.warning(
                        "Server error %d (attempt %d/%d)", resp.status_code, attempt, self.retry_attempts
                    )
                    backoff = min(2 ** attempt, 30) + random.uniform(0, 1)
                    await asyncio.sleep(backoff)
                    continue

                # Other client errors — likely unrecoverable
                logger.error("LibreTranslate returned %d (response body logged at DEBUG)", resp.status_code)
                logger.debug("LT response body: %s", resp.text[:200])
                return None

            except httpx.TimeoutException:
                logger.warning("Request timeout (attempt %d/%d)", attempt, self.retry_attempts)
                await asyncio.sleep(2 ** attempt)
            except httpx.RequestError as e:
                logger.error("Request error (attempt %d/%d): %s", attempt, self.retry_attempts, e)
                await asyncio.sleep(2 ** attempt)

        return None


# ---------------------------------------------------------------------------
# Redis task queue
# ---------------------------------------------------------------------------

class TranslationTaskQueue:
    """Redis-backed priority queue for translation tasks."""

    MAX_QUEUE_SIZE = 10000  # prevent Redis OOM from unbounded task growth

    def __init__(self, redis_client: aioredis.Redis, queue_key: str = "translation:queue"):
        self.redis = redis_client
        self.queue_key = queue_key

    async def push(self, task: Dict[str, Any], priority: int = 0) -> bool:
        """Push a task onto the queue with priority (higher = more urgent).
        Returns False if queue is at capacity."""
        import json
        current_size = await self.redis.zcard(self.queue_key)
        if current_size >= self.MAX_QUEUE_SIZE:
            logger.error("Translation queue full (%d/%d), rejecting task for chapter %s",
                         current_size, self.MAX_QUEUE_SIZE, task.get('chapter_id', 'unknown'))
            return False
        data = json.dumps(task, ensure_ascii=False)
        await self.redis.zadd(self.queue_key, {data: -priority})
        return True

    async def pop(self, timeout: float = 5.0) -> Optional[Dict[str, Any]]:
        """
        Blocking pop from the priority queue.
        Returns the highest-priority task or None if timeout.
        """
        import json
        result = await self.redis.bzpopmin(self.queue_key, timeout=int(timeout))
        if result is None:
            return None
        # result is (key, member, score)
        _, data, _ = result
        return json.loads(data.decode('utf-8'))

    async def length(self) -> int:
        """Return the number of pending tasks."""
        return await self.redis.zcard(self.queue_key)


# ---------------------------------------------------------------------------
# Main translation worker
# ---------------------------------------------------------------------------

class TranslationWorker:
    """Main translation worker that processes tasks from Redis queue."""

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.lt_config = config['libretranslate']
        self.pg_config = config['pg']
        self.global_config = config['global']

        self.lt_client: Optional[LibreTranslateClient] = None
        self.cache_manager: Optional[TranslationCacheManager] = None
        self.chunker = None
        self.terminology: Dict[str, str] = {}
        self.db_pool: Optional[asyncpg.Pool] = None
        self.redis: Optional[aioredis.Redis] = None
        self.task_queue: Optional[TranslationTaskQueue] = None

        self._running = False
        self._tasks: List[asyncio.Task] = []

    async def start(self):
        """Initialize all connections and start worker loops."""
        logger.info("Starting TranslationWorker...")

        # LibreTranslate client
        self.lt_client = LibreTranslateClient(
            endpoint=self.lt_config['endpoint'],
            api_key=self.lt_config.get('api_key', ''),
            source_lang=self.lt_config.get('source_lang', 'zh'),
            retry_attempts=self.lt_config.get('retry_attempts', 3),
            max_requests_per_minute=self.lt_config.get('rate_limit', {}).get(
                'max_requests_per_minute', 50
            ),
            cooldown_seconds=self.lt_config.get('rate_limit', {}).get(
                'cooldown_seconds', 120
            ),
        )
        await self.lt_client.start()

        # Health check — retry up to 30 times with exponential backoff (capped 120s)
        # LibreTranslate models can take 2-5 minutes to load on first start
        health_retries = 30
        health_ok = False
        for attempt in range(1, health_retries + 1):
            if await self.lt_client.health_check():
                health_ok = True
                break
            backoff = min(10.0 * (2 ** (attempt - 1)), 120)
            logger.warning(
                "LibreTranslate health check failed (attempt %d/%d) at %s, retrying in %.0fs",
                attempt, health_retries, self.lt_config["endpoint"], backoff,
            )
            await asyncio.sleep(backoff)

        if not health_ok:
            logger.error(
                "LibreTranslate health check failed after %d attempts at %s",
                health_retries, self.lt_config["endpoint"],
            )
            raise RuntimeError("LibreTranslate is not available after 30 retries")

        logger.info("LibreTranslate health check passed")

        # Cache manager
        self.cache_manager = TranslationCacheManager(
            mem_max_size=2000,
            mem_ttl_seconds=3600,
        )

        # Chunker
        max_chars = self.lt_config.get('max_chars_per_request', 4000)
        overlap = self.lt_config.get('chunk_overlap', 100)
        self.chunker = create_chunker(max_chars=max_chars, overlap=overlap)

        # Terminology
        terms_path = self.lt_config.get('translate_word_list_path', 'data/translate_words.txt')
        base = Path(__file__).resolve().parent.parent.parent.parent
        full_terms_path = str(base / terms_path)
        self.terminology = load_terminology(full_terms_path)

        # Compute terminology version hash for cache key invalidation
        terms_str = json.dumps(self.terminology, sort_keys=True, ensure_ascii=False)
        self.terminology_version_hash = hashlib.sha256(
            terms_str.encode('utf-8')
        ).hexdigest()[:16]
        logger.info("Terminology version hash: %s", self.terminology_version_hash)

        # PostgreSQL pool
        pg = self.pg_config
        self.db_pool = await asyncpg.create_pool(
            host=pg['host'],
            port=pg['port'],
            database=pg['dbname'],
            user=pg['user'],
            password=pg.get('password', ''),
            min_size=pg.get('pool', {}).get('min_connections', 5),
            max_size=pg.get('pool', {}).get('max_connections', 10),
        )

        # Redis
        redis_url = self.global_config.get('cache', {}).get(
            'redis_url', 'redis://localhost:6379/0'
        )
        self.redis = aioredis.from_url(redis_url, decode_responses=False)
        self.task_queue = TranslationTaskQueue(self.redis)

        self._running = True
        logger.info("TranslationWorker started successfully")

    async def stop(self):
        """Graceful shutdown."""
        logger.info("Stopping TranslationWorker...")
        self._running = False

        # Wait for active tasks
        if self._tasks:
            for task in self._tasks:
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            self._tasks.clear()

        if self.lt_client:
            await self.lt_client.close()
        if self.db_pool:
            await self.db_pool.close()
        if self.redis:
            await self.redis.aclose()

        logger.info("TranslationWorker stopped")

    async def run(self, concurrency: int = 5):
        """Main worker loop with concurrent task processing."""
        self._tasks = [
            asyncio.create_task(self._worker_loop(i))
            for i in range(concurrency)
        ]

        logger.info("Started %d worker loops", concurrency)

        # Wait for all workers
        try:
            await asyncio.gather(*self._tasks)
        except asyncio.CancelledError:
            pass

    async def _worker_loop(self, worker_id: int):
        """Individual worker loop processing tasks from Redis."""
        logger.info("Worker %d started", worker_id)

        while self._running:
            try:
                task = await self.task_queue.pop(timeout=5.0)
                if task is None:
                    continue

                await self._process_task(task, worker_id)

            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Worker %d: unhandled error", worker_id)
                await asyncio.sleep(1)

        logger.info("Worker %d stopped", worker_id)

    async def _process_task(self, task: Dict[str, Any], worker_id: int):
        """
        Process a single translation task.

        Task format:
        {
            "chapter_id": int,
            "content": str,
            "source_lang": str,
            "target_lang": str,
            "novel_id": int,
        }
        """
        chapter_id = task.get('chapter_id')
        content = task.get('content', '')
        source_lang = task.get('source_lang', self.lt_config.get('source_lang', 'zh'))
        target_lang = task.get('target_lang')
        novel_id = task.get('novel_id')
        retry_count = task.get('retry_count', 0)

        # Drop tasks that have been retried too many times
        if retry_count >= 3:
            logger.error(
                "Worker %d: dropping task for chapter %d after %d retries",
                worker_id, chapter_id, retry_count,
            )
            return

        if not content or not target_lang or chapter_id is None:
            logger.warning("Worker %d: invalid task: %s", worker_id, task)
            return

        logger.info(
            "Worker %d: translating chapter %d (%s->%s), %d chars",
            worker_id, chapter_id, source_lang, target_lang, len(content),
        )

        # Apply terminology
        processed_content = apply_terminology(content, self.terminology)

        # Check cache (with terminology version hash for invalidation)
        cached = await self.cache_manager.lookup(
            self.db_pool, processed_content, target_lang,
            terms_hash=self.terminology_version_hash,
        )
        if cached is not None:
            logger.info(
                "Worker %d: cache hit for chapter %d (%s)",
                worker_id, chapter_id, target_lang,
            )
            await self._store_translation(chapter_id, novel_id, target_lang, cached)
            return

        # Chunk if necessary
        chunks = self.chunker.chunk(processed_content)
        logger.info(
            "Worker %d: split chapter %d into %d chunks",
            worker_id, chapter_id, len(chunks),
        )

        # Translate chunks
        translated_chunks: List[str] = []
        for i, chunk in enumerate(chunks):
            translated = await self.lt_client.translate(chunk, target_lang)
            if translated is None:
                logger.warning(
                    "Worker %d: failed to translate chunk %d/%d for chapter %d, "
                    "using original text",
                    worker_id, i + 1, len(chunks), chapter_id,
                )
                translated_chunks.append(chunk)
                continue
            translated_chunks.append(translated)
            logger.debug(
                "Worker %d: chunk %d/%d translated (%d -> %d chars)",
                worker_id, i + 1, len(chunks), len(chunk), len(translated),
            )

        full_translation = '\n\n'.join(translated_chunks)

        # Store in caches (with terminology version hash for invalidation)
        await self.cache_manager.store(
            self.db_pool,
            processed_content,
            source_lang,
            target_lang,
            full_translation,
            terms_hash=self.terminology_version_hash,
        )

        # Store in chapter_content table
        await self._store_translation(chapter_id, novel_id, target_lang, full_translation)

        logger.info(
            "Worker %d: completed chapter %d translation (%s)",
            worker_id, chapter_id, target_lang,
        )

    async def _store_translation(
        self,
        chapter_id: int,
        novel_id: int,
        target_lang: str,
        translated_text: str,
    ):
        """Write translated content back to chapter_content.ai_trans_content."""
        try:
            conn = await asyncio.wait_for(self.db_pool.acquire(), timeout=30.0)
            try:
                await conn.execute(
                    """UPDATE chapter_content
                       SET ai_trans_content = jsonb_set(
                           COALESCE(ai_trans_content, '{}'::jsonb),
                           $1::text[],
                           to_jsonb($2::text)
                       ),
                       updated_at = NOW()
                       WHERE chapter_id = $3 AND novel_id = $4""",
                    [target_lang],
                    translated_text,
                    chapter_id,
                    novel_id,
                )
            finally:
                await self.db_pool.release(conn)
        except Exception:
            logger.exception("Failed to store translation for chapter %d", chapter_id)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    """Main entry point for the translation worker."""
    # Structured JSON logging for production log aggregation
    try:
        import json as _json
        class _JSONFormatter(logging.Formatter):
            def format(self, record):
                return _json.dumps({
                    "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
                    "level": record.levelname,
                    "logger": record.name,
                    "msg": record.getMessage(),
                }, default=str)
        _handler = logging.StreamHandler()
        _handler.setFormatter(_JSONFormatter())
        logging.basicConfig(level=logging.INFO, handlers=[_handler])
    except Exception:
        logging.basicConfig(level=logging.INFO,
            format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
            datefmt='%Y-%m-%dT%H:%M:%S')

    config = load_config()
    worker = TranslationWorker(config)

    loop = asyncio.get_event_loop()

    async def _run():
        await worker.start()

        # Handle shutdown signals
        stop_event = asyncio.Event()

        def _signal_handler(sig, frame):
            logger.info("Received signal %s, shutting down...", sig)
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, _signal_handler)

        # Determine concurrency
        max_concurrent = config['global'].get('ai_translate', {}).get('max_concurrent', 5)

        # Run worker in background
        worker_task = asyncio.create_task(worker.run(concurrency=max_concurrent))

        # Wait for shutdown signal
        await stop_event.wait()
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass

        await worker.stop()

    try:
        loop.run_until_complete(_run())
    except KeyboardInterrupt:
        pass
    finally:
        loop.close()
        logger.info("Translation worker exited")


if __name__ == '__main__':
    main()
