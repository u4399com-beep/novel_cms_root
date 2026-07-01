"""
Centralized spider entry point.

Loads spider rules from PostgreSQL spider_rule table, initializes
SmartFetcher, RuleParser, ContentCleaner, PgBatchWriter, and CrawlScheduler.
Provides the main spider service that coordinates crawling tasks.
"""

import asyncio
import logging
import signal
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import asyncpg
import yaml

from .fetcher import SmartFetcher, ProxyPool
from .parser import RuleParser, ParseRule, NovelInfo, ChapterItem, ChapterContent
from .scheduler import CrawlScheduler, CrawlTask, TaskPriority, TaskStatus, CrawlSchedule

# Adjust path for sibling packages
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from content_clean.cleaner import ContentCleaner
from pg_connect.writer import PgBatchWriter

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def load_config() -> Dict[str, Any]:
    """Load spider configuration."""
    base = Path(__file__).resolve().parent.parent.parent.parent
    global_cfg_path = base / 'config' / 'global.yaml'
    pg_cfg_path = base / 'config' / 'pg_connect.yaml'

    try:
        with open(global_cfg_path, 'r', encoding='utf-8') as f:
            global_cfg = yaml.safe_load(f)
        with open(pg_cfg_path, 'r', encoding='utf-8') as f:
            pg_cfg = yaml.safe_load(f)
    except (FileNotFoundError, yaml.YAMLError) as e:
        logger.error("Configuration file not found: %s", e)
        sys.exit(1)

    return {'global': global_cfg, 'pg': pg_cfg}


# ---------------------------------------------------------------------------
# Spider rules loader
# ---------------------------------------------------------------------------

async def load_spider_rules(db_pool: asyncpg.Pool) -> List[Dict[str, Any]]:
    """
    Load GLOBAL spider rules from spider_rule table (centralized crawl — NO site_id filter).
    Rules are global and shared across all sites per spec.
    """
    conn = await asyncio.wait_for(db_pool.acquire(), timeout=30.0)
    try:
        rows = await conn.fetch(
            """SELECT rid AS rule_id, rule_name, source_url, rule_json, is_active
               FROM spider_rule
               WHERE is_active = true
               ORDER BY rid"""
        )
        return [dict(row) for row in rows]
    finally:
        await db_pool.release(conn)


async def load_novels_for_update(db_pool: asyncpg.Pool) -> List[Dict[str, Any]]:
    """Load ALL global novels that need updating (centralized crawl — NO site_id filter)."""
    conn = await asyncio.wait_for(db_pool.acquire(), timeout=30.0)
    try:
        rows = await conn.fetch(
            """SELECT bid, bname, sourceurl, lastupdate, last_check_at
               FROM books
               WHERE is_active = true
                 AND sourceurl IS NOT NULL
                 AND (last_check_at IS NULL
                      OR last_check_at < NOW() - INTERVAL '1 hour')
               ORDER BY last_check_at ASC NULLS FIRST
               LIMIT 100"""
        )
        return [dict(row) for row in rows]
    finally:
        await db_pool.release(conn)


# ---------------------------------------------------------------------------
# Task handlers
# ---------------------------------------------------------------------------

async def handle_novel_info_task(
    task: CrawlTask,
    fetcher: SmartFetcher,
    parser: RuleParser,
    cleaner: ContentCleaner,
    writer: PgBatchWriter,
    db_pool: asyncpg.Pool,
):
    """Handle novel metadata crawl task."""
    # Load rules
    rule_rows = await load_spider_rules(db_pool)
    rules = RuleParser.rules_from_db_rows(rule_rows)
    info_rules = [r for r in rules if r.field_name in (
        'title', 'author', 'cover', 'description', 'category', 'status'
    )]

    # Fetch
    html_content = await fetcher.fetch_html(task.url)
    cleaned_html = cleaner.clean_html(html_content)

    # Parse
    novel_info = parser.extract_novel_info(cleaned_html, info_rules, base_url=task.url)

    # Write to DB
    await writer.upsert_novel_info(task.novel_id, novel_info)
    logger.info("Novel info updated for novel %d: %s", task.novel_id, novel_info.title)


