"""Terminal presentation for managed command progress."""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Never, TextIO

from tqdm import tqdm

from cveta2.composition.managed import ProgressEvent, observe_command_progress


def _write_stage(stream: TextIO, event: ProgressEvent, depth: int) -> None:
    ending = event.status in {"finished", "failed", "interrupted"}
    if (
        event.status in {"waiting", "failed", "interrupted"}
        or (event.status == "started" and depth == 1)
        or (event.total is not None and ending)
    ):
        count = "" if event.total is None else f" · {event.completed}/{event.total}"
        stream.write(f"{event.stage}{count} · {event.status} ({event.elapsed:.1f}s)\n")
        stream.flush()


def _active_stage(stack: list[ProgressEvent]) -> ProgressEvent:
    active = stack[-1]
    for stage in reversed(stack):
        if stage.total is not None:
            return replace(active, total=stage.total, completed=stage.completed)
    return active


def _refresh(bar: "tqdm[Never]", active: ProgressEvent, *, advanced: bool) -> None:
    bar.total = active.total
    bar.bar_format = "{desc}" if active.total is None else "{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt}"
    label = f"{active.stage} ({active.elapsed:.1f}s)" if active.total is None else active.stage
    bar.set_description_str(label, refresh=False)
    if advanced:
        bar.update(active.completed - bar.n)
        if active.completed == active.total:
            bar.refresh()
    else:
        bar.n = active.completed
        bar.last_print_n = active.completed
        bar.refresh()


@contextmanager
def command_progress() -> Iterator[None]:
    """Route managed progress to the command's original stdout."""
    stream = sys.stdout
    interactive = stream.isatty()
    stack: list[ProgressEvent] = []
    bar: tqdm[Never] | None = None

    def render(event: ProgressEvent) -> None:
        nonlocal bar
        if event.status == "started":
            stack.append(event)
        else:
            stack[-1] = event
        ending = event.status in {"finished", "failed", "interrupted"}
        if not interactive:
            _write_stage(stream, event, len(stack))
        if ending:
            stack.pop()
        if not interactive:
            return
        if not stack:
            if bar is not None:
                bar.close()
                bar = None
            return
        active = _active_stage(stack)
        if bar is None:
            bar = tqdm(file=stream, leave=False, dynamic_ncols=True, bar_format="{desc}", desc=active.stage)
        _refresh(bar, active, advanced=event.status == "advanced")

    try:
        with observe_command_progress(render):
            yield
    finally:
        if bar is not None:
            bar.close()
