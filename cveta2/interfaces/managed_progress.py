"""Terminal presentation for managed command progress."""

import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from time import monotonic
from typing import Never, TextIO

from tqdm import tqdm
from tqdm.utils import disp_len, disp_trim

from cveta2.composition.managed import ProgressEvent, observe_command_progress

_ENDINGS = frozenset({"finished", "failed", "interrupted"})
_COUNTED = "{desc}: {percentage:3.0f}%|{bar}| {n_fmt}/{total_fmt}"
_BAR_WIDTH = 10


def _summary(event: ProgressEvent) -> str:
    count = "" if event.total is None else f" · {event.completed}/{event.total}"
    return f"{event.stage}{count} · {event.status} ({event.elapsed:.1f}s)"


def _write_stage(stream: TextIO, event: ProgressEvent, depth: int) -> None:
    if (
        event.status in {"waiting", "failed", "interrupted"}
        or (event.status == "started" and depth == 1)
        or (event.total is not None and event.status in _ENDINGS)
    ):
        stream.write(_summary(event) + "\n")
        stream.flush()


def _active_stage(stack: list[tuple[ProgressEvent, float]]) -> ProgressEvent:
    """Describe the innermost stage with its current elapsed time and the nearest counter."""
    latest, seen = stack[-1]
    active = replace(latest, elapsed=latest.elapsed + monotonic() - seen)
    for stage, _ in reversed(stack):
        if stage.total is not None:
            return replace(active, total=stage.total, completed=stage.completed)
    return active


def _label(active: ProgressEvent, width: int | None) -> str:
    """Shorten a long stage name so that its timer and counter stay on the screen."""
    timer = f" ({active.elapsed:.1f}s)"
    if not width:
        # A stream or a terminal without a window size gives no limit to fit.
        return active.stage + timer
    counter = 0 if active.total is None else len(f": 100%|| {active.total}/{active.total}") + _BAR_WIDTH
    room = max(width - len(timer) - counter, 1)
    stage = active.stage if disp_len(active.stage) <= room else disp_trim(active.stage, room - 1) + "…"
    return stage + timer


def _refresh(bar: "tqdm[Never]", active: ProgressEvent, *, advanced: bool) -> None:
    bar.total = active.total
    bar.bar_format = "{desc}" if active.total is None else _COUNTED
    bar.set_description_str(_label(active, bar.format_dict["ncols"]), refresh=False)
    if advanced:
        bar.update(active.completed - bar.n)
        if active.completed == active.total:
            bar.refresh()
    else:
        bar.n = active.completed
        bar.last_print_n = active.completed
        bar.refresh()


def _lines(stream: TextIO) -> Callable[[ProgressEvent], None]:
    """Write redirected progress as flushed lines."""
    depth = 0

    def render(event: ProgressEvent) -> None:
        nonlocal depth
        depth += event.status == "started"
        _write_stage(stream, event, depth)
        depth -= event.status in _ENDINGS

    return render


class _TerminalLine:
    """Redraw one terminal line for the innermost running stage."""

    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        # A stage restored after its inner step has kept running since its own last event.
        self.stack: list[tuple[ProgressEvent, float]] = []
        self.bar: tqdm[Never] | None = None

    def __call__(self, event: ProgressEvent) -> None:
        if event.status == "started":
            self.stack.append((event, monotonic()))
        elif event.status in _ENDINGS:
            self.stack.pop()
            if event.total is not None:
                # The bar is erased on exit, so the totals of counted work stay as a line above it.
                tqdm.write(_summary(event), file=self.stream)
        else:
            self.stack[-1] = event, monotonic()
        if not self.stack:
            self.close()
            return
        active = _active_stage(self.stack)
        if self.bar is None:
            # The bar starts empty: tqdm would draw a given name before it is shortened to the screen.
            self.bar = tqdm(file=self.stream, leave=False, dynamic_ncols=True, bar_format="{desc}")
        _refresh(self.bar, active, advanced=event.status == "advanced")

    def close(self) -> None:
        if self.bar is not None:
            self.bar.close()
            self.bar = None


@contextmanager
def command_progress() -> Iterator[None]:
    """Route managed progress to the command's original stdout."""
    stream = sys.stdout
    terminal = _TerminalLine(stream) if stream.isatty() else None
    try:
        with observe_command_progress(terminal or _lines(stream)):
            yield
    finally:
        if terminal is not None:
            terminal.close()
