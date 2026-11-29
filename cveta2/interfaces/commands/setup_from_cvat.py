"""`cveta2 setup --global --from-cvat`: create or extend the global configuration.

The project definitions come from the projects of a CVAT organization or,
without one, from every project the user can reach in CVAT: exactly what
other commands list through a configuration without an organization.
"""

import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger
from pydantic import ValidationError

from cveta2.composition.configuration import (
    PERSONAL_WORKSPACE_SLUG,
    PERSONAL_WORKSPACE_TITLE,
    GlobalConfigExistsError,
    add_discovered_projects,
    attach_existing_project_config,
    create_global_config,
    get_projects_cache_path,
    global_config_from_env,
    override_leaves,
    read_config,
    read_global_file,
    read_local_overrides,
    update_org_projects,
)
from cveta2.composition.files import cache_folder_entries, check_cache_folder_root, create_cache_folder_root
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.models import CvatIdentity, ManagedError
from cveta2.domain.managed.project_keys import assign_project_keys
from cveta2.interfaces.commands._bootstrap import open_client_at
from cveta2.interfaces.commands._helpers import config_path_from_args, global_config_from_args

if TYPE_CHECKING:
    import argparse

    from cveta2.domain.models import ProjectInfo


@dataclass(frozen=True)
class AddressSources:
    """Every place the CVAT address of --from-cvat may come from, read once before login."""

    target_path: Path  # resolved target path
    personal_path: Path
    target: CvatIdentity | None = None  # the existing target's own cvat block
    host: str | None = None  # --host as typed
    organization: str | None = None  # --organization as typed ("" = none: every reachable project)
    env_host: str | None = None  # CVAT_HOST without a trailing slash; empty is unset
    env_organization: str | None = None  # CVAT_ORGANIZATION; empty is unset
    personal_host: str | None = None  # personal cvat.host: a string only, without a trailing slash
    personal_organization: str | None = None  # personal cvat.organization: a string only; empty is unset


def read_address_sources(
    args: "argparse.Namespace", config_path: Path, target_path: Path, target: CvatIdentity | None
) -> AddressSources:
    """Read the flags, the environment and the personal file's own ``cvat`` section.

    Neither the bundled preset nor a global file the personal file is attached to is read.
    """
    personal = read_config(config_path, missing_ok=True).get("cvat")
    section = personal if isinstance(personal, dict) else {}
    personal_host = section.get("host")
    personal_organization = section.get("organization")
    return AddressSources(
        target_path=target_path,
        personal_path=config_path,
        target=target,
        host=getattr(args, "host", None),
        organization=getattr(args, "organization", None),
        env_host=os.environ.get("CVAT_HOST", "").rstrip("/") or None,
        env_organization=os.environ.get("CVAT_ORGANIZATION") or None,
        personal_host=(personal_host.rstrip("/") or None) if isinstance(personal_host, str) else None,
        personal_organization=(personal_organization or None) if isinstance(personal_organization, str) else None,
    )


def _identity(host: str, organization: str | None, source: str) -> CvatIdentity:
    """Validate one address pair; the refusal names its *source*, never the value."""
    try:
        return CvatIdentity(host=host, organization=organization)
    except ValidationError:
        # The pydantic error carries the input, so it is not chained.
        raise Cveta2Error(f"Некорректный адрес CVAT ({source}): нужен адрес http(s) без логина и пароля.") from None


def _flag_differs(flag: str, target_path: Path) -> Cveta2Error:
    return Cveta2Error(
        f"{flag} не совпадает с адресом CVAT в файле общей конфигурации {target_path}; "
        f"уберите {flag} или выберите файл общей конфигурации этого сервера."
    )


def _existing_target_address(sources: AddressSources, target: CvatIdentity) -> CvatIdentity:
    """Return the address of the existing target; flags may repeat it, never change it."""
    if sources.host is not None and sources.host.rstrip("/") != target.host:
        raise _flag_differs("--host", sources.target_path)
    if sources.organization is not None and (sources.organization or None) != target.organization:
        raise _flag_differs("--organization", sources.target_path)
    return target


