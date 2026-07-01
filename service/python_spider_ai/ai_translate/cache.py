"""
Translation cache manager with two-level caching:
L1: In-memory OrderedDict LRU cache with TTL
L2: PostgreSQL translation_cache table
"""

import hashlib
import time
import asyncio
from collections import OrderedDict
from typing import Optional, Dict, Any, Tuple


class MemCache:
    """Thread-safe in-memory LRU cache with TTL for translation results."""

    def __init__(self, max_size: int = 2000, ttl_seconds: int = 3600):
        self._cache: OrderedDict[str, Tuple[str, float]] = OrderedDict()
        self._max_size = max_size
        self._ttl = ttl_seconds
        self._hits = 0
        self._misses = 0
        # Thread-safety: In asyncio's single-threaded cooperative model, get()/set()
        # have zero await points, making them effectively atomic per coroutine.
        # The _lock is retained for future-proofing if methods ever add I/O.
        self._lock = asyncio.Lock()

    def _make_key(self, source_hash: str, target_lang: str, terms_hash: str = "") -> str:
        if terms_hash:
            return f"{source_hash}:{target_lang}:{terms_hash}"
        return f"{source_hash}:{target_lang}"

    def get(self, source_hash: str, target_lang: str, terms_hash: str = "") -> Optional[str]:
        """Get cached translation if present and not expired. Atomic in asyncio (no awaits)."""
        key = self._make_key(source_hash, target_lang, terms_hash)
        if key not in self._cache:
            self._misses += 1
            return None

        value, expiry = self._cache[key]
        if time.monotonic() > expiry:
            del self._cache[key]
            self._misses += 1
            return None

        self._cache.move_to_end(key)
        self._hits += 1
        return value

    def set(self, source_hash: str, target_lang: str, translated_text: str, terms_hash: str = ""):
        """Store translation in cache. Atomic in asyncio (no awaits)."""
        key = self._make_key(source_hash, target_lang, terms_hash)
        expiry = time.monotonic() + self._ttl

        if key in self._cache:
            del self._cache[key]
        elif len(self._cache) >= self._max_size:
            self._cache.popitem(last=False)

        self._cache[key] = (translated_text, expiry)

    def clear(self):
        """Clear all cached entries."""
        self._cache.clear()
        self._hits = 0
        self._misses = 0

    def stats(self) -> Dict[str, Any]:
        """Return cache statistics."""
        total = self._hits + self._misses
        hit_rate = (self._hits / total * 100) if total > 0 else 0.0
        now = time.monotonic()
        expired = sum(1 for _, (_, exp) in self._cache.items() if now > exp)
        return {
            "entries": len(self._cache),
            "max_size": self._max_size,
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate_pct": round(hit_rate, 2),
            "expired_entries": expired,
            "ttl_seconds": self._ttl,
        }