async def handle_catalog_task(
    task: CrawlTask,
    fetcher: SmartFetcher,
    parser: RuleParser,
    cleaner: ContentCleaner,
    writer: PgBatchWriter,
    db_pool: asyncpg.Pool,
):
    """Handle catalog/chapter list crawl task."""
    # Load rules
    rule_rows = await load_spider_rules(db_pool)
    rules = RuleParser.rules_from_db_rows(rule_rows)

    item_rule = next((r for r in rules if r.field_name == 'chapter_item'), None)
    title_rule = next((r for r in rules if r.field_name == 'chapter_title'), None)
    url_rule = next((r for r in rules if r.field_name == 'chapter_url'), None)
    index_rule = next((r for r in rules if r.field_name == 'chapter_index'), None)

    if not all([item_rule, title_rule, url_rule]):
        raise ValueError(f"Missing required catalog rules for task {task.task_id}")

    # Fetch
    html_content = await fetcher.fetch_html(task.url)
    cleaned_html = cleaner.clean_html(html_content)

    # Parse
    chapters = parser.parse_catalog(
        cleaned_html, item_rule, title_rule, url_rule,
        base_url=task.url, index_rule=index_rule,
    )

    # Write to DB
    await writer.batch_upsert_chapters(task.novel_id, chapters)
    logger.info("Catalog updated for novel %d: %d chapters", task.novel_id, len(chapters))


async def handle_chapter_task(
    task: CrawlTask,
    fetcher: SmartFetcher,
    parser: RuleParser,
    cleaner: ContentCleaner,
    writer: PgBatchWriter,
    db_pool: asyncpg.Pool,
):
    """Handle single chapter content crawl task."""
    # Load rules
    rule_rows = await load_spider_rules(db_pool)
    rules = RuleParser.rules_from_db_rows(rule_rows)

    title_rule = next((r for r in rules if r.field_name == 'content_title'), None)
    content_rule = next((r for r in rules if r.field_name == 'content_body'), None)
    prev_rule = next((r for r in rules if r.field_name == 'prev_chapter'), None)
    next_rule = next((r for r in rules if r.field_name == 'next_chapter'), None)

    if not content_rule:
        raise ValueError(f"Missing content rule for task {task.task_id}")

    # Fetch
    html_content = await fetcher.fetch_html(task.url)
    cleaned_html = cleaner.clean_html(html_content)

    # Parse
    chapter = parser.parse_chapter_content(
        cleaned_html,
        title_rule=title_rule,
        content_rule=content_rule,
        prev_rule=prev_rule,
        next_rule=next_rule,
        base_url=task.url,
    )

    # Clean content
    cleaned_text = cleaner.clean_chapter_text(chapter.content)

    # Write to DB
    chapter_id = task.metadata.get('chapter_id', 0)
    await writer.upsert_chapter_content(chapter_id, task.novel_id, cleaned_text, chapter.title)

    logger.info(
        "Chapter content updated: novel=%d chapter=%d title=%s chars=%d",
        task.novel_id, chapter_id, chapter.title, len(cleaned_text),
    )


# ---------------------------------------------------------------------------
# Main spider service
# ---------------------------------------------------------------------------

