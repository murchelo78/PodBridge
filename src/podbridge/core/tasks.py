"""Background task system.

Qt-independent on purpose: business logic and tests never import PySide6.  The UI layer
subscribes with :meth:`TaskManager.subscribe` and marshals updates onto the GUI thread.
"""

from __future__ import annotations

import enum
import itertools
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)


class Cancelled(Exception):
    """Raised inside a task when its cancel token is set."""


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise Cancelled()


class TaskState(enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def finished(self) -> bool:
        return self in (TaskState.SUCCEEDED, TaskState.FAILED, TaskState.CANCELLED)


@dataclass
class TaskInfo:
    id: int
    name: str
    state: TaskState = TaskState.PENDING
    progress: float | None = None  # 0..1, None = indeterminate
    message: str = ""
    error: str | None = None
    started_at: float | None = None
    finished_at: float | None = None
    result: Any = field(default=None, repr=False)


class TaskContext:
    """Handed to the task function: cancellation + progress reporting."""

    def __init__(self, info: TaskInfo, token: CancelToken, notify: Callable[[TaskInfo], None]):
        self.token = token
        self._info = info
        self._notify = notify

    def report(self, progress: float | None = None, message: str | None = None) -> None:
        self.token.raise_if_cancelled()
        if progress is not None:
            self._info.progress = max(0.0, min(1.0, progress))
        if message is not None:
            self._info.message = message
        self._notify(self._info)


class TaskHandle:
    def __init__(self, info: TaskInfo, token: CancelToken, future: Future[Any]):
        self.info = info
        self.token = token
        self._future = future

    def cancel(self) -> None:
        self.token.cancel()

    def wait(self, timeout: float | None = None) -> TaskInfo:
        try:
            self._future.result(timeout)
        except Exception:  # state already recorded in info
            pass
        return self.info


Listener = Callable[[TaskInfo], None]


class TaskManager:
    def __init__(self, max_workers: int = 3) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="task")
        self._ids = itertools.count(1)
        self._listeners: list[Listener] = []
        self._tasks: dict[int, TaskInfo] = {}
        self._tokens: dict[int, CancelToken] = {}
        self._lock = threading.Lock()

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def tasks(self) -> list[TaskInfo]:
        with self._lock:
            return list(self._tasks.values())

    def _notify(self, info: TaskInfo) -> None:
        for listener in list(self._listeners):
            try:
                listener(info)
            except Exception:
                log.exception("task listener failed")

    def submit(self, name: str, fn: Callable[[TaskContext], Any]) -> TaskHandle:
        info = TaskInfo(id=next(self._ids), name=name)
        token = CancelToken()
        with self._lock:
            self._tasks[info.id] = info
            self._tokens[info.id] = token
        ctx = TaskContext(info, token, self._notify)

        def run() -> Any:
            if token.cancelled:
                info.state = TaskState.CANCELLED
                info.finished_at = time.time()
                self._notify(info)
                return None
            info.state = TaskState.RUNNING
            info.started_at = time.time()
            self._notify(info)
            try:
                result = fn(ctx)
            except Cancelled:
                info.state = TaskState.CANCELLED
            except Exception as exc:
                log.exception("task %r failed", name)
                info.state = TaskState.FAILED
                info.error = f"{type(exc).__name__}: {exc}"
            else:
                info.state = TaskState.SUCCEEDED
                info.progress = 1.0
                info.result = result
            info.finished_at = time.time()
            self._notify(info)
            return info.result

        handle = TaskHandle(info, token, self._executor.submit(run))
        self._notify(info)
        return handle

    def cancel(self, task_id: int) -> None:
        with self._lock:
            token = self._tokens.get(task_id)
        if token is not None:
            token.cancel()

    def shutdown(self, cancel: bool = True) -> None:
        if cancel:
            with self._lock:
                for token in self._tokens.values():
                    token.cancel()
        self._executor.shutdown(wait=False, cancel_futures=True)
