"""Stage reporting used by managed dataset file and service operations."""

from collections.abc import Callable
from contextlib import AbstractContextManager

type Phase = Callable[[str], AbstractContextManager[object]]
