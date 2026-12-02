"""Read historical personal files and commit a verified, confirmed upgrade."""

import errno
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from cveta2.adapters.config.project import (
    PERSONAL_SCHEMA_VERSION,
    GlobalConfigAsPersonalError,
    _shared_policy_lock,
    _stage_bytes,
    config_yaml_bytes,
    global_shaped,
    parse_personal,
    read_global_file,
    validate_personal,
)
from cveta2.domain.configuration.models import ConfigurationError

_UNSYNCABLE = frozenset({errno.EINVAL, errno.ENOTSUP, errno.EBADF})


def _sync_directory(directory: Path) -> None:
    """Commit *directory*'s entries to disk, so a backup link survives a crash after the replace."""
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError:
        return  # a directory that cannot be opened (Windows, or no read permission) cannot be synced
    try:
        os.fsync(descriptor)
    except OSError as error:
        # A platform or filesystem that cannot sync a directory says so; any other error is a failed write.
        if error.errno not in _UNSYNCABLE:
            raise
    finally:
        os.close(descriptor)


def _backup_name(target: Path, number: int) -> Path:
    """Return the *number*-th backup candidate: ``<name>.pre-migration.bak``, then ``-2``, ``-3``, ..."""
    suffix = "" if number == 1 else f"-{number}"
    return target.with_name(f"{target.name}.pre-migration{suffix}.bak")


def _write_backup(target: Path, content: bytes) -> Path:
    """Keep *content* in a private file beside *target*, never overwriting a different backup.

    Candidates are examined in order: one with the same bytes is reused, an empty one is
    replaced, anything else is left alone. The name carries nothing derived from *content*.
    """
    number = 1
    while True:
        candidate = _backup_name(target, number)
        try:
            existing = candidate.lstat()
        except FileNotFoundError:
            stage = _stage_bytes(candidate, content, "backup")
            try:
                os.link(stage, candidate)
            except FileExistsError:
                continue  # another writer claimed the name: examine it again
            finally:
                stage.unlink(missing_ok=True)
            return candidate
        if (
            stat.S_ISREG(existing.st_mode)
            and existing.st_nlink == 1
            and (not hasattr(os, "getuid") or existing.st_uid == os.getuid())
            and candidate.read_bytes() == content
        ):
            candidate.chmod(0o600)
            return candidate
        number += 1


@dataclass(frozen=True)
class PersonalSnapshot:
    """The file reviewed by the user. Never expose its bytes or credentials in repr."""

    path: Path
    content: bytes = field(repr=False)
    document: dict[str, object] = field(repr=False)

    @classmethod
    def read(cls, path: Path) -> "PersonalSnapshot":
        """Read and parse a single snapshot before any terminal or CVAT interaction."""
        if not path.is_file():
            raise ConfigurationError(f"Cannot read personal configuration: {path}")
        content = path.read_bytes()
        document = parse_personal(content, path)
        if global_shaped(document):
            raise GlobalConfigAsPersonalError(f"Expected a personal configuration at {path}. Check CVETA2_CONFIG.")
        version = document.get("schema_version")
        if "schema_version" in document and (type(version) is not int or version not in (1, PERSONAL_SCHEMA_VERSION)):
            raise ConfigurationError("Unsupported personal configuration schema_version")
        if version == PERSONAL_SCHEMA_VERSION:
            validate_personal(document)
        return cls(path, content, document)

    @property
    def reference(self) -> Path | None:
        """Resolve both released reference keys relative to the original personal file."""
        ref = self.document.get("global_config") or self.document.get("project_config")
        if isinstance(ref, str) and ref.strip() and "\x00" not in ref:
            return self.path.parent / ref
        return None

    @property
    def cvat(self) -> dict[str, object]:
        """Return only saved CVAT fields, ignoring environment credentials."""
        section = self.document.get("cvat")
        return section if isinstance(section, dict) else {}

    def saved_hosts(self) -> set[str]:
        """Find past server identities so a disagreement requires fresh credentials."""
        host = self.cvat.get("host")
        personal = {host.rstrip("/")} if isinstance(host, str) and host.strip() else set()
        reference = self.reference
        if reference is None:
            return personal
        try:
            team = read_global_file(reference)
        except (ConfigurationError, OSError):
            # The old team owned the effective server. A stale personal host cannot establish it.
            return set()
        return personal | {team.cvat.host}

    def replace(self, document: dict[str, object]) -> Path | None:
        """Compare the reviewed bytes under a writer lock before atomically installing new bytes."""
        path = self.path
        with _shared_policy_lock(path):
            self._check_original()
            status = path.stat()
            if (hasattr(os, "getuid") and status.st_uid != os.getuid()) or not status.st_mode & stat.S_IWUSR:
                raise ConfigurationError(f"Personal file must be owned and writable by you: {path}")
            validate_personal(document)
            if self.document == document:
                path.chmod(0o600)
                return None
            staged = _stage_bytes(path, config_yaml_bytes(document), "upgrade")
            try:
                backup = None
                if self.document.get("schema_version") != PERSONAL_SCHEMA_VERSION:
                    backup = _write_backup(path, self.content)
                    _sync_directory(path.parent)
                self._check_original()
                staged.replace(path)
            finally:
                staged.unlink(missing_ok=True)
        return backup

    def _check_original(self) -> None:
        if self.path.read_bytes() != self.content:
            raise ConfigurationError("Personal file changed during setup. Re-run cveta2 setup.")
