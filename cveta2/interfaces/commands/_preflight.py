"""CLI pre-flight: bring an older personal configuration to the current layout before a command runs."""

from typing import TYPE_CHECKING, Final, Literal

from loguru import logger

from cveta2.composition.configuration import (
    PersonalMigration,
    PersonalMigrationBlockedError,
    global_config_from_env,
    migrate_personal_file,
)
from cveta2.interfaces.commands._helpers import config_path_from_args, global_config_from_args

if TYPE_CHECKING:
    import argparse

    from cveta2.composition.configuration import MigrationObstacle

_OBSTACLES_RU: Final["dict[MigrationObstacle, str]"] = {
    "foreign_owner": "файл принадлежит другому пользователю",
    "read_only_file": "файл доступен только для чтения",
    "read_only_directory": "каталог файла закрыт для записи",
    "write_failed": "запись не удалась",
    "changing": "файл менялся во время перевода",
}


def migrate_before_command(
    args: "argparse.Namespace", *, obstacle: Literal["stop", "warn"]
) -> PersonalMigration | None:
    """Migrate the command's personal file when it has an older layout and log one summary.

    The only place a blocked migration becomes a stop (the typed error propagates to the
    command's error boundary) or a warning (the command does not need the personal file).
    """
    selected_global = global_config_from_args(args) or global_config_from_env()
    try:
        result = migrate_personal_file(config_path_from_args(args), selected_global=selected_global)
    except PersonalMigrationBlockedError as error:
        if obstacle == "stop":
            raise
        logger.warning(
            f"Личная конфигурация {error.path} в старом формате не переведена: {_OBSTACLES_RU[error.obstacle]}. "
            "Этой команде она не нужна, работа продолжается."
        )
        return None
    if result is not None:
        logger.warning(migration_summary(result))
    return result


def migration_summary(result: PersonalMigration) -> str:
    """Describe a finished migration by the file, its backup, fixed key names and counts (ADR 0004)."""
    report = result.report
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
    if result.leftover_journal:
        lines.append(
            f"Рядом остался файл прерванного прежнего переноса {result.path.name}.migration.json; "
            "он не используется и не удалён."
        )
    return "\n".join(lines)
