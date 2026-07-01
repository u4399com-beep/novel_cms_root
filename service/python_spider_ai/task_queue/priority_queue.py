"""
TranslationTaskQueue: Redis-backed priority queue for translation tasks.

Uses Redis sorted sets for priority-based task ordering.
Higher priority values result in earlier processing.
"""

import asyncio
import json
import logging
from typing import Any, Dict, List, Optional

import redis.asyncio as aioredis

logger = logging.getLogger(__name__)

MAX_QUEUE_SIZE = 10000


class TranslationTaskQueue:
    """
    Redis-backed priority queue for AI translation tasks.

    Tasks are stored in a Redis sorted set where the score represents
    priority (negative for descending order, so higher priority pops first).
    """

    def __init__(
        self,
        redis_client: aioredis.Redis,
        queue_key: str = "translation:queue",
    ):
        """
        Args:
            redis_client: Async Redis client.
            queue_key: Redis key for the sorted set.
        """
        self.redis = redis_client
        self.queue_key = queue_key

    async def push(
        self,
        task: Dict[str, Any],
        priority: int = 0,
    ) -> bool:
        """
        Push a task onto the priority queue.

        Args:
            task: Task dict with translation parameters.
            priority: Higher values = higher priority (0 = normal).

        Returns:
            True if pushed successfully.
        """
        try:
            # Reject if queue is at capacity
            current_size = await self.redis.zcard(self.queue_key)
            if current_size >= MAX_QUEUE_SIZE:
                logger.error(
                    "Translation queue full (%d/%d), rejecting task for chapter %s",
                    current_size, MAX_QUEUE_SIZE, task.get('chapter_id'),
                )
                return False

            data = json.dumps(task, ensure_ascii=False)
            # Negate priority so higher priority values pop first
            # (BZPOPMIN returns smallest score first)
            score = -priority
            await self.redis.zadd(self.queue_key, {data: score})
            logger.debug("Pushed task to queue (priority=%d): %s", priority, task.get('chapter_id'))
            return True
        except Exception:
            logger.exception("Failed to push task to Redis queue")
            return False

    async def push_batch(
        self,
        tasks: List[Dict[str, Any]],
        priority: int = 0,
    ) -> int:
        """
        Push multiple tasks with the same priority.

        Returns:
            Number of tasks pushed.
        """
        count = 0
        mapping = {}
        for task in tasks:
            data = json.dumps(task, ensure_ascii=False)
            mapping[data] = -priority
            count += 1

        if mapping:
            try:
                await self.redis.zadd(self.queue_key, mapping)
            except Exception:
                logger.exception("Failed to push batch to Redis queue")
                return 0

        return count

    async def pop(
        self,
        timeout: float = 5.0,
    ) -> Optional[Dict[str, Any]]:
        """
        Pop the highest-priority task from the queue (blocking).

        Args:
            timeout: Maximum seconds to block waiting for a task.

        Returns:
            Task dict or None if timeout.
        """
        try:
            result = await self.redis.bzpopmin(
                self.queue_key, timeout=int(timeout)
            )
            if result is None:
                return None

            # result is (key, member, score) as bytes
            _, data, _ = result
            task = json.loads(data.decode('utf-8'))
            return task
        except Exception:
            logger.exception("Failed to pop from Redis queue")
            return None

    async def pop_nowait(self) -> Optional[Dict[str, Any]]:
        """
        Non-blocking pop: return immediately if queue is empty.

        Returns:
            Task dict or None.
        """
        try:
            # ZPOPMIN returns the member with the smallest score
            results = await self.redis.zpopmin(self.queue_key, count=1)
            if not results:
                return None

            # results is [(member, score), ...] as bytes
            data = results[0][0]
            task = json.loads(data.decode('utf-8'))
            return task
        except Exception:
            logger.exception("Failed to pop from Redis queue")
            return None

    async def peek(self) -> Optional[Dict[str, Any]]:
        """
        Peek at the highest-priority task without removing it.

        Returns:
            Task dict or None.
        """
        try:
            # ZRANGE with scores, limit 1
            results = await self.redis.zrange(
                self.queue_key, 0, 0, withscores=True
            )
            if not results:
                return None

            data = results[0][0]
            task = json.loads(data.decode('utf-8'))
            return task
        except Exception:
            return None

    async def length(self) -> int:
        """Return the number of pending tasks in the queue."""
        try:
            return await self.redis.zcard(self.queue_key)
        except Exception:
            return 0

    async def remove(
        self,
        match_fn=None,
    ) -> int:
        """
        Remove tasks matching a condition. Not efficient for large queues.

        Args:
            match_fn: Callable that takes a task dict and returns True to remove.

        Returns:
            Number of tasks removed.
        """
        if match_fn is None:
            return 0

        try:
            # Get all tasks (use ZRANGE to avoid blocking)
            all_tasks = await self.redis.zrange(self.queue_key, 0, -1)
            removed = 0
            for data in all_tasks:
                task = json.loads(data.decode('utf-8'))
                if match_fn(task):
                    await self.redis.zrem(self.queue_key, data)
                    removed += 1
            return removed
        except Exception:
            logger.exception("Failed to remove tasks from queue")
            return 0

    async def clear(self) -> bool:
        """Remove all tasks from the queue."""
        try:
            await self.redis.delete(self.queue_key)
            return True
        except Exception:
            return False

    async def get_all(self) -> List[Dict[str, Any]]:
        """
        Get all tasks in the queue ordered by priority (highest first).

        Note: Not suitable for very large queues.
        """
        try:
            results = await self.redis.zrange(self.queue_key, 0, -1)
            return [json.loads(data.decode('utf-8')) for data in results]
        except Exception:
            return []

    async def stats(self) -> Dict[str, Any]:
        """Return queue statistics."""
        try:
            length = await self.length()
            peek = await self.peek()
            return {
                'queue_key': self.queue_key,
                'pending_tasks': length,
                'next_chapter_id': peek.get('chapter_id') if peek else None,
                'next_target_lang': peek.get('target_lang') if peek else None,
            }
        except Exception:
            return {'queue_key': self.queue_key, 'error': 'unavailable'}
