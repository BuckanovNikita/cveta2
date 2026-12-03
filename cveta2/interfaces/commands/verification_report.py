"""Shared console and durable diagnostics for verification commands."""

import os
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import mkstemp
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cveta2.domain.errors import Cveta2Error
from cveta2.domain.verification.models import REPAIR_CODES
from cveta2.interfaces.diagnostics import validation_diagnostic

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import IO

    from cveta2.domain.verification.models import Issue, ValidationResult


@dataclass
class _Cause:
    example: str
    affected: set[str | int] = field(default_factory=set)
    findings: int = 0


_MAX_EXAMPLE = 160
_NONBLOCKING_LIMIT = 5


def _short(message: str) -> str:
    line = " ".join(message.split())
    return line if len(line) <= _MAX_EXAMPLE else line[: _MAX_EXAMPLE - 1] + "…"


class VerificationReport:
    """Collect cause counts while streaming the complete evidence to disk."""

    def __init__(self, stream: "IO[str]", path: str) -> None:
        """Use an already-open run log."""
        self._stream = stream
        self._path = path
        self._causes: dict[tuple[bool, str, str], _Cause] = {}

    def record(self, message: str) -> None:
        """Write and flush one complete diagnostic."""
        try:
            self._stream.write(message + "\n")
            self._stream.flush()
        except (OSError, UnicodeError) as error:
            raise _log_error(self._path, error, partial=True) from error

    def finding(
        self,
        cause: str,
        message: str,
        *,
        blocker: bool = False,
        affected: tuple[str | int, ...] = (),
        unit: str = "",
    ) -> None:
        """Record the original detail and count distinct affected entities per cause."""
        self.record(f"{cause}: {message}" + (f" · {affected!r}" if affected else ""))
        group = self._causes.setdefault((blocker, cause, unit), _Cause(_short(message)))
        group.affected.update(affected)
        group.findings += 1

    def issue(self, issue: "Issue", *, blocker: bool = False, images: dict[int, str] | None = None) -> None:
        """Keep all positional references and group by image when available."""
        positions = (() if issue.row_position is None else (issue.row_position,)) + issue.related_rows
        rows = tuple(position + 2 for position in positions)
        names = tuple(images[position] for position in positions if images is not None and position in images)
        detail = issue.message + (f" (строки {rows!r})" if rows else "")
        self.finding(
            issue.code,
            detail,
            blocker=blocker,
            affected=names or rows,
            unit="изображений" if names else "строк" if rows else "",
        )
        self.record(issue.model_dump_json())

    def validation(
        self,
        result: "ValidationResult",
        *,
        cleanup_refused: bool = False,
        by_image: bool = False,
        blocking_codes: frozenset[str] = frozenset(),
    ) -> None:
        """Record all findings, affected positions, and proposed repairs."""
        images: dict[int, str] | None = None
        if by_image:
            images = {}
            for frame, positions in (
                (result.clean, result.clean_row_positions),
                (result.broken, result.broken_row_positions),
            ):
                if "image_name" in frame:
                    images.update(
                        (position, name)
                        for position, name in zip(positions, frame["image_name"], strict=True)
                        if isinstance(name, str) and name
                    )
        for issue in result.issues:
            structural = result.structural_errors and issue.row_position is None and issue.severity == "error"
            requires_consent = cleanup_refused and (issue.severity == "error" or issue.code in REPAIR_CODES)
            blocker = structural or requires_consent or issue.code in blocking_codes
            self.issue(issue, blocker=blocker, images=images)
        self.record(f"Отклонённые строки: {tuple(position + 2 for position in result.broken_row_positions)!r}")
        self.record(f"Исправления (позиции с нуля): {result.repaired_cells!r}")
        self.record(f"Проверки: {result.checked_checks!r}; пропущены: {result.skipped_checks!r}")

    def show(self, verdict: str) -> None:
        """Print blockers first and limit only the nonblocking causes."""
        self.record(verdict)
        sys.stdout.write(verdict + "\n")
        if not self._causes:
            return
        sys.stdout.write("Причина | Затронуто | Пример" + "\n")
        ordered = sorted(self._causes.items(), key=lambda item: (not item[0][0], -item[1].findings, item[0]))
        visible_nonblocking = 0
        hidden_causes = hidden_findings = 0
        for (blocker, cause, unit), group in ordered:
            if not blocker:
                visible_nonblocking += 1
                if visible_nonblocking > _NONBLOCKING_LIMIT:
                    hidden_causes += 1
                    hidden_findings += group.findings
                    continue
            count = len(group.affected) if unit else group.findings
            sys.stdout.write(f"{_short(cause)} | {count} {unit or 'замечаний'} | {group.example}" + "\n")
        if hidden_causes:
            sys.stdout.write(f"Другие причины ({hidden_causes}) | {hidden_findings} замечаний | —" + "\n")


class _VerificationLogError(Cveta2Error):
    """The log itself failed, so it cannot reliably record the outcome."""


def _log_error(path: str | Path, error: BaseException, *, partial: bool = False) -> _VerificationLogError:
    retained = f" (частичный файл: {path})" if partial else ""
    return _VerificationLogError(f"Ошибка журнала проверки {path}: {type(error).__name__}: {error}{retained}")


@contextmanager
def verification_report(source: str | Path, mode: str) -> "Iterator[VerificationReport]":
    """Give each handler invocation an independent run log and finalize its outcome."""
    state = os.environ.get("XDG_STATE_HOME")
    directory = (Path(state) if state else Path.home() / ".local" / "state") / "cveta2" / "logs"
    directory = directory.absolute()
    files = ExitStack()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        fd, path = mkstemp(prefix="verify-", suffix=".log", dir=directory)
    except OSError as error:
        raise _log_error(directory, error) from error
    try:
        stream = files.enter_context(os.fdopen(fd, mode="w", encoding="utf-8"))
    except OSError as error:
        os.close(fd)
        raise _log_error(path, error, partial=True) from error
    report = VerificationReport(stream, path)
    try:
        report.record(f"Режим: {mode}\nВход: {source}")
        try:
            yield report
        except KeyboardInterrupt:
            report.record("Исход: проверка прервана.")
            raise
        except _VerificationLogError:
            raise
        except ValidationError as error:
            report.record(f"Исход: {validation_diagnostic(error)}")
            raise
        except BaseException as error:
            report.record(
                f"Исход: {type(error).__name__}"
                + (f": {error}" if isinstance(error, (Cveta2Error, OSError, SystemExit)) else "")
            )
            raise
        else:
            report.record("Исход: успешно.")
    finally:
        try:
            files.close()
        except (OSError, UnicodeError) as error:
            raise _log_error(path, error, partial=True) from error
        sys.stdout.write(f"Журнал: {path}\n")
        sys.stdout.flush()
