"""CLI pre-flight: bring an older personal configuration to the current layout before a command runs.

It also removes the personal cache paths that shared cache folders replace, and warns about
the ones it may not remove.
"""

from typing import TYPE_CHECKING, Final, Literal

from loguru import logger

from cveta2.composition.configuration import (
    PersonalMigration,
    PersonalMigrationBlockedError,
    global_config_from_env,
    leftover_personal_cache_paths,
    migrate_personal_file,
    warn_ignored_personal_paths,
)
from cveta2.domain.errors import Cveta2Error
from cveta2.interfaces.commands._helpers import config_path_from_args, global_config_from_args

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from cveta2.composition.configuration import MigrationObstacle

_OBSTACLES_RU: Final["dict[MigrationObstacle, str]"] = {
    "foreign_owner": "файл принадлежит другому пользователю",
    "read_only_file": "файл доступен только для чтения",
    "read_only_directory": "каталог файла закрыт для записи",
    "write_failed": "запись не удалась",
    "changing": "файл менялся во время перевода",
}
_FOLDERS_REPLACE_PATHS = (
    "Общая конфигурация задаёт общие каталоги кэша (cache_folders); файлы в прежних каталогах кэша не тронуты."
)


def migrate_before_command(
    args: "argparse.Namespace", *, obstacle: Literal["stop", "warn"]
) -> PersonalMigration | None:
    """Migrate the command's personal file when it has an older layout and log one summary.

    The only place a blocked migration becomes a stop (the typed error propagates to the
    command's error boundary) or a warning (the command does not need the personal file).
    A blocked cache cleanup of a current file is a warning for every command: the personal
    cache paths are unused either way. Leftover personal cache paths give one warning, except
    for ``doctor``, which reports them in its own check.
    """
    selected_global = global_config_from_args(args) or global_config_from_env()
    personal = config_path_from_args(args)
    result: PersonalMigration | None = None
    try:
        result = migrate_personal_file(personal, selected_global=selected_global)
    except PersonalMigrationBlockedError as error:
        if error.cache_cleanup:
            logger.warning(
                f"Личная конфигурация {error.path} не переписана ({_OBSTACLES_RU[error.obstacle]}): "
                "личные пути кэша не используются, но остаются в файле."
            )
            return None
        if obstacle == "stop":
            raise
        logger.warning(
            f"Личная конфигурация {error.path} в старом формате не переведена: {_OBSTACLES_RU[error.obstacle]}. "
            "Этой команде она не нужна, работа продолжается."
        )
    if result is not None:
        logger.warning(migration_summary(result))
    if getattr(args, "command", None) != "doctor":
        _warn_leftover_cache_paths(personal, selected_global)
    return result


def _warn_leftover_cache_paths(personal: "Path", selected_global: "Path | None") -> None:
    """Warn once about personal cache paths the shared cache folders make unused.

    A configuration that cannot be read or loaded gives no warning here: the command reports it
    itself, and a selected global file that does not exist yet is fine.
    """
    try:
        paths = leftover_personal_cache_paths(personal, selected_global)
    except (Cveta2Error, OSError, ValueError, RecursionError, RuntimeError):
        # ValueError and RecursionError: a personal file YAML cannot load is left to the command.
        # RuntimeError: a symlink loop that Path.resolve meets in a reference on Python 3.12.
        return
    warn_ignored_personal_paths(paths)


def migration_summary(result: PersonalMigration) -> str:
    """Describe a finished migration by the file, its backup, fixed key names and counts (ADR 0004)."""
    report = result.report
    if report.cache_cleanup:
        return (
            f"Из личной конфигурации {result.path} удалены личные пути кэша (cache, image_cache); "
            f"копия прежнего файла: {result.backup}.\n{_FOLDERS_REPLACE_PATHS}"
        )
    lines = [
        f"Личная конфигурация {result.path} переведена в текущий формат; копия прежнего файла: {result.backup}.",
        "Файл подключён к общей конфигурации (global_config)."
        if report.attached
        else "Файл автономный: общая конфигурация не выбрана.",
        f"Перенесены разделы: {', '.join(report.kept)}." if report.kept else "Перенесённых разделов нет.",
    ]
    if report.dropped:
        dropped = ", ".join(f"{name} (записей: {count})" for name, count in report.dropped)
        lines.append(f"Не перенесены: {dropped}.")
    if report.unknown:
        lines.append(f"Отброшено неизвестных ключей: {report.unknown}.")
    if report.invalid:
        lines.append(f"Отброшены некорректные значения, действуют значения по умолчанию: {', '.join(report.invalid)}.")
    if report.address_dropped:
        lines.append(
            "Адрес CVAT (cvat.host, cvat.organization) из личного файла не сохранён: адрес задаёт общая конфигурация."
        )
    if report.reference_dropped:
        lines.append("Ссылка на общую конфигурацию (global_config, project_config) недоступна и удалена.")
    if report.cache_paths_removed:
        lines.append(_FOLDERS_REPLACE_PATHS)
    if result.leftover_journal:
        lines.append(
            f"Рядом остался файл прерванного прежнего переноса {result.path.name}.migration.json; "
            "он не используется и не удалён."
        )
    return "\n".join(lines)