class SpiderService:
    """Main spider service that coordinates all crawling activities."""

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.global_cfg = config['global']
        self.pg_cfg = config['pg']
        self.spider_cfg = config['global'].get('spider', {})

        self.db_pool: Optional[asyncpg.Pool] = None
        self.fetcher: Optional[SmartFetcher] = None
        self.parser: Optional[RuleParser] = None
        self.cleaner: Optional[ContentCleaner] = None
        self.writer: Optional[PgBatchWriter] = None
        self.scheduler: Optional[CrawlScheduler] = None

    async def start(self):
        """Initialize and start the spider service."""
        logger.info("Starting SpiderService...")

        # PostgreSQL pool — retry on transient connection failures
        pg = self.pg_cfg
        retry_attempts = 3
        retry_backoff = 5.0
        last_exc = None
        for attempt in range(1, retry_attempts + 1):
            try:
                self.db_pool = await asyncpg.create_pool(
                    host=pg['host'],
                    port=pg['port'],
                    database=pg['dbname'],
                    user=pg['user'],
                    password=pg.get('password', ''),
                    min_size=pg.get('pool', {}).get('min_connections', 5),
                    max_size=pg.get('pool', {}).get('max_connections', 10),
                )
                break
            except Exception as e:
                last_exc = e
                logger.warning(
                    "Failed to create PG pool (attempt %d/%d): %s",
                    attempt, retry_attempts, e,
                )
                if attempt < retry_attempts:
                    logger.info("Retrying in %.1fs...", retry_backoff)
                    await asyncio.sleep(retry_backoff)
                else:
                    logger.error("All %d attempts to create PG pool failed", retry_attempts)
                    raise last_exc

        # Proxy pool
        proxy_list = self.spider_cfg.get('proxy_list', [])
        proxy_pool = ProxyPool(proxy_list) if proxy_list else None

        # SmartFetcher
        self.fetcher = SmartFetcher(
            proxy_pool=proxy_pool,
            default_delay=self.spider_cfg.get('default_delay', 0.2),
            max_retries=self.spider_cfg.get('max_retries', 3),
        )
        await self.fetcher.start()

        # Parser, Cleaner, Writer
        self.parser = RuleParser()
        self.cleaner = ContentCleaner()
        self.writer = PgBatchWriter(self.db_pool)

        # Scheduler
        max_concurrent = self.spider_cfg.get('max_concurrent_tasks', 5)
        self.scheduler = CrawlScheduler(
            max_concurrent_tasks=max_concurrent,
            default_delay=self.spider_cfg.get('default_delay', 0.2),
            max_retries=self.spider_cfg.get('max_retries', 3),
        )

        # Register task handlers
        self.scheduler.register_handler(
            'novel_info',
            lambda t: handle_novel_info_task(
                t, self.fetcher, self.parser, self.cleaner, self.writer, self.db_pool
            ),
        )
        self.scheduler.register_handler(
            'catalog',
            lambda t: handle_catalog_task(
                t, self.fetcher, self.parser, self.cleaner, self.writer, self.db_pool
            ),
        )
        self.scheduler.register_handler(
            'chapter',
            lambda t: handle_chapter_task(
                t, self.fetcher, self.parser, self.cleaner, self.writer, self.db_pool
            ),
        )

        # Load schedules from DB
        await self._load_schedules()

        # Start scheduler
        await self.scheduler.start()

        logger.info("SpiderService started successfully")

    async def stop(self):
        """Graceful shutdown."""
        logger.info("Stopping SpiderService...")
        if self.scheduler:
            await self.scheduler.stop()
        if self.fetcher:
            await self.fetcher.close()
        if self.writer:
            await self.writer.close()
        if self.db_pool:
            await self.db_pool.close()
        logger.info("SpiderService stopped")

    async def _load_schedules(self):
        """Load global crawl schedules from books table (centralized crawl)."""
        try:
            novels = await load_novels_for_update(self.db_pool)
            for novel in novels:
                schedule = CrawlSchedule(
                    schedule_id=f"novel_{novel['bid']}",
                    novel_id=novel['bid'],
                    site_id=0,  # centralized crawl — no per-site scoping
                    check_interval_seconds=novel.get('check_interval_seconds', 3600),
                    task_type='catalog',
                )
                await self.scheduler.add_schedule(schedule)
            logger.info("Loaded %d update schedules from books table", len(novels))
        except Exception:
            logger.exception("Failed to load schedules from database")

    async def submit_novel_info_task(self, novel_id: int, site_id: int, url: str):
        """Submit a novel info fetch task."""
        task = CrawlTask(
            priority=TaskPriority.HIGH,
            task_id=f"novel_info_{novel_id}",
            novel_id=novel_id,
            site_id=site_id,
            url=url,
            task_type='novel_info',
        )
        await self.scheduler.submit_task(task)

    async def submit_chapter_task(
        self, novel_id: int, site_id: int, url: str, chapter_id: int
    ):
        """Submit a chapter content fetch task."""
        task = CrawlTask(
            priority=TaskPriority.NORMAL,
            task_id=f"chapter_{chapter_id}",
            novel_id=novel_id,
            site_id=site_id,
            url=url,
            task_type='chapter',
            metadata={'chapter_id': chapter_id},
        )
        await self.scheduler.submit_task(task)

    async def get_stats(self) -> Dict[str, Any]:
        """Return service statistics."""
        stats: Dict[str, Any] = {'service': 'SpiderService'}
        if self.scheduler:
            stats['scheduler'] = await self.scheduler.get_stats()
        if self.fetcher:
            stats['fetcher'] = await self.fetcher.get_stats()
        return stats


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    """Main entry point for the spider service."""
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
    service = SpiderService(config)

    loop = asyncio.get_event_loop()

    async def _run():
        await service.start()

        stop_event = asyncio.Event()

        def _signal_handler(sig, frame):
            logger.info("Received signal %s, shutting down...", sig)
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, _signal_handler)

        await stop_event.wait()
        await service.stop()

    try:
        loop.run_until_complete(_run())
    except KeyboardInterrupt:
        pass
    finally:
        loop.close()
        logger.info("Spider service exited")


if __name__ == '__main__':
    main()
