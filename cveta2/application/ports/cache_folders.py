"""Run-scoped shared cache folder contract owned by the application."""

from pathlib import Path
from typing import Literal, Protocol


class CacheFolders(Protocol):
    """The shared cache folders of one command and which of them can be used right now.

    One instance lives for one command. A folder that fails as a whole is
    switched off for the rest of the run, so later reads and writes skip it.
    """

    @property
    def roots(self) -> tuple[Path, ...]:
        """Return every configured folder in list order, spelled as configured."""
        ...

    def readable(self) -> tuple[Path, ...]:
        """Return the enabled folders that can be read, in list order."""
        ...

    def writable(self) -> tuple[Path, ...]:
        """Return the enabled folders that can be written, in list order."""
        ...

    def require(self, *, write: bool) -> None:
        """Raise ``CacheFoldersUnavailableError`` when no folder can be read (or written)."""
        ...

    def record_error(
        self,
        root: Path,
        error: OSError,
        directory: Path,
        *,
        stale: bool = False,
        action: Literal["write", "read"] = "write",
    ) -> None:
        """Report a failed read or write below *root*; a folder-level error switches the folder off.

        *action* says which of the two failed, so the warning of one path names it.
        """
        ...

    def recheck(self) -> tuple[Path, ...]:
        """Enable the folders that are usable again and return those still not writable."""
        ...
