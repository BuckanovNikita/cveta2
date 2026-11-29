"""Custom exception hierarchy for cveta2.

All library-specific exceptions inherit from ``Cveta2Error`` so consumers
can catch ``except Cveta2Error`` to handle any cveta2 failure.
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class CvatRequestDiagnostics:
    """Sanitized facts about one failed CVAT HTTP request.

    The adapter supplies the UTC timestamp and bounds/redacts text. Tuples keep
    resource and correlation identifiers immutable without exposing SDK types.
    """

    operation: str
    method: str
    endpoint: str
    resource_ids: tuple[tuple[str, int], ...]
    timestamp_utc: datetime
    status_code: int
    request_ids: tuple[tuple[str, str], ...] = ()
    response_summary: str = ""


class Cveta2Error(Exception):
    """Base exception for all cveta2 errors."""


class ProjectNotFoundError(Cveta2Error):
    """Raised when a requested project cannot be found."""


class TaskNotFoundError(Cveta2Error):
    """Raised when a requested task cannot be found."""


class InteractiveModeRequiredError(Cveta2Error):
    """Raised when interactive input is needed but disabled."""


class MissingCredentialsError(Cveta2Error):
    """Raised when CVAT credentials are required but not configured."""


class MissingHostError(Cveta2Error):
    """Raised when the CVAT host is required but not configured."""


class CvatApiError(Cveta2Error):
    """CVAT API returned an error response.

    Wraps SDK-level API exceptions so no ``cvat_sdk`` types leak above
    the ``_client`` layer.  ``status_code`` is the HTTP status (0 when
    unknown).  ``retry_after`` carries the ``Retry-After`` header in
    seconds when the server sent one. It is a delay hint, not proof that a
    failed non-idempotent write had no effect.
    """

    def __init__(
        self,
        message: str,
        status_code: int = 0,
        retry_after: float | None = None,
        *,
        diagnostics: CvatRequestDiagnostics | None = None,
    ) -> None:
        """Store the HTTP status code and throttle hint alongside the message."""
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        self.diagnostics = diagnostics


class TaskDataNotUploadedError(CvatApiError):
    """CVAT has the task, but no data has been uploaded to it yet.

    CVAT answers reads of such a task's data or annotations with HTTP 400
    and the body ``["Data is not uploaded for the task yet"]``: the upload
    is still running, it failed, or no data was ever attached. That is a
    normal project state, so fetch skips the task instead of failing.
    """


def no_data_skip_notice(task_id: int, task_name: str) -> str:
    """Return the one notice every fetch logs for a skipped task without data."""
    return (
        f"Задача #{task_id} {task_name!r} пропущена: в CVAT ещё не загружены данные. "
        "Она попадёт в выгрузку, когда данные будут загружены."
    )


class CacheFoldersUnavailableError(Cveta2Error):
    """Raised when none of the configured shared cache folders can be read or written."""


class ClearmlPublishError(Cveta2Error):
    """Raised when publishing a dataset to ClearML fails.

    The ClearML SDK raises a wide and undocumented range of types, so the
    publish call converts whatever it gets into this one.  That is what
    lets the caller stay narrow instead of catching bare ``Exception``.
    """


class LabelsMismatchError(Cveta2Error):
    """Raised when CSV labels don't match project labels."""

    def __init__(
        self,
        unknown_labels: list[str],
        project_name: str,
        available_labels: list[str],
    ) -> None:
        """Initialize with mismatched and available label lists."""
        self.unknown_labels = unknown_labels
        self.available_labels = available_labels
        super().__init__(
            f"Метки из CSV не найдены в проекте {project_name!r}: "
            f"{', '.join(unknown_labels)}. "
            f"Доступные метки: {', '.join(available_labels)}."
        )