def _check_environment(sources: AddressSources, result: CvatIdentity) -> None:
    """Refuse an environment address that differs from the chosen one."""
    for name, value, chosen in (
        ("CVAT_HOST", sources.env_host, result.host),
        ("CVAT_ORGANIZATION", sources.env_organization, result.organization),
    ):
        if value is not None and value != chosen:
            raise Cveta2Error(
                f"{name} в окружении не совпадает с выбранным адресом CVAT; "
                "уберите переменную или задайте в ней тот же адрес."
            )


def resolve_from_cvat_address(sources: AddressSources) -> CvatIdentity:
    """Choose the one CVAT address pair of a ``--from-cvat`` run, before any login.

    The first source that gives a host wins: the existing target, the flags,
    the environment, the personal file. An environment address that differs
    from the chosen one is refused.
    """
    if sources.target is not None:
        result = _existing_target_address(sources, sources.target)
    elif sources.host is not None:
        result = _identity(sources.host, sources.organization, "--host")
    elif sources.organization is not None:
        raise Cveta2Error(
            "--organization без --host: для нового файла общей конфигурации укажите адрес: "
            "--host URL --organization SLUG"
        )
    elif sources.env_host is not None:
        return _identity(sources.env_host, sources.env_organization, "CVAT_HOST")
    elif sources.personal_host is not None:
        result = _identity(
            sources.personal_host,
            sources.personal_organization,
            f"cvat.host в личной конфигурации {sources.personal_path}",
        )
    else:
        raise Cveta2Error("Не найден адрес CVAT для --from-cvat; укажите его: --host URL [--organization SLUG]")
    _check_environment(sources, result)
    return result


def from_cvat_target(args: "argparse.Namespace") -> Path:
    """Return the global file a ``--from-cvat`` run creates or extends.

    It is named by ``--global-config``, else by ``CVETA2_GLOBAL_CONFIG``; the
    ``global_config`` key of the personal file is never used. An empty
    ``--global-config`` value, such as an unset shell variable, is no path.
    """
    selected = global_config_from_args(args) or global_config_from_env()
    if selected is None or not selected.parts:
        # Path("") is ".", which has no parts: it would name the current directory.
        raise Cveta2Error(
            "Для --from-cvat нужен путь к файлу общей конфигурации: "
            "--global-config PATH или переменная CVETA2_GLOBAL_CONFIG."
        )
    return selected.expanduser().resolve()


def _list_projects(config_path: Path, identity: CvatIdentity) -> "list[ProjectInfo]":
    """Log in at *identity* and list every project a command through the resulting file would list.

    An organization is selected explicitly. Without one the session is
    listed as it was opened, with no organization selected: CVAT then
    answers with every project this user can reach, the personal workspace
    and the user's organizations alike. Selecting the personal workspace
    instead would define fewer projects than other commands see.
    """
    with open_client_at(config_path, identity) as client:
        if identity.organization:
            client.set_organization(identity.organization)
        return client.list_projects()


def _personal_address_differs(sources: AddressSources, identity: CvatIdentity) -> bool:
    """Tell whether the personal file held an address other than the one this run used."""
    return (sources.personal_host, sources.personal_organization) != (None, None) and (
        sources.personal_host != identity.host or sources.personal_organization != identity.organization
    )


def _stray_override_keys(config_path: Path, target: Path) -> int:
    """Count the projects the personal local overrides name that *target* has no definition for.

    A personal file attached to another global file may hold overrides of
    that file's projects. Overrides without a set value count as none, as
    they do when the configuration is loaded; so do overrides or a global
    file that cannot be read, which the next command reports itself.
    """
    try:
        overrides = read_local_overrides(read_config(config_path, missing_ok=True))
        if not override_leaves(overrides):
            return 0
        return len(set(overrides.projects) - set(read_global_file(target).projects))
    except ManagedError:
        return 0


