"""`cveta2 setup --global --from-cvat`: create or extend the global configuration.

The project definitions come from the projects of a CVAT organization.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import ValidationError

from cveta2.composition.configuration import read_config
from cveta2.domain.errors import Cveta2Error
from cveta2.domain.managed.models import CvatIdentity

if TYPE_CHECKING:
    import argparse


@dataclass(frozen=True)
class AddressSources:
    """Every place the CVAT address of --from-cvat may come from, read once before login."""

    target_path: Path  # resolved target path
    personal_path: Path
    target: CvatIdentity | None = None  # the existing target's own cvat block
    host: str | None = None  # --host as typed
    organization: str | None = None  # --organization as typed ("" = personal workspace)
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
