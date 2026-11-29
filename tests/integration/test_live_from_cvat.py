"""Live ``cveta2 setup --global --from-cvat`` against the session's own CVAT.

Requires a running, seeded session (see ``lifecycle.py up``). The tests create
throwaway projects named after the run tag in the session organization and in
the personal workspace and remove them by ID in ``finally``; the seeded project
is only listed. The command runs in-process through ``CliApp`` with real
configuration files under ``tmp_path``, so its pre-flight, argument parsing and
error translation run as they do for a user.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from cvat_sdk import make_client
from cvat_sdk.core.helpers import get_paginated_collection
from loguru import logger

from cveta2.adapters.config.projects_cache import PERSONAL_WORKSPACE_TITLE
from cveta2.adapters.config.settings import CvatConfig, get_projects_cache_path
from cveta2.adapters.cvat.connection import open_sdk_api
from cveta2.adapters.cvat.sdk_adapter import SdkCvatApiAdapter
from cveta2.interfaces.cli import CliApp
from cveta2.interfaces.commands._bootstrap import open_client
from tests.integration.conftest import _make_sdk_client, make_integration_config, seeded_project_name

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from cveta2.domain.models import ProjectInfo

_SAFE_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_OTHER_HOST = "https://cvat.other.invalid"
_MAX_FILLERS = 200


def _tag() -> str:
    """Return the run tag every object these tests create is named after."""
    return seeded_project_name().split()[0]


def _run(*argv: str) -> None:
    CliApp().run(list(argv))


def _read(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{path} holds no mapping"
    return data


def _write(path: Path, data: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def _credentials() -> dict[str, str]:
    cfg = make_integration_config()
    return {"username": cfg.username or "", "password": cfg.password or ""}


def _definitions(path: Path) -> dict[str, int]:
    """Return the CVAT ID of every project definition of a global file, by key."""
    projects = _read(path).get("projects") or {}
    return {key: int(definition["id"]) for key, definition in projects.items()}


def _expected_keys(listing: list[ProjectInfo], taken: dict[str, int]) -> dict[str, int]:
    """Key every listed project without a definition by the documented rule, in ascending ID.

    The name when it is a safe identifier, not all digits and free, else
    ``project-<ID>``, then ``project-<ID>-2``, ``-3`` while taken.
    """
    keys = dict(taken)
    names = {project.id: project.name for project in reversed(listing)}
    for project_id in sorted(set(names) - set(taken.values())):
        name = names[project_id]
        if _SAFE_KEY.fullmatch(name) and not name.isdigit() and name not in keys:
            key = name
        else:
            key, suffix = f"project-{project_id}", 1
            while key in keys:
                suffix += 1
                key = f"project-{project_id}-{suffix}"
        keys[key] = project_id
    return keys


class _Projects:
    """Projects one test creates, each in its own workspace, removed by ID."""

    def __init__(self) -> None:
        self._sdk = _make_sdk_client()
        self._organization = self._sdk.organization_slug or ""
        self._owned: list[tuple[str, int]] = []

    def create(self, name: str, *, personal: bool = False) -> int:
        slug = "" if personal else self._organization
        self._sdk.organization_slug = slug
        project = self._sdk.projects.create({"name": name, "labels": [{"name": "person"}]})
        self._owned.append((slug, int(project.id)))
        return int(project.id)

    def first_page(self) -> tuple[int, int, bool]:
        """Return the organization's project count, the length of the server's first page and whether more follow."""
        self._sdk.organization_slug = self._organization
        page, _ = self._sdk.api_client.projects_api.list(page=1)
        return int(page.count), len(page.results), bool(page.next)

    def raw_ids(self, slug: str | None) -> set[int]:
        """List every project ID with ``X-Organization: slug``; ``None`` sends no header."""
        self._sdk.organization_slug = slug
        return {int(p.id) for p in get_paginated_collection(self._sdk.api_client.projects_api.list_endpoint)}

    def remove_all(self) -> None:
        failures: list[str] = []
        try:
            for slug, project_id in reversed(self._owned):
                self._sdk.organization_slug = slug
                try:
                    self._sdk.api_client.projects_api.destroy(project_id)
                except Exception as error:  # noqa: BLE001 - every owned project must get its removal attempt
                    failures.append(f"{project_id}: {type(error).__name__}")
        finally:
            self._sdk.close()
        assert not failures, f"projects not removed: {failures}"


@pytest.fixture
def projects() -> Iterator[_Projects]:
    owned = _Projects()
    try:
        yield owned
    finally:
        owned.remove_all()


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    """Every loguru message at the default sink's level (DEBUG)."""
    lines: list[str] = []
    handler = logger.add(lambda message: lines.append(message.record["message"]), level="DEBUG")
    try:
        yield lines
    finally:
        logger.remove(handler)