def _after_attach(
    config_path: Path, target: Path, sources: AddressSources, identity: CvatIdentity, listed: "list[ProjectInfo]"
) -> None:
    """Report what the attached personal file no longer fits, then refresh the ``projects.yaml`` list.

    That is a dropped personal address that differed, and local overrides
    of projects the global file does not define. The list is stored under
    the organization, or without one under the personal-workspace slug,
    which is the entry commands through a configuration without an
    organization read when they resolve a project by name.
    """
    if _personal_address_differs(sources, identity):
        logger.warning(
            f"Адрес CVAT в личной конфигурации {config_path} отличался от адреса общей конфигурации {target} "
            "и удалён из личного файла (cvat.host, cvat.organization)."
        )
    if stray := _stray_override_keys(config_path, target):
        logger.warning(
            f"Локальные переопределения в личной конфигурации {config_path} относятся к проектам, которых нет "
            f"в общей конфигурации {target} ({stray}); пока они есть, команды останавливаются. "
            "Удалите их для каждого такого проекта: cveta2 setup --project P --unset publication"
        )
    update_org_projects(
        identity.organization or PERSONAL_WORKSPACE_SLUG,
        identity.organization or PERSONAL_WORKSPACE_TITLE,
        listed,
        get_projects_cache_path(config_path),
    )


def _log_summary(path: Path, *, added: int, present: int, folders: int | None) -> None:
    """Log the outcome as paths and counts only."""
    logger.info(f"Общая конфигурация {path}: добавлено описаний проектов: {added}, уже были описаны: {present}")
    if folders is not None:
        logger.info(f"Общие каталоги кэша (cache_folders) записаны: {folders}")


def _extend(  # noqa: PLR0913, PLR0917 - the run on an existing file needs everything the creation path had
    config_path: Path,
    target: Path,
    sources: AddressSources,
    identity: CvatIdentity,
    listed: "list[ProjectInfo]",
    entries: list[str] | None,
) -> None:
    """Add the missing definitions to the existing global file *target*, then attach the personal file.

    The file is changed under its write lock and only when something is
    added or its folder list is replaced. A failed attachment never removes
    it: the definitions stay, and a second run adds nothing.
    """
    result = add_discovered_projects(target, listed, identity=identity, cache_folders=entries)
    if not result.written:
        logger.info(f"Общая конфигурация {result.path} не изменена.")
    selected = attach_existing_project_config(config_path, target, drop_personal_address=True)
    logger.info(f"Общая конфигурация подключена: {selected}")
    _after_attach(config_path, target, sources, identity, listed)
    _log_summary(
        result.path,
        added=len(result.added),
        present=result.present,
        folders=len(entries) if result.folders_replaced and entries else None,
    )


def run_from_cvat(args: "argparse.Namespace") -> None:
    """Create or extend the global configuration from the projects CVAT lists and attach it.

    The target, the address and the ``--cache-folder`` list are checked before
    the login, so a refusal writes nothing. A failed login or listing writes
    nothing either. The folder roots are created after the client has closed
    and before the global file is written. A new file is written in one
    exclusive creation and removed again when the personal file cannot be
    attached. An existing file, or one another writer created meanwhile, only
    gets the definitions it lacks.
    """
    if not args.global_scope:
        raise Cveta2Error(
            "--from-cvat работает только с --global: cveta2 setup --global --global-config PATH --from-cvat"
        )
    config_path = config_path_from_args(args)
    target = from_cvat_target(args)
    existing = read_global_file(target) if target.exists() else None
    sources = read_address_sources(args, config_path, target, existing.cvat if existing else None)
    identity = resolve_from_cvat_address(sources)
    entries = cache_folder_entries(args.cache_folders) if args.cache_folders else None
    for entry in entries or ():
        # A root that cannot be created (no parent, a file in the way) is refused before anyone logs in.
        check_cache_folder_root(Path(entry))
    listed = _list_projects(config_path, identity)
    for entry in entries or ():
        create_cache_folder_root(Path(entry))
    if existing is not None:
        _extend(config_path, target, sources, identity, listed, entries)
        return
    definitions = assign_project_keys(listed, {})
    created: Path | None = None
    with suppress(GlobalConfigExistsError):
        created = create_global_config(
            config_path, target, identity, projects=definitions, cache_folders=entries or (), drop_personal_address=True
        )
    if created is None:
        # Another writer created the file meanwhile: go on as with an existing one.
        _extend(config_path, target, sources, identity, listed, entries)
        return
    logger.info(f"Создана и подключена общая конфигурация {created}")
    _after_attach(config_path, created, sources, identity, listed)
    _log_summary(created, added=len(definitions), present=0, folders=len(entries) if entries else None)
