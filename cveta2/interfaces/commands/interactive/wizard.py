"""Terminal interaction shared by personal setup and upgrade."""

import warnings
from getpass import GetPassWarning

from cveta2.composition.configuration import require_interactive
from cveta2.domain.errors import InteractiveModeRequiredError
from cveta2.interfaces.commands.interactive import primitives

SETUP_HINT = "Для настройки личной конфигурации запустите cveta2 setup в терминале."


def prompt_password() -> str:
    """Ask for the candidate password without echo."""
    require_interactive(SETUP_HINT)
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            return primitives.prompt_password("Пароль CVAT: ")
        except GetPassWarning:
            raise InteractiveModeRequiredError("Терминал не поддерживает скрытый ввод пароля.") from None