@pytest.fixture
def logins(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the host of every SDK login the product starts; the login itself still runs."""
    hosts: list[str] = []

    def recording(**kwargs: Any) -> Any:
        hosts.append(str(kwargs.get("host")))
        return make_client(**kwargs)

    monkeypatch.setattr("cveta2.adapters.cvat.connection.make_client", recording)
    return hosts


@pytest.fixture(autouse=True)
def _no_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")


def _listing(organization: str | None) -> list[ProjectInfo]:
    """List the projects of *organization* through the product's own adapter; ``None`` is the personal workspace."""
    sdk = _make_sdk_client()
    try:
        adapter = SdkCvatApiAdapter(sdk)
        adapter.set_organization(organization)
        return adapter.list_projects()
    finally:
        sdk.close()


def _from_cvat(personal: Path, target: Path, *argv: str) -> None:
    _run("setup", "--config", str(personal), "--global", "--global-config", str(target), "--from-cvat", *argv)


def test_from_cvat_defines_every_organization_project_then_only_adds(  # noqa: PLR0913, PLR0915, PLR0917 - one owned listing, re-run and extension
    tmp_path: Path,
    isolated_config_path: Path,
    projects: _Projects,
    log_lines: list[str],
    capfd: pytest.CaptureFixture[str],
    recwarn: pytest.WarningsRecorder,
) -> None:
    cfg = make_integration_config()
    organization = cfg.organization or ""
    tag = _tag()
    # The run tag carries the session's timestamp, so its digits name a project no earlier run left behind.
    digits = "".join(ch for ch in tag if ch.isdigit())
    names = [f"{tag}-safe", f"{tag} Проект с пробелом", digits, f"{tag}-dup", f"{tag}-dup"]
    for name in names:
        projects.create(name)
    for index in range(_MAX_FILLERS):
        _count, _size, more = projects.first_page()
        if more:
            break
        projects.create(f"{tag} page-{index}")
    count, page_size, more = projects.first_page()
    assert more, "the organization's project list still fits on one page"

    personal = _write(isolated_config_path, {"cvat": _credentials()})
    target = tmp_path / "team" / "global-config.yaml"
    target.parent.mkdir()
    d1, d2 = tmp_path / "disk01" / "cveta2-cache", tmp_path / "disk02" / "cveta2-cache"
    d1.parent.mkdir()
    d2.parent.mkdir()
    flags = ("--host", f"{cfg.host}/", "--organization", organization)
    _from_cvat(personal, target, *flags, "--cache-folder", str(d1), "--cache-folder", str(d2))
    listing = _listing(organization)

    assert len(listing) == count > page_size, "the product's listing must cover every page"
    written = _read(target)
    defined = _definitions(target)
    assert defined == _expected_keys(listing, {})
    assert sorted(defined.values()) == sorted({p.id for p in listing})
    duplicates = sorted(p.id for p in listing if p.name == f"{tag}-dup")
    assert len(duplicates) == 2
    assert defined[f"{tag}-dup"] == duplicates[0]
    assert defined[f"project-{duplicates[1]}"] == duplicates[1]
    ids_by_name = {p.name: p.id for p in listing}
    assert defined[f"{tag}-safe"] == ids_by_name[f"{tag}-safe"]
    assert defined[f"project-{ids_by_name[digits]}"] == ids_by_name[digits]
    assert defined[f"project-{ids_by_name[f'{tag} Проект с пробелом']}"] == ids_by_name[f"{tag} Проект с пробелом"]
    assert written["cvat"] == {"host": cfg.host.rstrip("/"), "organization": organization}
    assert written["cache_folders"] == [str(d1), str(d2)]
    assert written["local_overrides"] is True
    for root in (d1, d2):
        assert root.is_dir()
        assert root.stat().st_mode & 0o7777 == 0o2775
    attached = _read(personal)
    assert attached["schema_version"] == 1
    assert attached["global_config"] == str(target.resolve())
    # Compared outside the assert, so a failure does not print the session password.
    kept = attached["cvat"] == _credentials()
    assert kept, "the personal file must keep its credentials"
    cache_path = get_projects_cache_path(personal)
    assert cache_path.parent == personal.parent
    cache = _read(cache_path)
    entries = [org for org in cache["organizations"] if org["slug"] == organization]
    assert len(entries) == 1
    assert sorted((p["id"], p["name"]) for p in entries[0]["projects"]) == sorted((p.id, p.name) for p in listing)

    captured = capfd.readouterr()
    shown = "\n".join([*log_lines, captured.out, captured.err, *(str(w.message) for w in recwarn)])
    # Positive control: the sink and the capture see the product's own summary lines.
    assert f"Создана и подключена общая конфигурация {target}" in shown
    assert f"добавлено описаний проектов: {len(listing)}, уже были описаны: 0" in shown
    assert "Общие каталоги кэша (cache_folders) записаны: 2" in shown
    host_port = cfg.host.split("://", 1)[1].rstrip("/")
    secrets = {host_port, organization, cfg.username or "", cfg.password or "", *(p.name for p in listing)}
    # A count, not the values: a failure must not print what it found.
    leaked = sum(1 for value in secrets if value and value in shown)
    assert leaked == 0, f"the output must hold counts and paths only; {leaked} values leaked"

    before, inode = target.read_bytes(), target.stat().st_ino
    log_lines.clear()
    _from_cvat(personal, target, *flags, "--cache-folder", str(d1), "--cache-folder", str(d2))
    assert target.read_bytes() == before
    assert target.stat().st_ino == inode
    assert f"Общая конфигурация {target} не изменена." in log_lines
    assert f"Общая конфигурация {target}: добавлено описаний проектов: 0, уже были описаны: {len(listing)}" in log_lines

    old = _definitions(target)
    added = projects.create(f"{tag}-added")
    log_lines.clear()
    _from_cvat(personal, target, *flags)
    extended = _definitions(target)
    assert extended == _expected_keys(_listing(organization), old)
    assert {key: extended[key] for key in old} == old
    assert set(extended.values()) - set(old.values()) == {added}
    assert extended[f"{tag}-added"] == added
    assert _read(target)["cache_folders"] == [str(d1), str(d2)]
    assert f"Общая конфигурация {target}: добавлено описаний проектов: 1, уже были описаны: {len(old)}" in log_lines


def test_from_cvat_refusals_write_nothing(tmp_path: Path, isolated_config_path: Path, logins: list[str]) -> None:
    cfg = make_integration_config()
    organization = cfg.organization or ""
    wrong = f"wrong-{_tag()}"
    personal = _write(isolated_config_path, {"cvat": {"username": cfg.username, "password": wrong}})
    personal_bytes = personal.read_bytes()
    target = tmp_path / "global-config.yaml"
    d1, d2 = tmp_path / "disk01" / "cveta2-cache", tmp_path / "disk02" / "cveta2-cache"
    d1.parent.mkdir()
    d2.parent.mkdir()
    with pytest.raises(SystemExit) as refused:
        _from_cvat(
            personal,
            target,
            "--host",
            cfg.host,
            "--organization",
            organization,
            "--cache-folder",
            str(d1),
            "--cache-folder",
            str(d2),
        )
    assert logins == [cfg.host.rstrip("/")], "the wrong password must reach the server's login"
    assert refused.value.code
    assert wrong not in str(refused.value.code)
    assert not target.exists()
    assert not d1.exists()
    assert not d2.exists()
    assert personal.read_bytes() == personal_bytes
    assert not get_projects_cache_path(personal).exists()

    _write(isolated_config_path, {"cvat": _credentials()})
    personal_bytes = personal.read_bytes()
    other = _write(
        tmp_path / "other-global.yaml",
        {"schema_version": 1, "cvat": {"host": _OTHER_HOST, "organization": organization}, "projects": {}},
    )
    other_bytes = other.read_bytes()
    logins.clear()
    with pytest.raises(SystemExit) as differs:
        _from_cvat(personal, other, "--host", cfg.host, "--organization", organization)
    assert "--host" in str(differs.value.code)
    assert logins == [], "a target of another server is refused before login"
    assert other.read_bytes() == other_bytes
    assert personal.read_bytes() == personal_bytes


@pytest.fixture(scope="module")
def personal_project() -> Iterator[tuple[int, str]]:
    """One project of this run in the user's personal workspace."""
    owned = _Projects()
    try:
        name = f"{_tag()} personal"
        yield owned.create(name, personal=True), name
    finally:
        owned.remove_all()


def _personal_target(tmp_path: Path, isolated_config_path: Path) -> tuple[Path, Path]:
    """Run ``--from-cvat`` without an organization into a new target; return the personal file and the target."""
    cfg = make_integration_config()
    personal = _write(isolated_config_path, {"cvat": _credentials()})
    target = tmp_path / "personal-global.yaml"
    _from_cvat(personal, target, "--host", cfg.host)
    return personal, target


def _listing_without_organization() -> list[ProjectInfo]:
    """List the projects of a session opened without an organization, as the product opens one."""
    cfg = make_integration_config()
    with open_sdk_api(CvatConfig(host=cfg.host, username=cfg.username, password=cfg.password)) as adapter:
        return adapter.list_projects()


def _server_views() -> dict[str, set[int]]:
    """Project IDs the server lists in each organization context, read at one moment with the raw SDK.

    On the live server ``X-Organization: ""`` lists the personal workspace
    only, no header lists every project the user can reach, organizations
    included, and a slug lists that organization.
    """
    raw = _Projects()
    try:
        return {
            "organization": raw.raw_ids(make_integration_config().organization),
            "empty header": raw.raw_ids(""),
            "no header": raw.raw_ids(None),
        }
    finally:
        raw.remove_all()


def _seeded_project_id() -> int:
    """Return the ID of the session's seeded project, which lives in the session organization."""
    matches = [p.id for p in _listing(make_integration_config().organization) if p.name == seeded_project_name()]
    if len(matches) != 1:
        pytest.fail(f"expected one seeded project in the session organization, found {len(matches)}")
    return matches[0]


def test_from_cvat_without_organization_defines_every_reachable_project(
    tmp_path: Path, isolated_config_path: Path, personal_project: tuple[int, str]
) -> None:
    personal_id, _name = personal_project
    seeded_id = _seeded_project_id()
    personal, target = _personal_target(tmp_path, isolated_config_path)

    written = _read(target)
    assert written["cvat"].get("organization") is None
    listing = _listing_without_organization()
    views = _server_views()
    print(f"server views: { {key: sorted(ids) for key, ids in views.items()} }")  # noqa: T201 - recorded server fact
    defined = _definitions(target)
    assert defined == _expected_keys(listing, {})
    assert {personal_id, seeded_id} <= set(defined.values())
    # Without a header CVAT lists everything this user can reach; an empty header would have listed the
    # personal workspace alone, which does not hold the seeded organization project.
    assert set(defined.values()) == views["no header"]
    assert seeded_id not in views["empty header"]
    cache = _read(get_projects_cache_path(personal))
    entry = next(org for org in cache["organizations"] if org["slug"] == "")
    assert entry["name"] == PERSONAL_WORKSPACE_TITLE
    assert {p["id"] for p in entry["projects"]} == {p.id for p in listing}


def test_a_global_file_without_organization_fetches_its_personal_project(
    tmp_path: Path, isolated_config_path: Path, personal_project: tuple[int, str]
) -> None:
    """An ordinary command through the new file resolves the personal project by its name."""
    _personal_id, personal_name = personal_project
    _personal_target(tmp_path, isolated_config_path)
    out = tmp_path / "out"
    _run("fetch", "-p", personal_name, "--no-images", "-o", str(out))
    assert (out / "dataset.csv").is_file()


def test_a_global_file_without_organization_lists_the_projects_it_defines(
    tmp_path: Path, isolated_config_path: Path, personal_project: tuple[int, str]
) -> None:
    """Commands through a global file without an organization list exactly what ``--from-cvat`` defined.

    Such a session sends no ``X-Organization`` header, and the server then
    lists every project the user can reach, the organization's included.
    """
    personal_id, _name = personal_project
    _personal, target = _personal_target(tmp_path, isolated_config_path)
    defined = set(_definitions(target).values())
    if personal_id not in defined:
        pytest.fail("--from-cvat did not define the personal project")

    with open_client() as client:
        seen = {p.id for p in client.list_projects()}
    assert seen == defined


def test_a_global_file_without_organization_reaches_an_organization_project(
    tmp_path: Path, isolated_config_path: Path, personal_project: tuple[int, str]
) -> None:
    """The seeded project of the session organization is defined in the new file, and a command fetches it."""
    del personal_project
    _personal, target = _personal_target(tmp_path, isolated_config_path)
    seeded_id = _seeded_project_id()
    if seeded_id not in _definitions(target).values():
        pytest.fail("--from-cvat did not define the seeded organization project")
    out = tmp_path / "out"
    # fetch-task takes a project's name or ID, not its definition key; the seeded name is unique to this session.
    _run("fetch-task", "-p", seeded_project_name(), "-t", "normal", "--no-images", "--no-cache", "-o", str(out))
    assert (out / "dataset.csv").is_file()
