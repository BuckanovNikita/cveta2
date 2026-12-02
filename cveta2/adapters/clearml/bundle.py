"""ClearML dataset and S3 storage effects; the SDK is imported lazily."""

import hashlib
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast
from urllib.parse import urlsplit

from cveta2.adapters.files.managed_archives import PARTITION_ARCHIVES, ROOT_FILES, archive_member_name
from cveta2.application.ports.managed_progress import silent_phase
from cveta2.domain.bundle.models import (
    DatasetParent,
    Publication,
    UploadCancelled,
    UploadError,
)
from cveta2.domain.bundle.preparation import PUBLISHED_NAMES
from cveta2.domain.managed.checkout import CheckoutReceipt

if TYPE_CHECKING:
    from collections.abc import Callable

    from cveta2.application.ports.managed_progress import CountedPhase
    from cveta2.domain.configuration.models import ClearMLDestination


class _Dataset(Protocol):
    """Typed subset of the opaque, lazily imported SDK dataset interface.

    SDK keyword names must match the external call contract. Vulture cannot
    count keyword calls as variable references. Its documented F841 mapping
    suppresses only these stub arguments; RUF100 preserves that external use.
    """

    @property
    def id(self) -> str: ...
    @property
    def project(self) -> str: ...
    @property
    def name(self) -> str: ...
    @property
    def version(self) -> str | None: ...
    def is_final(self) -> bool: ...
    def is_dirty(self) -> bool: ...
    def list_files(self) -> list[str]: ...
    def get_dependency_graph(self) -> dict[str, list[str]]: ...
    def get_local_copy(
        self,
        *,
        files: list[str],
        use_soft_links: bool,  # noqa: F841, RUF100
        raise_on_error: bool,  # noqa: F841, RUF100
    ) -> str: ...
    def remove_files(self, *, dataset_path: str, recursive: bool) -> int: ...  # noqa: F841, RUF100
    def add_files(self, *, path: str, local_base_folder: str) -> int: ...  # noqa: F841, RUF100
    def upload(self, *, retries: int) -> bool | None: ...
    def finalize(self, *, raise_on_error: bool, auto_upload: bool) -> bool: ...  # noqa: F841, RUF100


class _DatasetFactory(Protocol):
    def list_datasets(
        self,
        *,
        dataset_project: str,  # noqa: F841, RUF100
        only_completed: bool,  # noqa: F841, RUF100
        recursive_project_search: bool,  # noqa: F841, RUF100
        include_archived: bool,  # noqa: F841, RUF100
    ) -> list[Mapping[str, object]]: ...
    def get(  # noqa: PLR0913
        self,
        *,
        dataset_id: str | None = None,  # noqa: F841, RUF100
        dataset_project: str | None = None,  # noqa: F841, RUF100
        dataset_name: str | None = None,
        only_completed: bool = False,  # noqa: F841, RUF100
        auto_create: bool = False,  # noqa: F841, RUF100
        include_archived: bool = False,  # noqa: F841, RUF100
    ) -> _Dataset: ...
    def create(
        self,
        *,
        dataset_project: str,  # noqa: F841, RUF100
        dataset_name: str,
        parent_datasets: list[str],  # noqa: F841, RUF100
        output_uri: str | None = None,  # noqa: F841, RUF100
    ) -> _Dataset: ...


class _Storage(Protocol):
    def list(self, *, remote_url: str, return_full_path: bool) -> list[str] | None: ...  # noqa: F841, RUF100


class _Sdk(Protocol):
    Dataset: _DatasetFactory
    StorageManager: _Storage


def _sdk() -> _Sdk:
    # The SDK is required. It is imported lazily so that inner imports stay offline,
    # and typed protocols keep its implementation types out of the application contracts.
    import clearml  # noqa: PLC0415 - CLI startup must stay independent of the SDK

    return cast("_Sdk", clearml)