class TranslationCacheManager:
    """Two-level translation cache: memory (L1) + PostgreSQL (L2)."""

    def __init__(self, mem_max_size: int = 2000, mem_ttl_seconds: int = 3600):
        self.mem_cache = MemCache(max_size=mem_max_size, ttl_seconds=mem_ttl_seconds)

    @staticmethod
    def hash_source(text: str) -> str:
        """Create a SHA-256 hash of normalized source text."""
        normalized = text.strip().replace('\r\n', '\n').replace('\r', '\n')
        return hashlib.sha256(normalized.encode('utf-8')).hexdigest()

    async def lookup(
        self,
        db_pool,
        source_text: str,
        target_lang: str,
        terms_hash: str = "",
    ) -> Optional[str]:
        """
        Look up translation in L1 (memory) then L2 (database).

        Args:
            db_pool: asyncpg connection pool.
            source_text: The original source text.
            target_lang: Target language code.
            terms_hash: Terminology version hash for cache invalidation.

        Returns:
            Cached translated text, or None if not found.
        """
        source_hash = self.hash_source(source_text)

        # L1: memory cache
        result = self.mem_cache.get(source_hash, target_lang, terms_hash)
        if result is not None:
            return result

        # L2: database cache
        result = await db_cache_lookup(db_pool, source_hash, target_lang, terms_hash)
        if result is not None:
            # Populate L1
            self.mem_cache.set(source_hash, target_lang, result, terms_hash)

        return result

    async def store(
        self,
        db_pool,
        source_text: str,
        source_lang: str,
        target_lang: str,
        translated_text: str,
        terms_hash: str = "",
    ):
        """Store translation in both L1 and L2 caches."""
        source_hash = self.hash_source(source_text)

        # L1
        self.mem_cache.set(source_hash, target_lang, translated_text, terms_hash)

        # L2
        await db_cache_write(
            db_pool, source_hash, source_lang, target_lang,
            source_text, translated_text, terms_hash,
        )

    def clear_mem_cache(self):
        """Clear the in-memory cache."""
        self.mem_cache.clear()

    def get_cache_stats(self) -> Dict[str, Any]:
        """Get memory cache statistics."""
        return self.mem_cache.stats()


async def db_cache_lookup(
    db_pool,
    source_hash: str,
    target_lang: str,
    terms_hash: str = "",
) -> Optional[str]:
    """
    Look up a translation in the PostgreSQL translation_cache table.

    Args:
        db_pool: asyncpg connection pool.
        source_hash: SHA-256 hash of normalized source text.
        target_lang: Target language code.
        terms_hash: Terminology version hash for cache invalidation.

    Returns:
        Cached translated text or None.
    """
    # Combine source_hash with terms_hash for terminology-aware caching
    db_source_hash = f"{source_hash}:{terms_hash}" if terms_hash else source_hash
    try:
        conn = await asyncio.wait_for(db_pool.acquire(), timeout=30.0)
        try:
            row = await conn.fetchrow(
                """SELECT translated_text FROM translation_cache
                   WHERE source_hash = $1
                     AND target_lang = $2
                     AND (expires_at IS NULL OR expires_at > NOW())
                   LIMIT 1""",
                db_source_hash,
                target_lang,
            )
            if row:
                return row['translated_text']
        finally:
            await db_pool.release(conn)
    except Exception:
        # If DB is unavailable, gracefully degrade
        pass
    return None


async def db_cache_write(
    db_pool,
    source_hash: str,
    source_lang: str,
    target_lang: str,
    source_text: str,
    translated_text: str,
    terms_hash: str = "",
):
    """
    Write a translation to the PostgreSQL translation_cache table.
    Uses ON CONFLICT UPSERT for idempotency.

    Args:
        db_pool: asyncpg connection pool.
        source_hash: SHA-256 hash of normalized source text.
        source_lang: Source language code.
        target_lang: Target language code.
        source_text: The original source text.
        translated_text: The translated text.
        terms_hash: Terminology version hash for cache invalidation.
    """
    # Combine source_hash with terms_hash for terminology-aware caching
    db_source_hash = f"{source_hash}:{terms_hash}" if terms_hash else source_hash
    try:
        conn = await asyncio.wait_for(db_pool.acquire(), timeout=30.0)
        try:
            await conn.execute(
                """INSERT INTO translation_cache
                   (source_hash, source_lang, target_lang, source_text,
                    translated_text, created_at, expires_at)
                   VALUES ($1, $2, $3, $4, $5, NOW(),
                           NOW() + INTERVAL '30 days')
                   ON CONFLICT (source_hash, target_lang) DO UPDATE SET
                       translated_text = EXCLUDED.translated_text,
                       created_at = NOW(),
                       expires_at = NOW() + INTERVAL '30 days'""",
                db_source_hash,
                source_lang,
                target_lang,
                source_text,
                translated_text,
            )
        finally:
            await db_pool.release(conn)
    except Exception:
        # Gracefully degrade if DB unavailable
        pass
