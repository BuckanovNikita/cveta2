"""Interactive personal setup, upgrade and reattachment."""

from typing import TYPE_CHECKING

from cveta2.composition.configuration import get_config_path, global_config_from_env, require_interactive
from cveta2.interfaces.commands.interactive.wizard import SETUP_HINT
from cveta2.interfaces.commands.setup_attachment import run_personal_setup
from cveta2.interfaces.commands.setup_upgrade import upgrade_attachment

if TYPE_CHECKING:
    import argparse


def configure_setup(parser: "argparse.ArgumentParser") -> None:
    """Describe the wizard and its two path selectors."""
    parser.description = (
        "Интерактивно подключить личную конфигурацию к существующей общей конфигурации "
        "и проверить доступ к CVAT и общим каталогам кэша. Повторный запуск позволяет обновить "
        "старый файл, сменить команду или учётные данные. CVETA2_CONFIG выбирает личный файл, "
        "CVETA2_GLOBAL_CONFIG предлагает путь к общему файлу."
    )


def run_setup(_args: "argparse.Namespace") -> None:
    """Verify the attachment before creating or updating the selected personal file."""
    require_interactive(SETUP_HINT)
    config_path = get_config_path()
    global_path = global_config_from_env()
    if config_path.exists():
        upgrade_attachment(config_path, global_path)
    else:
        run_personal_setup(config_path, global_path)
