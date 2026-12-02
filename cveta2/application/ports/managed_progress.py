"""Stage reporting used by managed dataset file and service operations."""

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import Protocol

type Phase = Callable[[str], AbstractContextManager[object]]


class CountedPhase(Protocol):
    """Report completed items within an optionally bounded stage."""

    def __call__(self, stage: str, total: int | None = None, /) -> AbstractContextManager[Callable[[], None]]:
        """Enter the stage and return its completion counter."""
        ...


def silent_phase(_stage: str, _total: int | None = None, /) -> AbstractContextManager[Callable[[], None]]:
    """Allow file and service adapters to run without an installed observer."""
    return nullcontext(lambda: None)