@contextmanager
def _sdk_errors(context: str, *, publication_id: str | None = None) -> Iterator[None]:
    try:
        yield
    except KeyboardInterrupt as exc:
        if publication_id is None:
            raise
        # The server may have received the last mutation before interruption.
        # Keep cancellation semantics without claiming that no child was created.
        raise UploadCancelled(
            f"Publication interrupted for ClearML dataset {publication_id}; "
            "its remote state is uncertain. Inspect it before retrying."
        ) from exc
    except (UploadError, UploadCancelled):
        raise
    except Exception as exc:
        # ClearML/storage plugins expose heterogeneous backend/auth/network errors.
        # This adapter boundary can translate them; preserve the cause for diagnosis.
        raise UploadError(f"{context}; check ClearML configuration, credentials and connectivity ({exc})") from exc


class PinnedClearMLDataset:
    """Files of one finalized dataset selected by its exact ClearML ID."""

    def __init__(self, dataset: _Dataset) -> None:
        """Capture the pinned SDK handle and the identity persisted in a checkout."""
        self._dataset = dataset
        self.receipt = CheckoutReceipt(version_id=dataset.id, project=dataset.project, dataset=dataset.name)

    def manifest(self) -> list[str]:
        """Return the version's advertised paths."""
        with _sdk_errors(f"Cannot read manifest of ClearML dataset {self.receipt.version_id}"):
            return self._dataset.list_files()

    def cached_file(self, filename: str) -> Path:
        """Obtain one advertised, validated path from the pinned SDK cache."""
        with _sdk_errors(f"Cannot download {filename} of ClearML dataset {self.receipt.version_id}"):
            directory = self._dataset.get_local_copy(files=[filename], use_soft_links=False, raise_on_error=True)
            path = Path(directory) / filename
            if not path.is_file():
                raise UploadError(f"ClearML advertised {filename} but its download is missing")
            return path


@dataclass(frozen=True)
class ManagedPublishRequest:
    """Verified managed payload and an optional already-created ClearML child."""

    destination: "ClearMLDestination"
    expected_parent: str | None
    directory: Path
    manifest: Mapping[str, str]
    child_id: str | None = None


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _matches_manifest(dataset: _Dataset, filenames: tuple[str, ...]) -> bool:
    advertised = dataset.list_files()
    return len(advertised) == len(filenames) and set(advertised) == set(filenames)


def _managed_names(manifest: Mapping[str, str]) -> tuple[str, ...]:
    filenames = tuple(manifest)
    if not {*ROOT_FILES, *PARTITION_ARCHIVES}.issubset(filenames):
        raise UploadError("The managed payload is missing a required root file or partition archive.")
    for filename in filenames:
        if filename not in ROOT_FILES:
            archive_member_name(filename)
    return filenames


def _confirm_managed_child(child: _Dataset, request: ManagedPublishRequest, child_id: str) -> None:
    if child.id != child_id or child.id == request.expected_parent:
        raise UploadError(f"ClearML did not return the expected child {child_id}.")
    if (child.project, child.name) != (request.destination.project, request.destination.dataset):
        raise UploadError(f"ClearML child {child_id} belongs to a different project or dataset.")
    parents = [] if request.expected_parent is None else [request.expected_parent]
    if child.get_dependency_graph().get(child_id) != parents:
        raise UploadError(f"ClearML child {child_id} has a different parent lineage.")


