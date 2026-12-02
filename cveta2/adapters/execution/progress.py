"""Flushed progress and elapsed-time updates for opaque managed operations."""

import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic
from typing import Literal

type Status = Literal["started", "waiting", "finished", "failed", "interrupted"]


@dataclass(frozen=True)
class ProgressEvent:
    """One observation of a stage, with elapsed wall time in seconds."""

    stage: str
    status: Status
    elapsed: float


def _stderr(event: ProgressEvent) -> None:
    stream = sys.stderr
    end = "\r" if stream.isatty() and event.status == "waiting" else "\n"
    stream.write(f"{event.stage} · {event.status} ({event.elapsed:.1f}s){end}")
    stream.flush()


type Observer = Callable[[ProgressEvent], None]
_settings: ContextVar[tuple[Observer, float]] = ContextVar("managed_progress", default=(_stderr, 10.0))


@contextmanager
def observe_progress(observer: Observer = _stderr, *, interval: float = 10.0) -> Iterator[None]:
    """Route managed progress in this context to a caller-supplied observer."""
    if interval <= 0:
        msg = "Progress interval must be positive"
        raise ValueError(msg)
    token = _settings.set((observer, interval))
    try:
        yield
    finally:
        _settings.reset(token)


class _Reporter:
    def __init__(self) -> None:
        self.observer, self.interval = _settings.get()
        self.stages: list[tuple[str, float]] = []
        self.lock = threading.RLock()
        self.stop = threading.Event()

    def emit(self, status: Status) -> None:
        stage, start = self.stages[-1]
        self.observer(ProgressEvent(stage, status, monotonic() - start))

    def tick(self) -> None:
        while not self.stop.wait(self.interval):
            with self.lock:
                if self.stages:
                    self.emit("waiting")


_current: ContextVar[_Reporter | None] = ContextVar("active_managed_progress", default=None)


@contextmanager
def _reporting() -> Iterator[_Reporter]:
    reporter = _Reporter()
    token = _current.set(reporter)
    worker = threading.Thread(target=reporter.tick, name="cveta2-progress", daemon=True)
    worker.start()
    try:
        yield reporter
    finally:
        reporter.stop.set()
        worker.join()
        _current.reset(token)


@contextmanager
def phase(stage: str) -> Iterator[None]:
    """Announce a stage and keep its active inner operation visible while blocked."""
    current = _current.get()
    with nullcontext(current) if current else _reporting() as reporter:
        with reporter.lock:
            reporter.stages.append((stage, monotonic()))
            reporter.emit("started")
        status: Status = "finished"
        try:
            yield
        except (KeyboardInterrupt, SystemExit):
            status = "interrupted"
            raise
        except BaseException:
            status = "failed"
            raise
        finally:
            with reporter.lock:
                reporter.emit(status)
                reporter.stages.pop()
