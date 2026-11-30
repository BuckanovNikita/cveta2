"""Review, verify and commit an upgrade or reattachment from the original personal bytes."""

from typing import TYPE_CHECKING

from loguru import logger

from cveta2.composition.configuration import CvatConfig, PersonalSnapshot, personal_document
from cveta2.domain.errors import Cveta2Error
from cveta2.interfaces.commands import setup_attachment
from cveta2.interfaces.commands.interactive import primitives, wizard

if TYPE_CHECKING:
    from pathlib import Path

    from cveta2.domain.configuration.models import CvatIdentity


def _candidate(snapshot: PersonalSnapshot, identity: "CvatIdentity", old_hosts: set[str]) -> CvatConfig:
    username, password = snapshot.cvat.get("username"), snapshot.cvat.get("password")
    if old_hosts and old_hosts != {identity.host}:
        logger.info("Сохранённый адрес CVAT отличается от выбранного. Введите логин и пароль для выбранного сервера.")
    elif isinstance(username, str) and username and isinstance(password, str) and password:
        message = (
            "Использовать сохранённые логин и пароль для этого сервера?"
            if old_hosts
            else "Прежний сервер неизвестен. Отправить сохранённые логин и пароль на выбранный сервер?"
        )
        if primitives.confirm(message, default=bool(old_hosts), hint=wizard.SETUP_HINT, on_cancel="exit"):
            return CvatConfig(
                host=identity.host, organization=identity.organization, username=username, password=password
            )
    return setup_attachment.prompt_login(identity)


def upgrade_attachment(config_path: "Path", global_path: "Path | None") -> None:
    """Only the user's confirmation can authorize replacing the exact reviewed file."""
    snapshot = PersonalSnapshot.read(config_path)
    old_hosts = snapshot.saved_hosts()
    selected, team = setup_attachment.choose_team(global_path or snapshot.reference)
    if selected.samefile(config_path):
        raise Cveta2Error("Для личной и общей конфигурации нужны разные файлы.")
    candidate = _candidate(snapshot, team.cvat, old_hosts)
    document = personal_document(selected, candidate)
    logger.info("Сохраняются версия формата, путь к общей конфигурации, логин и пароль CVAT.")
    if snapshot.document.get("schema_version") != document["schema_version"]:
        known = {
            "cache",
            "image_cache",
            "network",
            "upload",
            "projects",
            "datasets",
            "overrides",
            "sync_roots",
            "ignore",
            "clearml",
        }
        dropped = sorted(known.intersection(snapshot.document))
        dropped.extend(f"cvat.{key}" for key in ("host", "organization", "request_timeout") if key in snapshot.cvat)
        if dropped:
            logger.info("Удаляются личные настройки: " + ", ".join(dropped) + ".")
        logger.info("Прочие прежние параметры будут отброшены. Исходный файл останется в закрытой резервной копии.")
    if not primitives.confirm("Проверить доступ и сохранить эту конфигурацию?", hint=wizard.SETUP_HINT):
        raise Cveta2Error("Настройка отменена.")
    setup_attachment.verify_attachment(team, candidate)
    setup_attachment.check_team_unchanged(selected, team)
    backup = snapshot.replace(document)
    if backup:
        logger.info(f"Резервная копия прежней конфигурации: {backup}")
    logger.info(f"Доступ проверен. Личная конфигурация: {config_path}")