class ClearMLStore:
    """Discover finalized datasets and publish an exact replacement child manifest."""

    @staticmethod
    def _listing(factory: _DatasetFactory, project: str) -> list[Mapping[str, object]]:
        return [
            row
            for row in factory.list_datasets(
                dataset_project=project,
                only_completed=True,
                recursive_project_search=False,
                include_archived=False,
            )
            if row.get("project") == project
        ]

    def _latest_dataset(self, factory: _DatasetFactory, project: str, name: str) -> _Dataset | None:
        # A successful listing proves absence, separately from any SDK failure.
        if not any(row.get("name") == name for row in self._listing(factory, project)):
            return None
        dataset = factory.get(
            dataset_project=project,
            dataset_name=name,
            only_completed=True,
            auto_create=False,
            include_archived=False,
        )
        if dataset.project != project or dataset.name != name or not dataset.is_final():
            raise UploadError("ClearML returned a different project/name or an unfinalized parent")
        return dataset

    def open_managed(self, destination: "ClearMLDestination | None", version_id: str | None) -> PinnedClearMLDataset:
        """Resolve a named dataset once, then bind all downloads to its exact ID."""
        with _sdk_errors("Cannot resolve a finalized managed ClearML dataset"):
            factory = _sdk().Dataset
            if destination is not None:
                latest = self._latest_dataset(factory, destination.project, destination.dataset)
                if latest is None:
                    raise UploadError(
                        f"No finalized dataset {destination.project}/{destination.dataset}. "
                        "Use cveta2 dataset init to start a new dataset."
                    )
                version_id = latest.id
            if not version_id:
                raise UploadError("A ClearML dataset reference or version ID is required.")
            dataset = factory.get(dataset_id=version_id)
            if dataset.id != version_id or not dataset.is_final():
                raise UploadError(f"ClearML did not return finalized dataset {version_id}.")
            if destination is not None and (dataset.project, dataset.name) != (
                destination.project,
                destination.dataset,
            ):
                raise UploadError("ClearML resolved the pinned ID to a different project or dataset.")
            return PinnedClearMLDataset(dataset)

    def latest(self, project: str, name: str) -> DatasetParent | None:
        """Retrieve the latest finalized exact parent and its metadata."""
        with _sdk_errors("Cannot retrieve the latest finalized ClearML dataset"):
            dataset = self._latest_dataset(_sdk().Dataset, project, name)
            if dataset is None:
                return None
            metadata_path = None
            if "dataset.yaml" in dataset.list_files():
                directory = dataset.get_local_copy(
                    files=["dataset.yaml"],
                    use_soft_links=False,
                    raise_on_error=True,
                )
                metadata_path = Path(directory) / "dataset.yaml"
                if not metadata_path.is_file():
                    raise UploadError("ClearML parent advertised dataset.yaml but its download is missing")
            return DatasetParent(dataset.id, project, name, dataset.version, metadata_path)

    def parent_file(self, parent: DatasetParent, filename: str) -> Path | None:
        """Download one file of the exact parent version; None when the version does not list it."""
        with _sdk_errors(f"Cannot download {filename} of ClearML dataset {parent.dataset_id}"):
            dataset = _sdk().Dataset.get(dataset_id=parent.dataset_id)
            if filename not in dataset.list_files():
                return None
            directory = dataset.get_local_copy(files=[filename], use_soft_links=False, raise_on_error=True)
            path = Path(directory) / filename
            if not path.is_file():
                raise UploadError(f"ClearML parent advertised {filename} but its download is missing")
            return path

    @staticmethod
    def _upload_child(child: _Dataset, filenames: tuple[str, ...], phase: "CountedPhase") -> None:
        # upload is synchronous in ClearML. Disable SDK retries and finalize's
        # implicit upload to avoid replaying mutation after uncertain failures.
        with phase(f"Загрузка файлов ClearML {child.id}"):
            if child.upload(retries=0) is False or child.is_dirty():
                raise UploadError(f"Upload did not complete for created ClearML dataset {child.id}")
            if not _matches_manifest(child, filenames):
                raise UploadError(f"Upload lost bundle files for created ClearML dataset {child.id}")
        with phase(f"Финализация ClearML {child.id}"):
            if child.finalize(raise_on_error=True, auto_upload=False) is not True or not child.is_final():
                raise UploadError(f"Finalization did not complete for created ClearML dataset {child.id}")
            if not _matches_manifest(child, filenames):
                raise UploadError(f"Finalized ClearML dataset {child.id} has an unexpected file manifest")

    @staticmethod
    def _stage_child(child: _Dataset, directory: Path, filenames: tuple[str, ...], phase: "CountedPhase") -> None:
        # Clear inherited as well as previous pending entries from this child only.
        with phase(f"Очистка состава версии ClearML {child.id}"):
            if child.list_files():
                child.remove_files(dataset_path="*", recursive=True)
            if child.list_files():
                raise UploadError(f"Created ClearML dataset {child.id} retained inherited entries")
        with phase(f"Подготовка файлов ClearML {child.id}", len(filenames)) as advance:
            for index, filename in enumerate(filenames, start=1):
                with phase(f"ClearML {child.id} · подготовка файла {index}/{len(filenames)} · {filename}"):
                    child.add_files(path=str(directory / filename), local_base_folder=str(directory))
                advance()
        if not _matches_manifest(child, filenames):
            raise UploadError(f"Created ClearML dataset {child.id} does not contain exactly the required files")

    def _check_managed_parent(self, factory: _DatasetFactory, request: ManagedPublishRequest) -> None:
        latest = self._latest_dataset(factory, request.destination.project, request.destination.dataset)
        actual = None if latest is None else latest.id
        if actual != request.expected_parent:
            raise UploadError(
                f"ClearML parent changed (expected {request.expected_parent!r}, latest {actual!r}). "
                "Update the draft from the latest finalized version."
            )

    @staticmethod
    def _readback_managed(child: _Dataset, request: ManagedPublishRequest, *, phase: "CountedPhase") -> Publication:
        if not _matches_manifest(child, _managed_names(request.manifest)):
            raise UploadError(f"ClearML child {child.id} has an unexpected finalized file manifest.")
        pinned = PinnedClearMLDataset(child)
        with phase(f"Проверка файлов ClearML {child.id}", len(request.manifest)) as advance:
            for index, (filename, expected) in enumerate(request.manifest.items(), start=1):
                with phase(f"ClearML {child.id} · проверка файла {index}/{len(request.manifest)} · {filename}"):
                    if _digest(pinned.cached_file(filename)) != expected:
                        raise UploadError(f"ClearML child {child.id} has different contents for {filename}.")
                advance()
        return Publication(child.id, child.version)

    def reconcile_managed(
        self, request: ManagedPublishRequest, *, phase: "CountedPhase" = silent_phase
    ) -> Publication | None:
        """Check a recorded child by ID without making any remote write."""
        child_id = request.child_id
        if not child_id:
            raise UploadError("ClearML creation outcome is unknown. Reconcile the child before retrying.")
        with (
            phase(f"Проверка ранее созданной версии ClearML {child_id}"),
            _sdk_errors(f"Cannot reconcile ClearML child {child_id}"),
        ):
            child = _sdk().Dataset.get(dataset_id=child_id)
            _confirm_managed_child(child, request, child_id)
            if not child.is_final():
                return None
            return self._readback_managed(child, request, phase=phase)

    def _create_managed(
        self,
        factory: _DatasetFactory,
        request: ManagedPublishRequest,
        record_pending: "Callable[[str | None], None]",
        phase: "CountedPhase",
    ) -> _Dataset:
        with phase("Проверка актуального родителя ClearML"):
            self._check_managed_parent(factory, request)
        with phase("Создание версии ClearML"):
            record_pending(None)
            output_uri = request.destination.output_uri
            extra = {} if output_uri is None else {"output_uri": output_uri}
            try:
                child = factory.create(
                    dataset_project=request.destination.project,
                    dataset_name=request.destination.dataset,
                    parent_datasets=[] if request.expected_parent is None else [request.expected_parent],
                    **extra,
                )
            except KeyboardInterrupt as error:
                raise UploadCancelled(
                    "ClearML creation outcome is unknown. Reconcile the child before retrying."
                ) from error
            with _sdk_errors(f"Cannot record created ClearML child {child.id}", publication_id=child.id):
                record_pending(child.id)
            return child

    def publish_managed(
        self,
        request: ManagedPublishRequest,
        *,
        record_pending: "Callable[[str | None], None]",
        phase: "CountedPhase" = silent_phase,
    ) -> Publication:
        """Create or safely finish one managed child, preserving its exact manifest."""
        with phase("Проверка подготовленных файлов для ClearML"):
            filenames = _managed_names(request.manifest)
            for filename in filenames:
                path = request.directory / filename
                if not path.is_file() or _digest(path) != request.manifest[filename]:
                    raise UploadError(f"Staged managed payload changed: {filename}.")

        with _sdk_errors("Cannot locate or create ClearML child; reconcile any pending create before retry"):
            factory = _sdk().Dataset
            if request.child_id is None:
                child = self._create_managed(factory, request, record_pending, phase)
            else:
                with phase(f"Возобновление записи в ClearML {request.child_id}"):
                    child = factory.get(dataset_id=request.child_id)
                    _confirm_managed_child(child, request, request.child_id)
                    if child.is_final():
                        return self._readback_managed(child, request, phase=phase)
                    self._check_managed_parent(factory, request)

        child_id = child.id
        with _sdk_errors(
            f"Publication failed for ClearML child {child_id}; reconcile it before retrying", publication_id=child_id
        ):
            _confirm_managed_child(child, request, child_id)
            if child.is_final():
                raise UploadError(f"ClearML returned already finalized dataset {child_id}; refusing changes.")
            self._stage_child(child, request.directory, filenames, phase)
            self._upload_child(child, filenames, phase)
            with phase(f"Чтение финализированной версии ClearML {child_id}"):
                finalized = factory.get(dataset_id=child_id)
                _confirm_managed_child(finalized, request, child_id)
                if not finalized.is_final() or not _matches_manifest(finalized, filenames):
                    raise UploadError(f"ClearML readback for {child_id} did not confirm the finalized manifest.")
                return Publication(child_id, finalized.version)

    def publish(
        self,
        project: str,
        name: str,
        parent_id: str | None,
        directory: Path,
        *,
        output_uri: str | None = None,
    ) -> Publication:
        """Publish the four bundle files in a new finalized child."""
        for filename in PUBLISHED_NAMES:
            if not (directory / filename).is_file():
                raise UploadError(f"Required upload file is missing: {filename}")
        child: _Dataset | None = None
        with _sdk_errors("Cannot create ClearML child dataset"):
            extra = {} if output_uri is None else {"output_uri": output_uri}
            child = _sdk().Dataset.create(
                dataset_project=project,
                dataset_name=name,
                parent_datasets=[parent_id] if parent_id is not None else [],
                **extra,
            )
        with _sdk_errors(
            f"Publication failed for created ClearML dataset {child.id}; inspect it before retrying",
            publication_id=child.id,
        ):
            if child.id == parent_id:
                raise UploadError(f"ClearML returned parent {parent_id} as the child; refusing mutation")
            self._stage_child(child, directory, PUBLISHED_NAMES, silent_phase)
            self._upload_child(child, PUBLISHED_NAMES, silent_phase)
            return Publication(child.id, child.version)


