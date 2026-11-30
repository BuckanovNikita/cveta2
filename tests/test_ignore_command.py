"""Behavioural coverage for ``cveta2 ignore``.

The command re-implements add/remove over ``IgnoreConfig`` rather than
delegating to ``api.ignore``, so the two can drift; these tests pin the
command's own behaviour, including the remove-miss warning that the api
layer does not emit.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from cveta2.adapters.config.project import SharedConfigConflictError
from cveta2.adapters.config.settings import IgnoreConfig
from cveta2.cli import main
from cveta2.domain.configuration.models import ConfigurationError
from cveta2.domain.errors import TaskNotFoundError
from cveta2.interfaces.commands.ignore import run_ignore
from tests.fixtures.fake_cvat_api import FakeCvatApi
from tests.helpers import (
    CFG,
    build_fake,
    client_with_api,
    parse_cli_args,
    patch_cli_client,
    write_split_config_yaml,
    write_test_config,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from cveta2.adapters.config.settings import CvatConfig
    from cveta2.composition.client import CvatClient
    from tests.fixtures.fake_cvat_project import LoadedFixtures


_ASK_SELECT = "cveta2.interfaces.commands.interactive._questionary.ask_select"
_ASK_CHECKBOX = "cveta2.interfaces.commands.interactive._questionary.ask_checkbox"
_ASK_TEXT = "cveta2.interfaces.commands.interactive._questionary.ask_text"
_ASK_CONFIRM = "cveta2.interfaces.commands.interactive._questionary.ask_confirm"


@pytest.fixture
def terminal_user(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate a person at a terminal: prompts are allowed and stdin is a tty."""
    monkeypatch.delenv("CVETA2_NO_INTERACTIVE", raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)


@pytest.fixture
def fake(coco8_fixtures: LoadedFixtures) -> LoadedFixtures:
    return build_fake(coco8_fixtures, ["normal"], statuses=["completed"])


@pytest.fixture(autouse=True)
def shared_ignore_config(test_config: Path, fake: LoadedFixtures) -> None:
    """Policy-command tests attach an explicit shared project definition."""
    write_split_config_yaml(test_config, project_ids={fake.project.name: fake.project.id})


