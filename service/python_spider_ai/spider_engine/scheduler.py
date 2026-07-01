"""
CrawlScheduler: Manages spider task scheduling with periodic checks,
concurrency control, and task queue management.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_PENDING_TASKS = 5000


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RETRYING = "retrying"


class TaskPriority(int, Enum):
    HIGH = 1
    NORMAL = 2
    LOW = 3


@dataclass(order=True)
class CrawlTask:
    """A single crawl task with priority and scheduling info."""
    priority: int
    task_id: str = field(compare=False)
    novel_id: int = field(compare=False)
    site_id: int = field(compare=False)
    url: str = field(compare=False)
    task_type: str = field(compare=False)  # "novel_info", "catalog", "chapter"
    status: TaskStatus = field(compare=False, default=TaskStatus.PENDING)
    created_at: float = field(compare=False, default_factory=time.time)
    scheduled_at: Optional[float] = field(compare=False, default=None)
    started_at: Optional[float] = field(compare=False, default=None)
    completed_at: Optional[float] = field(compare=False, default=None)
    retry_count: int = field(compare=False, default=0)
    max_retries: int = field(compare=False, default=3)
    error_message: str = field(compare=False, default="")
    metadata: Dict[str, Any] = field(compare=False, default_factory=dict)


@dataclass
class CrawlSchedule:
    """Periodic check configuration for a novel/site."""
    schedule_id: str
    novel_id: int
    site_id: int
    check_interval_seconds: int  # How often to check for updates
    last_check: Optional[float] = None
    next_check: Optional[float] = None
    enabled: bool = True
    task_type: str = "catalog"  # What to check


class CrawlScheduler:
    """
    Centralized crawl scheduler with:

    - Priority-based task queue
    - Concurrency control (max_concurrent_tasks)
    - Periodic check scheduling
    - Task lifecycle management (pending -> running -> completed/failed)
    - Retry with exponential backoff
    - Graceful shutdown support
    """

    def __init__(
        self,
        max_concurrent_tasks: int = 5,
        default_delay: float = 0.2,
        max_retries: int = 3,
    ):
        self.max_concurrent_tasks = max_concurrent_tasks
        self.default_delay = default_delay
        self.max_retries = max_retries

        # Task queues
        self._pending_tasks: List[CrawlTask] = []  # Sorted by priority then creation time
        self._running_tasks: Dict[str, CrawlTask] = {}
        self._schedules: Dict[str, CrawlSchedule] = {}
        self._completed_count = 0
        self._failed_count = 0

        # Control
        self._running = False
        self._lock = asyncio.Lock()
        self._schedule_lock = asyncio.Lock()
        self._semaphore = asyncio.Semaphore(max_concurrent_tasks)

        # Task handler registry
        self._handlers: Dict[str, Callable] = {}

        # Track active periodic schedule IDs to prevent duplicates
        self._active_periodic_ids: set = set()

    # ------------------------------------------------------------------
    # Task management
    # ------------------------------------------------------------------

    async def submit_task(self, task: CrawlTask) -> str:
        """Submit a task to the pending queue. Rejects if queue is at capacity."""
        async with self._lock:
            if len(self._pending_tasks) >= MAX_PENDING_TASKS:
                logger.error(
                    "Max pending tasks (%d) reached, rejecting task %s (type=%s url=%s)",
                    MAX_PENDING_TASKS, task.task_id, task.task_type, task.url,
                )
                return task.task_id

            task.status = TaskStatus.PENDING
            task.created_at = time.time()
            self._pending_tasks.append(task)
            # Keep sorted by priority (lower number = higher priority)
            self._pending_tasks.sort(key=lambda t: (t.priority, t.created_at))
            logger.info("Task %s submitted: type=%s url=%s", task.task_id, task.task_type, task.url)
        return task.task_id

    async def submit_tasks(self, tasks: List[CrawlTask]) -> List[str]:
        """Submit multiple tasks."""
        task_ids = []
        for task in tasks:
            tid = await self.submit_task(task)
            task_ids.append(tid)
        return task_ids

    async def cancel_task(self, task_id: str) -> bool:
        """Cancel a pending or running task."""
        async with self._lock:
            # Check pending
            for i, task in enumerate(self._pending_tasks):
                if task.task_id == task_id:
                    task.status = TaskStatus.CANCELLED
                    del self._pending_tasks[i]
                    logger.info("Cancelled pending task %s", task_id)
                    return True

            # Check running
            if task_id in self._running_tasks:
                task = self._running_tasks[task_id]
                task.status = TaskStatus.CANCELLED
                del self._running_tasks[task_id]
                logger.info("Cancelled running task %s", task_id)
                return True

        return False

    async def get_task_status(self, task_id: str) -> Optional[TaskStatus]:
        """Get current status of a task."""
        async with self._lock:
            if task_id in self._running_tasks:
                return self._running_tasks[task_id].status
            for task in self._pending_tasks:
                if task.task_id == task_id:
                    return task.status
        return None

    # ------------------------------------------------------------------
    # Schedule management
    # ------------------------------------------------------------------

    async def add_schedule(self, schedule: CrawlSchedule):
        """Add or update a periodic check schedule."""
        async with self._schedule_lock:
            now = time.time()
            schedule.last_check = schedule.last_check or now
            # Enforce minimum check interval to prevent infinite loops
            schedule.check_interval_seconds = max(schedule.check_interval_seconds, 60)
            schedule.next_check = now + schedule.check_interval_seconds
            self._schedules[schedule.schedule_id] = schedule
            logger.info(
                "Schedule %s added: novel=%d interval=%ds",
                schedule.schedule_id, schedule.novel_id, schedule.check_interval_seconds,
            )

    async def remove_schedule(self, schedule_id: str) -> bool:
        """Remove a schedule."""
        async with self._schedule_lock:
            if schedule_id in self._schedules:
                del self._schedules[schedule_id]
                return True
        return False

    async def get_due_schedules(self) -> List[CrawlSchedule]:
        """Get all schedules that are due for execution."""
        async with self._schedule_lock:
            now = time.time()
            due = [
                s for s in self._schedules.values()
                if s.enabled and s.next_check and s.next_check <= now
            ]
            return due

    # ------------------------------------------------------------------
    # Task handler registration
    # ------------------------------------------------------------------

    def register_handler(self, task_type: str, handler: Callable):
        """Register a handler function for a task type."""
        self._handlers[task_type] = handler
        logger.info("Registered handler for task type: %s", task_type)

    # ------------------------------------------------------------------
    # Main scheduler loop
    # ------------------------------------------------------------------

    async def start(self):
        """Start the scheduler main loop and periodic check loop."""
        self._running = True

        # Start the periodic check loop
        asyncio.create_task(self._periodic_loop())

        # Start the task dispatch loop
        asyncio.create_task(self._dispatch_loop())

        logger.info(
            "CrawlScheduler started (max_concurrent=%d, default_delay=%.1fs)",
            self.max_concurrent_tasks, self.default_delay,
        )

    async def stop(self):
        """Graceful shutdown."""
        logger.info("Stopping CrawlScheduler...")
        self._running = False

        # Wait for running tasks to complete (with timeout)
        timeout = 30
        start = time.time()
        while self._running_tasks and (time.time() - start) < timeout:
            await asyncio.sleep(0.5)

        if self._running_tasks:
            logger.warning(
                "%d tasks still running after %.1fs timeout, force-stopping",
                len(self._running_tasks), timeout,
            )
            async with self._lock:
                self._running_tasks.clear()

        logger.info("CrawlScheduler stopped")

    async def _dispatch_loop(self):
        """Main dispatch loop: pick tasks from pending queue and execute."""
        while self._running:
            task = None
            async with self._lock:
                if self._pending_tasks:
                    task = self._pending_tasks.pop(0)

            if task is None:
                await asyncio.sleep(0.5)
                continue

            # Check concurrency
            async with self._semaphore:
                if not self._running:
                    break

                # Launch task
                asyncio.create_task(self._execute_task(task))

            # Small delay between dispatches
            await asyncio.sleep(self.default_delay)

    async def _execute_task(self, task: CrawlTask):
        """Execute a single crawl task."""
        task.status = TaskStatus.RUNNING
        task.started_at = time.time()

        async with self._lock:
            self._running_tasks[task.task_id] = task

        handler = self._handlers.get(task.task_type)
        if handler is None:
            logger.error("No handler registered for task type: %s", task.task_type)
            await self._handle_task_failure(task, f"No handler for type: {task.task_type}")
            return

        try:
            logger.info("Executing task %s: %s %s", task.task_id, task.task_type, task.url)
            await handler(task)

            task.status = TaskStatus.COMPLETED
            task.completed_at = time.time()
            async with self._lock:
                self._completed_count += 1
            logger.info(
                "Task %s completed in %.1fs",
                task.task_id, task.completed_at - task.started_at,
            )

        except asyncio.CancelledError:
            task.status = TaskStatus.CANCELLED
            logger.info("Task %s cancelled", task.task_id)

        except Exception as e:
            logger.error("Task %s failed: %s", task.task_id, e)
            await self._handle_task_failure(task, str(e))

        finally:
            # Clear periodic tracking if this was a periodic task
            periodic_schedule_id = task.metadata.get('periodic_schedule_id')
            if periodic_schedule_id:
                self._active_periodic_ids.discard(periodic_schedule_id)

            async with self._lock:
                self._running_tasks.pop(task.task_id, None)

    async def _handle_task_failure(self, task: CrawlTask, error: str):
        """Handle task failure with retry logic."""
        task.retry_count += 1
        task.error_message = error

        if task.retry_count <= task.max_retries:
            logger.info(
                "Retrying task %s (attempt %d/%d)",
                task.task_id, task.retry_count, task.max_retries,
            )
            task.status = TaskStatus.RETRYING
            # Exponential backoff
            backoff = min(2 ** task.retry_count, 60)
            await asyncio.sleep(backoff)
            task.status = TaskStatus.PENDING
            async with self._lock:
                self._pending_tasks.append(task)
                self._pending_tasks.sort(key=lambda t: (t.priority, t.created_at))
        else:
            task.status = TaskStatus.FAILED
            task.completed_at = time.time()
            async with self._lock:
                self._failed_count += 1
            logger.error(
                "Task %s permanently failed after %d retries: %s",
                task.task_id, task.retry_count, error,
            )

    async def _periodic_loop(self):
        """Periodic check loop: scan schedules and create tasks for due checks."""
        while self._running:
            try:
                due_schedules = await self.get_due_schedules()
                now = time.time()

                for schedule in due_schedules:
                    # Skip if a task for this schedule is already active
                    if schedule.schedule_id in self._active_periodic_ids:
                        logger.debug(
                            "Skipping periodic schedule %s: task already active",
                            schedule.schedule_id,
                        )
                        schedule.last_check = now
                        schedule.next_check = now + schedule.check_interval_seconds
                        continue

                    task = CrawlTask(
                        priority=TaskPriority.NORMAL,
                        task_id=f"{schedule.schedule_id}_{int(now)}",
                        novel_id=schedule.novel_id,
                        site_id=schedule.site_id,
                        url="",  # URL will be resolved from DB
                        task_type=schedule.task_type,
                        metadata={'periodic_schedule_id': schedule.schedule_id},
                    )
                    await self.submit_task(task)

                    # Track this schedule as having an active periodic task
                    self._active_periodic_ids.add(schedule.schedule_id)

                    schedule.last_check = now
                    schedule.next_check = now + schedule.check_interval_seconds
                    logger.debug(
                        "Periodic check triggered for schedule %s", schedule.schedule_id,
                    )

            except Exception:
                logger.exception("Error in periodic check loop")

            await asyncio.sleep(10)  # Check every 10 seconds

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------

    async def get_stats(self) -> Dict[str, Any]:
        """Return scheduler statistics."""
        async with self._lock:
            return {
                'pending_tasks': len(self._pending_tasks),
                'running_tasks': len(self._running_tasks),
                'completed_count': self._completed_count,
                'failed_count': self._failed_count,
                'max_concurrent': self.max_concurrent_tasks,
                'running': self._running,
                'schedules': len(self._schedules),
            }