class S3Roots:
    """Check configured S3 bucket/prefix listings without requesting image objects."""

    def check_root(self, root: str) -> None:
        """Prove access to the configured bucket or directory prefix."""
        try:
            parsed = urlsplit(root)
        except ValueError as exc:
            raise UploadError("S3 root is malformed") from exc
        if (
            parsed.scheme != "s3"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or any(character in parsed.netloc for character in "@: \\")
            or "\x00" in root
            or "\\" in parsed.path
            or (
                any(part in {"", ".", ".."} for part in parsed.path.strip("/").split("/"))
                and bool(parsed.path.strip("/"))
            )
        ):
            raise UploadError("S3 roots must be s3://bucket/prefix URLs without credentials, query or fragment")
        boundary = root.rstrip("/") + "/"
        with _sdk_errors(f"Cannot access S3 root {root}; configure ClearML S3 storage and list permissions"):
            objects = _sdk().StorageManager.list(remote_url=boundary, return_full_path=True)
            if objects is None:
                raise UploadError(f"S3 listing unavailable for {root}; check ClearML storage configuration")
            # A successful empty bucket listing proves access. A nonempty prefix
            # must have an entry at its directory boundary, not a sibling prefix.
            if parsed.path.strip("/") and not any(path.startswith(boundary) for path in objects):
                raise UploadError(f"S3 root prefix does not exist or is empty: {root}")
