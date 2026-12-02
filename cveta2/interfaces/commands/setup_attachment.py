"""Select and verify the team workspace and shared folders before saving a personal attachment."""

from contextvars import copy_context
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from cveta2.composition.client import CvatClient
from cveta2.composition.configuration import (
    CvatConfig,
    NetworkConfig,
    create_personal_file,
    personal_document,
    read_global_file,
)
from cveta2.composition.files import probe_cache_folder
from cveta2.composition.runtime import configure_network
from cveta2.domain.errors import CvatApiError, Cveta2Error
from cveta2.interfaces.commands.interactive import primitives, wizard

if TYPE_CHECKING:
    from cveta2.domain.configuration.models import CvatIdentity, ProjectConfig


def choose_team(suggested: Path | None) -> "tuple[Path, ProjectConfig]":
    """Ask which team file to use and show its identity before asking for credentials."""
    default = str(suggested) if suggested else ""
    suffix = f" [{default}]" if suggested else ""
    answer = primitives.text(f"Файл общей конфигурации{suffix}: ", hint=wizard.SETUP_HINT, default=default)
    if not answer:
        raise Cveta2Error("Укажите существующий файл общей конфигурации.")
    path = Path(answer).expanduser().resolve()
    team = read_global_file(path)
    logger.info(f"Сервер CVAT: {team.cvat.host}. Организация: {team.cvat.organization or 'личное пространство'}.")
    if not team.cache_folders:
        raise Cveta2Error(f"В общей конфигурации {path} нет общих каталогов кэша (cache_folders).")
    logger.info("Общие каталоги кэша: " + ", ".join(team.cache_folders))
    return path, team


def prompt_login(identity: "CvatIdentity") -> CvatConfig:
    """Collect fresh credentials for the selected host with a hidden password prompt."""
    username = primitives.text("Имя пользователя CVAT: ", hint=wizard.SETUP_HINT, allow_empty=False)
    password = wizard.prompt_password()
    if not password:
        raise Cveta2Error("Для проверки доступа нужен пароль CVAT.")
    return CvatConfig(host=identity.host, organization=identity.organization, username=username, password=password)


def _verify_workspace(candidate: CvatConfig, identity: "CvatIdentity") -> None:
    """Apply runtime controls while keeping only the explicitly accepted credentials."""
    configure_network(NetworkConfig().with_environment())
    timeout = CvatConfig.from_env().request_timeout
    login = candidate.model_copy(update={"request_timeout": timeout})
    try:
        with CvatClient(login) as client:
            client.set_organization(identity.organization)
            client.list_projects()
    except CvatApiError as error:
        # The remote response may echo credentials. Only its status is suitable for the setup transcript.
        status = f" (HTTP {error.status_code})" if error.status_code else ""
        raise Cveta2Error(f"Не удалось проверить доступ к рабочему пространству CVAT{status}.") from None


def verify_attachment(team: "ProjectConfig", candidate: CvatConfig) -> None:
    """Read the selected workspace and test every folder. An empty workspace and one usable folder suffice."""
    if candidate.host != team.cvat.host:
        raise Cveta2Error("Адрес для проверки учётных данных отличается от сервера общей конфигурации.")
    copy_context().run(_verify_workspace, candidate, team.cvat)
    usable = False
    for folder in team.cache_folders:
        try:
            probe_cache_folder(Path(folder))
        except OSError as error:
            reason = error.strerror or type(error).__name__
            logger.warning(f"Общий каталог кэша {folder}: проверка не удалась ({reason}).")
        else:
            logger.info(f"Общий каталог кэша {folder}: запись, чтение и удаление проверены.")
            usable = True
    if not usable:
        raise Cveta2Error("Нет доступного для чтения и записи общего каталога кэша.")


def check_team_unchanged(selected: Path, verified: "ProjectConfig") -> None:
    """Ensure that the selected file still points to the tested server, workspace and folders."""
    current = read_global_file(selected)
    if current.cvat != verified.cvat or current.cache_folders != verified.cache_folders:
        raise Cveta2Error(f"Адрес CVAT или каталоги кэша в файле {selected} изменились. Повторите cveta2 setup.")


def run_personal_setup(config_path: Path, global_path: Path | None) -> None:
    """Verify a first-time attachment before publishing the personal file."""
    selected, team = choose_team(global_path)
    candidate = prompt_login(team.cvat)
    verify_attachment(team, candidate)
    check_team_unchanged(selected, team)
    create_personal_file(config_path, personal_document(selected, candidate))
    logger.info(f"Общая конфигурация {selected} подключена. Личная конфигурация сохранена в {config_path}.")
