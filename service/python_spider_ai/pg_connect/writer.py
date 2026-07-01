"""
PgBatchWriter: Batch insert/update to PostgreSQL using asyncpg.

Provides methods for batch-writing novel data, chapter lists,
and chapter content with connection pooling support.
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional

import asyncpg

logger = logging.getLogger(__name__)


class PgBatchWriter:
    """
    Batch writer for PostgreSQL operations using asyncpg connection pool.

    Supports:
    - Batch upsert of novel metadata
    - Batch upsert of chapter entries
    - Batch upsert of chapter content
    - Transactional batch operations
    """

    def __init__(self, pool: asyncpg.Pool):
        """
        Args:
            pool: asyncpg connection pool.
        """
        self.pool = pool
        self._batch_buffer: List[tuple] = []
        self._batch_lock = asyncio.Lock()
        self._max_batch_size = 100

    async def close(self):
        """Flush any remaining batch buffer."""
        if self._batch_buffer:
            await self.flush()

    # ------------------------------------------------------------------
    # Novel metadata
    # ------------------------------------------------------------------

    async def upsert_novel_info(self, novel_id: int, novel_info) -> bool:
        """
        Upsert novel metadata into the novel table.

        Args:
            novel_id: Novel ID.
            novel_info: NovelInfo dataclass or dict with title, author, cover_url,
                        description, category, status.

        Returns:
            True if successful.
        """
        try:
            title = getattr(novel_info, 'title', '') or novel_info.get('title', '')
            author = getattr(novel_info, 'author', '') or novel_info.get('author', '')
            cover_url = getattr(novel_info, 'cover_url', '') or novel_info.get('cover_url', '')
            description = getattr(novel_info, 'description', '') or novel_info.get('description', '')
            category = getattr(novel_info, 'category', '') or novel_info.get('category', '')
            status = getattr(novel_info, 'status', '') or novel_info.get('status', '')

            conn = await asyncio.wait_for(self.pool.acquire(), timeout=30.0)
            try:
                await conn.execute(
                    """INSERT INTO novel
                       (novel_id, novel_name, author, cover_url, description,
                        category, status, updated_at)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, NOW())
                       ON CONFLICT (novel_id) DO UPDATE SET
                           novel_name = EXCLUDED.novel_name,
                           author = EXCLUDED.author,
                           cover_url = EXCLUDED.cover_url,
                           description = EXCLUDED.description,
                           category = EXCLUDED.category,
                           status = EXCLUDED.status,
                           updated_at = NOW()""",
                    novel_id, title, author, cover_url, description,
                    category, status,
                )
            finally:
                await self.pool.release(conn)
            return True
        except Exception:
            logger.exception("Operation failed")
            logger.exception("Failed to upsert novel info for novel %d", novel_id)
            return False

    # ------------------------------------------------------------------
    # Chapter entries
    # ------------------------------------------------------------------

    async def batch_upsert_chapters(
        self,
        novel_id: int,
        chapters: List[Any],
    ) -> int:
        """
        Batch upsert chapter entries into the chapter table.

        Args:
            novel_id: Novel ID.
            chapters: List of ChapterItem dataclasses or dicts with
                      title, url, index.

        Returns:
            Number of chapters written.
        """
        if not chapters:
            return 0

        conn = await asyncio.wait_for(self.pool.acquire(), timeout=30.0)
        try:
            async with conn.transaction():
                count = 0
                for ch in chapters:
                    title = getattr(ch, 'title', '') or ch.get('title', '')
                    url = getattr(ch, 'url', '') or ch.get('url', '')
                    index = getattr(ch, 'index', 0) or ch.get('index', 0)

                    try:
                        await conn.execute(
                            """INSERT INTO chapter
                               (novel_id, chapter_index, chapter_name, chapter_url,
                                created_at, updated_at)
                               VALUES ($1, $2, $3, $4, NOW(), NOW())
                               ON CONFLICT (novel_id, chapter_url) DO UPDATE SET
                                   chapter_index = EXCLUDED.chapter_index,
                                   chapter_name = EXCLUDED.chapter_name,
                                   updated_at = NOW()""",
                            novel_id, index, title, url,
                        )
                        count += 1
                    except Exception:
            logger.exception("Operation failed")
                        logger.exception(
                            "Failed to upsert chapter: novel=%d index=%d", novel_id, index
                        )
                return count
        finally:
            await self.pool.release(conn)

    async def get_chapter_by_url(
        self,
        novel_id: int,
        chapter_url: str,
    ) -> Optional[Dict[str, Any]]:
        """Look up a chapter by its source URL."""
        conn = await asyncio.wait_for(self.pool.acquire(), timeout=30.0)
        try:
            row = await conn.fetchrow(
                """SELECT chapter_id, novel_id, chapter_index, chapter_name, chapter_url
                   FROM chapter
                   WHERE novel_id = $1 AND chapter_url = $2""",
                novel_id, chapter_url,
            )
            return dict(row) if row else None
        finally:
            await self.pool.release(conn)

    # ------------------------------------------------------------------
    # Chapter content
    # ------------------------------------------------------------------

    async def upsert_chapter_content(
        self,
        chapter_id: int,
        novel_id: int,
        content: str,
        title: str = "",
    ) -> bool:
        """
        Upsert chapter content into the chapter_content table.

        Args:
            chapter_id: Chapter ID.
            novel_id: Novel ID.
            content: Chapter body text.
            title: Chapter title (optional, used if content table stores title).

        Returns:
            True if successful.
        """
        try:
            conn = await asyncio.wait_for(self.pool.acquire(), timeout=30.0)
            try:
                await conn.execute(
                    """INSERT INTO chapter_content
                       (chapter_id, novel_id, content, title, created_at, updated_at)
                       VALUES ($1, $2, $3, $4, NOW(), NOW())
                       ON CONFLICT (chapter_id, novel_id) DO UPDATE SET
                           content = EXCLUDED.content,
                           title = EXCLUDED.title,
                           updated_at = NOW()""",
                    chapter_id, novel_id, content, title,
                )
            finally:
                await self.pool.release(conn)
            return True
        except Exception:
            logger.exception("Operation failed")
            logger.exception(
                "Failed to upsert chapter content: chapter=%d novel=%d", chapter_id, novel_id
            )
            return False

    async def batch_upsert_chapter_contents(
        self,
        entries: List[Dict[str, Any]],
    ) -> int:
        """
        Batch upsert chapter contents in a single transaction.

        Args:
            entries: List of dicts with keys:
                     chapter_id, novel_id, content, title (optional)

        Returns:
            Number of entries written.
        """
        if not entries:
            return 0

        conn = await asyncio.wait_for(self.pool.acquire(), timeout=30.0)
        try:
            async with conn.transaction():
                count = 0
                for entry in entries:
                    try:
                        await conn.execute(
                            """INSERT INTO chapter_content
                               (chapter_id, novel_id, content, title, created_at, updated_at)
                               VALUES ($1, $2, $3, $4, NOW(), NOW())
                               ON CONFLICT (chapter_id, novel_id) DO UPDATE SET
                                   content = EXCLUDED.content,
                                   title = EXCLUDED.title,
                                   updated_at = NOW()""",
                            entry['chapter_id'],
                            entry['novel_id'],
                            entry['content'],
                            entry.get('title', ''),
                        )
                        count += 1
                    except Exception:
            logger.exception("Operation failed")
                        logger.exception("Failed in batch content upsert")
            return count
        finally:
            await self.pool.release(conn)

    # ------------------------------------------------------------------
    # Translation content
    # ------------------------------------------------------------------

    async def update_translation(
        self,
        chapter_id: int,
        novel_id: int,
        target_lang: str,
        translated_text: str,
    ) -> bool:
        """
        Update the ai_trans_content JSONB field for a chapter.

        Args:
            chapter_id: Chapter ID.
            novel_id: Novel ID.
            target_lang: Target language code.
            translated_text: Translated content.

        Returns:
            True if successful.
        """
        try:
            conn = await asyncio.wait_for(self.pool.acquire(), timeout=30.0)
            try:
                await conn.execute(
                    """UPDATE chapter_content
                       SET ai_trans_content = jsonb_set(
                           COALESCE(ai_trans_content, '{}'::jsonb),
                           ARRAY[$1],
                           to_jsonb($2::text),
                           true
                       ),
                       updated_at = NOW()
                       WHERE chapter_id = $3 AND novel_id = $4""",
                    target_lang,
                    translated_text,
                    chapter_id,
                    novel_id,
                )
            finally:
                await self.pool.release(conn)
            return True
        except Exception:
            logger.exception("Operation failed")
            logger.exception(
                "Failed to update translation: chapter=%d lang=%s", chapter_id, target_lang
            )
            return False

    # ------------------------------------------------------------------
    # Batch buffer (for high-throughput scenarios)
    # ------------------------------------------------------------------

    async def buffer_upsert(
        self,
        query: str,
        params: tuple,
    ):
        """
        Add an operation to the batch buffer. Flush when full.

        Args:
            query: The SQL query (parameterized).
            params: Query parameters.
        """
        async with self._batch_lock:
            self._batch_buffer.append((query, params))
            if len(self._batch_buffer) >= self._max_batch_size:
                await self._flush_locked()

    async def flush(self):
        """Flush all buffered operations."""
        async with self._batch_lock:
            await self._flush_locked()

    async def _flush_locked(self):
        """Flush (caller must hold _batch_lock)."""
        if not self._batch_buffer:
            return

        buffer = self._batch_buffer[:]
        self._batch_buffer.clear()

        conn = await asyncio.wait_for(self.pool.acquire(), timeout=30.0)
        try:
            async with conn.transaction():
                for query, params in buffer:
                    try:
                        await conn.execute(query, *params)
                    except Exception:
            logger.exception("Operation failed")
                        logger.exception("Failed in batch flush for query: %s", query[:80])
        finally:
            await self.pool.release(conn)