@contextmanager
def _another_writer_saving(personal: Path) -> Iterator[None]:
    """Hold the shared configuration's lock, as a concurrent cveta2 save does.

    The command's own save then fails with :class:`SharedConfigConflictError`.
    """
    import fcntl  # POSIX only; the tests using it are skipped on Windows

    shared = personal.with_name(f"{personal.stem}-projects.yaml")
    with shared.with_name(f".{shared.name}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


_posix_lock = pytest.mark.skipif(sys.platform == "win32", reason="holds the lock with fcntl")


def _store(fake: LoadedFixtures) -> None:
    """Put the fake project's first task on its ignore list."""
    task = fake.tasks[0]
    cfg = IgnoreConfig.load()
    cfg.add_task(fake.project.name, task.id, task.name)
    cfg.save()


def _run(fake: LoadedFixtures, *argv: str) -> None:
    """Dispatch ``cveta2 ignore -p <project>`` against a fake-backed client."""
    client = client_with_api(FakeCvatApi(fake))

    def make_client(_cfg: CvatConfig, **_kw: object) -> CvatClient:
        return client

    args = parse_cli_args("ignore", "-p", fake.project.name, *argv)
    with patch_cli_client(factory=make_client, config=CFG):
        run_ignore(args)


def _main(fake: LoadedFixtures, *argv: str) -> None:
    """Run the public CLI with a real client backed by the recorded CVAT data."""
    with patch_cli_client(client_with_api(FakeCvatApi(fake)), config=CFG):
        main(["ignore", "-p", fake.project.name, *argv])


def _replay_add(fake: LoadedFixtures, refusal: SystemExit) -> None:
    message = str(refusal)
    for flag in ("--add", "--description", "--silent"):
        assert flag in message
    assert "--task" not in message
    task = fake.tasks[0]
    _main(fake, "--add", str(task.id), "--description", "дубликат", "--silent")
    (entry,) = IgnoreConfig.load().get_ignored_entries(fake.project.name)
    assert (entry.id, entry.description, entry.silent) == (task.id, "дубликат", True)


class TestAdd:
    def test_add_persists_every_field(self, fake: LoadedFixtures) -> None:
        task = fake.tasks[0]

        _run(fake, "--add", str(task.id), "--description", "дубликаты", "--silent")

        entries = IgnoreConfig.load().get_ignored_entries(fake.project.name)
        assert [(e.id, e.name, e.description, e.silent) for e in entries] == [(task.id, task.name, "дубликаты", True)]

    def test_add_defaults_are_not_silent_and_carry_no_description(self, fake: LoadedFixtures) -> None:
        _run(fake, "--add", str(fake.tasks[0].id))

        entry = IgnoreConfig.load().get_ignored_entries(fake.project.name)[0]
        assert (entry.description, entry.silent) == ("", False)

    def test_re_adding_an_ignored_task_warns_and_changes_nothing(
        self, fake: LoadedFixtures, capture_logs: list[str]
    ) -> None:
        """``--add 456 --silent`` on an already-ignored task used to claim success.

        The entry stayed loud and the per-fetch warning kept firing; the user
        must be told the flags were not applied and how to apply them.
        """
        task = fake.tasks[0]
        _run(fake, "--add", str(task.id))

        _run(fake, "--add", str(task.id), "--silent", "--description", "шум")

        assert any("уже в ignore-списке" in line for line in capture_logs)
        entries = IgnoreConfig.load().get_ignored_entries(fake.project.name)
        assert [(e.id, e.description, e.silent) for e in entries] == [(task.id, "", False)]

    def test_a_task_can_be_named_instead_of_numbered(self, fake: LoadedFixtures) -> None:
        task = fake.tasks[0]

        _run(fake, "--add", task.name)

        assert IgnoreConfig.load().get_ignored_tasks(fake.project.name) == [task.id]

    def test_an_unknown_selector_is_rejected_before_anything_is_written(self, fake: LoadedFixtures) -> None:
        with pytest.raises(TaskNotFoundError):
            _run(fake, "--add", "no-such-task")

        assert IgnoreConfig.load().get_ignored_entries(fake.project.name) == []

    def test_a_saved_addition_is_reported(self, fake: LoadedFixtures, capture_info_logs: list[str]) -> None:
        """Guard: deferring the success line until after the save must not drop it."""
        _run(fake, "--add", str(fake.tasks[0].id))

        assert sum("добавлена в ignore-список" in line for line in capture_info_logs) == 1

    def test_a_failed_save_reports_no_addition(
        self, fake: LoadedFixtures, test_config: Path, capture_info_logs: list[str]
    ) -> None:
        """A personal config without shared configuration cannot hold ignore lists.

        The save fails after the task is resolved; the user must not first be
        told that the task was added.
        """
        write_test_config(test_config)

        with pytest.raises(ConfigurationError):
            _run(fake, "--add", str(fake.tasks[0].id))

        assert not any("добавлена" in line for line in capture_info_logs)
        assert IgnoreConfig.load().get_ignored_entries(fake.project.name) == []


class TestRemove:
    def test_remove_drops_only_the_named_entry(self, fake: LoadedFixtures) -> None:
        task = fake.tasks[0]
        cfg = IgnoreConfig.load()
        cfg.add_task(fake.project.name, task.id, task.name)
        cfg.add_task(fake.project.name, 9999, "оставить")
        cfg.save()

        _run(fake, "--remove", str(task.id))

        assert IgnoreConfig.load().get_ignored_tasks(fake.project.name) == [9999]

    def test_removing_a_task_that_was_never_ignored_warns(
        self,
        fake: LoadedFixtures,
        capture_logs: list[str],
    ) -> None:
        """The api layer stays silent here; the command deliberately does not."""
        _run(fake, "--remove", str(fake.tasks[0].id))

        assert any("не найдена" in line for line in capture_logs)

    def test_a_non_decimal_digit_selector_is_treated_as_a_task_name(self, fake: LoadedFixtures) -> None:
        """``'²'.isdigit()`` is true but ``int('²')`` raises ``ValueError``."""
        with pytest.raises(TaskNotFoundError):
            _run(fake, "--remove", "²")

    def test_naming_one_task_by_id_and_by_name_removes_it_once(
        self,
        fake: LoadedFixtures,
        capture_info_logs: list[str],
    ) -> None:
        task = fake.tasks[0]
        _store(fake)

        _run(fake, "--remove", str(task.id), task.name)

        assert not any("не найдена" in line for line in capture_info_logs)
        assert sum("удалена из ignore-списка" in line for line in capture_info_logs) == 1
        assert IgnoreConfig.load().get_ignored_tasks(fake.project.name) == []

    @_posix_lock
    def test_a_failed_save_reports_no_removal(
        self, fake: LoadedFixtures, test_config: Path, capture_info_logs: list[str]
    ) -> None:
        _store(fake)

        with _another_writer_saving(test_config), pytest.raises(SharedConfigConflictError):
            _run(fake, "--remove", str(fake.tasks[0].id))

        assert not any("удалена" in line for line in capture_info_logs)
        assert IgnoreConfig.load().get_ignored_tasks(fake.project.name) == [fake.tasks[0].id]


@pytest.mark.usefixtures("terminal_user")
class TestInteractive:
    def test_the_menu_hint_names_the_non_interactive_flags(
        self, fake: LoadedFixtures, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The project is already given with -p; the hint must not ask for it."""
        monkeypatch.setenv("CVETA2_NO_INTERACTIVE", "true")

        with pytest.raises(SystemExit) as excinfo:
            _main(fake)

        assert "--add" in str(excinfo.value)
        assert "--project / -p" not in str(excinfo.value)
        assert "--list" in str(excinfo.value)
        _main(fake, "--list")

    def test_the_task_picker_hint_names_add(self, fake: LoadedFixtures) -> None:
        with (
            patch(_ASK_SELECT, return_value="add"),
            patch(_ASK_CHECKBOX, side_effect=EOFError),
            pytest.raises(SystemExit) as excinfo,
        ):
            _main(fake)

        _replay_add(fake, excinfo.value)

    def test_the_description_prompt_hint_names_add(self, fake: LoadedFixtures) -> None:
        with (
            patch(_ASK_SELECT, return_value="add"),
            patch(_ASK_CHECKBOX, return_value=[fake.tasks[0].id]),
            patch(_ASK_TEXT, side_effect=EOFError),
            pytest.raises(SystemExit) as excinfo,
        ):
            _main(fake)

        _replay_add(fake, excinfo.value)

    def test_the_silent_prompt_hint_names_add(self, fake: LoadedFixtures) -> None:
        with (
            patch(_ASK_SELECT, return_value="add"),
            patch(_ASK_CHECKBOX, return_value=[fake.tasks[0].id]),
            patch(_ASK_TEXT, return_value=""),
            patch(_ASK_CONFIRM, side_effect=EOFError),
            pytest.raises(SystemExit) as excinfo,
        ):
            _main(fake)

        _replay_add(fake, excinfo.value)

    def test_the_remove_prompt_hint_names_remove(self, fake: LoadedFixtures) -> None:
        _store(fake)

        with (
            patch(_ASK_SELECT, return_value="remove"),
            patch(_ASK_CHECKBOX, side_effect=EOFError),
            pytest.raises(SystemExit) as excinfo,
        ):
            _main(fake)

        assert "--remove" in str(excinfo.value)
        assert "--task" not in str(excinfo.value)
        _main(fake, "--remove", str(fake.tasks[0].id))
        assert IgnoreConfig.load().get_ignored_tasks(fake.project.name) == []

    def test_a_saved_interactive_addition_is_reported(self, fake: LoadedFixtures, capture_info_logs: list[str]) -> None:
        """Guard: deferring the success line until after the save must not drop it."""
        with (
            patch(_ASK_SELECT, side_effect=["add", "exit"]),
            patch(_ASK_CHECKBOX, return_value=[fake.tasks[0].id]),
            patch(_ASK_TEXT, return_value=""),
            patch(_ASK_CONFIRM, return_value=False),
        ):
            _run(fake)

        assert sum("добавлена" in line for line in capture_info_logs) == 1
        assert IgnoreConfig.load().get_ignored_tasks(fake.project.name) == [fake.tasks[0].id]

    def test_a_failed_save_reports_no_interactive_addition(
        self, fake: LoadedFixtures, test_config: Path, capture_info_logs: list[str]
    ) -> None:
        write_test_config(test_config)

        with (
            patch(_ASK_SELECT, side_effect=["add", "exit"]),
            patch(_ASK_CHECKBOX, return_value=[fake.tasks[0].id]),
            patch(_ASK_TEXT, return_value=""),
            patch(_ASK_CONFIRM, return_value=False),
            pytest.raises(ConfigurationError),
        ):
            _run(fake)

        assert not any("добавлена" in line for line in capture_info_logs)

    @_posix_lock
    def test_a_failed_save_reports_no_interactive_removal(
        self, fake: LoadedFixtures, test_config: Path, capture_info_logs: list[str]
    ) -> None:
        _store(fake)

        with (
            patch(_ASK_SELECT, side_effect=["remove", "exit"]),
            patch(_ASK_CHECKBOX, return_value=[fake.tasks[0].id]),
            _another_writer_saving(test_config),
            pytest.raises(SharedConfigConflictError),
        ):
            _run(fake)

        assert not any("удалена" in line for line in capture_info_logs)

    def test_a_saved_interactive_removal_is_reported(self, fake: LoadedFixtures, capture_info_logs: list[str]) -> None:
        """Guard: deferring the success line until after the save must not drop it."""
        _store(fake)

        with (
            patch(_ASK_SELECT, side_effect=["remove", "exit"]),
            patch(_ASK_CHECKBOX, return_value=[fake.tasks[0].id]),
        ):
            _run(fake)

        assert sum("удалена" in line for line in capture_info_logs) == 1
        assert IgnoreConfig.load().get_ignored_tasks(fake.project.name) == []


class TestList:
    def test_list_reports_entries_without_opening_a_client(
        self, capture_info_logs: list[str], fake: LoadedFixtures
    ) -> None:
        cfg = IgnoreConfig.load()
        cfg.add_task(fake.project.name, 7, "Партия 3", "дубликаты")
        cfg.save()

        args = parse_cli_args("ignore", "--list")
        with patch("cveta2.interfaces.commands._bootstrap.CvatClient") as client_cls:
            run_ignore(args)

        client_cls.assert_not_called()
        assert any("Партия 3" in line for line in capture_info_logs)

    def test_an_empty_config_says_so(self, capture_info_logs: list[str]) -> None:
        run_ignore(parse_cli_args("ignore", "--list"))

        assert any("пусты" in line for line in capture_info_logs)
