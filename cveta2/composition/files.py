"""Filesystem operations used by incoming command/API adapters."""

from pathlib import Path

from cveta2.adapters.config.cache_locations import CacheLocations, resolve_cache_locations
from cveta2.adapters.files.cache_folders import (
    CacheFolderRootError,
    FolderState,
    SharedCacheFolders,
    cache_folder_entries,
    check_cache_folder_root,
    create_cache_folder_root,
    folder_state,
)
from cveta2.adapters.files.dataset import read_dataset_csv
from cveta2.adapters.files.shared import default_cache_base
from cveta2.application.ports.cache_folders import CacheFolders

__all__ = [
    "CacheFolderRootError",
    "FolderState",
    "SharedCacheFolders",
    "cache_folder_entries",
    "check_cache_folder_root",
    "create_cache_folder_root",
    "default_cache_base",
    "folder_state",
    "open_cache_folders",
    "read_dataset_csv",
]


def open_cache_folders(
    config_path: Path | None = None,
    global_path: Path | None = None,
    *,
    stale_hint: bool = False,
    locations: CacheLocations | None = None,
) -> CacheFolders | None:
    """Open the shared cache folders of one command, or nothing when none is configured.

    This is the only place that builds the run-scoped folder object: a
    command calls it once and hands the same instance to everything that
    reads or writes the folders, so each folder is checked and reported
    once. *locations* reuses an already resolved configuration.
    """
    resolved = locations if locations is not None else resolve_cache_locations(config_path, global_path)
    if not resolved.configured:
        return None
    return SharedCacheFolders(resolved.folders, stale_hint=stale_hint)
