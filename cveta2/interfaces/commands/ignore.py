"""Implementation of the ``cveta2 ignore`` command."""

from typing import TYPE_CHECKING, cast

from loguru import logger

from cveta2.composition.client import CvatClient
from cveta2.composition.configuration import (
    IgnoreConfig,
    IgnoredTask,
)
from cveta2.interfaces.commands import interactive
from cveta2.interfaces.commands._bootstrap import open_client
from cveta2.interfaces.commands._helpers import (
    echo_cli_command,
    project_cli_spec,
    resolve_project_from_args,
)
from cveta2.interfaces.commands._parsers import add_project_arg

if TYPE_CHECKING:
    import argparse

    from cveta2.domain.models import TaskInfo

_ACTION_ADD = "add"
_ACTION_REMOVE = "remove"
_ACTION_EXIT = "exit"
_ADD_HINT = "Pass task ID(s) or name(s) with --add (and --description / --silent) to add non-interactively."


def configure_ignore(parser: "argparse.ArgumentParser") -> None:
    """Declare the ``ignore`` command arguments."""
    add_project_arg(
        parser,
        help_text=("Project name (as used in config). If omitted, interactive project selection is shown."),
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--add",
        nargs="+",
        type=str,
        metavar="TASK",
        help="Add task(s) to the ignore list (ID or name).",
    )
    group.add_argument(
        "--remove",
        nargs="+",
        type=str,
        metavar="TASK",
        help="Remove task(s) from the ignore list (ID or name).",
    )
    group.add_argument(
        "--list",
        action="store_true",
        default=False,
        dest="list_only",
        help=("List ignored tasks for all projects. Does not require a CVAT connection."),
    )
    parser.add_argument(
        "--description",
        "-d",
        type=str,
        default=None,
        help="Description / reason for ignoring (used with --add).",
    )
    parser.add_argument(
        "--silent",
        action="store_true",
        default=False,
        help="Suppress per-task warning during fetch (used with --add).",
    )


def run_ignore_list() -> None:
    """Print ignored tasks for every project in the config."""
    ignore_cfg = IgnoreConfig.load()

    if not ignore_cfg.projects:
        logger.info("Ignore-списки пусты — нет игнорируемых задач ни в одном проекте")
        return

    total = 0
    for project_name in sorted(ignore_cfg.projects):
        entries = ignore_cfg.get_ignored_entries(project_name)
        if not entries:
            continue
        total += len(entries)
        logger.info(f"Проект {project_name!r} ({len(entries)} задач):")
        for entry in entries:
            logger.info(f"  - {_format_ignored_entry(entry)}")

    if total == 0:
        logger.info("Ignore-списки пусты — нет игнорируемых задач ни в одном проекте")
    else:
        logger.info(f"Всего игнорируемых задач: {total}")


def run_ignore(args: "argparse.Namespace") -> None:
    """Run the ``ignore`` command: add, remove, list-all, or interactive menu."""
    if args.list_only:
        run_ignore_list()
        return

    ignore_cfg = IgnoreConfig.load()

    with open_client() as client:
        project_id, project_name = _resolve_project(args, client)
        key = ignore_cfg.project_key(project_name, project_id)

        if args.add:
            description = (args.description or "").strip()
            silent = args.silent
            resolved = _resolve_selectors(client, project_id, args.add)
            added_tasks: list[TaskInfo] = []
            for task in resolved:
                if ignore_cfg.add_task(key, task.id, task.name, description, silent=silent):
                    added_tasks.append(task)
                else:
                    logger.warning(
                        f"Задача {task.name!r} (id={task.id}) уже в ignore-списке "
                        f"проекта {project_name!r} — описание и silent не изменены "
                        f"(используйте --remove, затем --add)"
                    )
            ignore_cfg.save()
            for task in added_tasks:
                logger.info(f"Задача {task.name!r} (id={task.id}) добавлена в ignore-список проекта {project_name!r}")
            return

        if args.remove:
            removed_entries: list[IgnoredTask | TaskInfo] = []
            for entry in _removal_entries(client, project_id, ignore_cfg, key, args.remove):
                if ignore_cfg.remove_task(key, entry.id):
                    removed_entries.append(entry)
                else:
                    logger.warning(
                        f"Задача {entry.name!r} (id={entry.id}) не найдена в ignore-списке проекта {project_name!r}"
                    )
            ignore_cfg.save()
            for entry in removed_entries:
                logger.info(f"Задача {entry.name!r} (id={entry.id}) удалена из ignore-списка проекта {project_name!r}")
            return

        _interactive_loop(client, project_id, project_name, ignore_cfg, key)


def _removal_entries(
    client: CvatClient,
    project_id: int,
    ignore_cfg: IgnoreConfig,
    key: str,
    selectors: list[str],
) -> "list[IgnoredTask | TaskInfo]":
    """Match ``--remove`` selectors, each task once.

    A stored ID needs no CVAT lookup, so a deleted task can still be removed;
    the other selectors are resolved against the project's tasks.
    """
    stored = {entry.id: entry for entry in ignore_cfg.get_ignored_entries(key)}
    stored_ids = {int(selector) for selector in selectors if selector.isdecimal()} & stored.keys()
    entries: list[IgnoredTask | TaskInfo] = [stored[task_id] for task_id in sorted(stored_ids)]
    remaining = [selector for selector in selectors if not selector.isdecimal() or int(selector) not in stored_ids]
    if remaining:
        entries.extend(task for task in _resolve_selectors(client, project_id, remaining) if task.id not in stored_ids)
    return entries


def _resolve_project(
    args: "argparse.Namespace",
    client: CvatClient,
) -> tuple[int, str]:
    """Resolve project ID and name from CLI args or interactive TUI."""
    resolved = resolve_project_from_args(client, args.project)
    if resolved is not None:
        return resolved
    cached = client.list_projects()
    known_names = sorted({p.name for p in cached})
    project_name = interactive.select_project_name(known_names)
    project_id = client.resolve_project_id(project_name, cached=cached)
    return project_id, project_name


def _resolve_selectors(
    client: CvatClient,
    project_id: int,
    selectors: list[str],
) -> "list[TaskInfo]":
    """Fetch project tasks and resolve selectors to ``TaskInfo`` objects."""
    tasks = client.list_project_tasks(project_id)
    return CvatClient.resolve_task_selectors(tasks, selectors)


def _format_ignored_entry(e: IgnoredTask) -> str:
    """Build a human-readable label for an ignored task entry."""
    label = f"{e.name!r} (id={e.id})" if e.name else f"id={e.id}"
    if e.description:
        label += f" — {e.description}"
    if e.silent:
        label += " [silent]"
    return label


def _print_ignored_list(ignore_cfg: IgnoreConfig, project_name: str) -> None:
    """Display the current ignore list for *project_name*."""
    entries = ignore_cfg.get_ignored_entries(project_name)
    if not entries:
        logger.info(f"Проект {project_name!r}: ignore-список пуст")
    else:
        logger.info(f"Проект {project_name!r}: игнорируемые задачи ({len(entries)}):")
        for e in entries:
            logger.info(f"  - {_format_ignored_entry(e)}")


def _interactive_loop(
    client: CvatClient,
    project_id: int,
    project_name: str,
    ignore_cfg: IgnoreConfig,
    key: str,
) -> None:
    """Run the interactive TUI loop for managing the ignore list.

    Success lines of every change are logged only after the final save.
    """
    done: list[str] = []

    while True:
        _print_ignored_list(ignore_cfg, key)

        ignored_ids = ignore_cfg.get_ignored_tasks(key)
        choices = [
            interactive.Choice(
                title="Добавить задачи в ignore-список",
                value=_ACTION_ADD,
            ),
        ]
        if ignored_ids:
            choices.append(
                interactive.Choice(
                    title="Убрать задачи из ignore-списка",
                    value=_ACTION_REMOVE,
                ),
            )
        choices.append(
            interactive.Choice(title="Готово", value=_ACTION_EXIT),
        )

        action = interactive.select_one(
            "Что сделать?",
            choices,
            hint=(
                "Pass --add or --remove with task ID(s) or name(s), or --list, "
                "to manage the ignore list non-interactively."
            ),
            on_cancel="none",
        )

        if action is None or action == _ACTION_EXIT:
            break

        if action == _ACTION_ADD:
            done.extend(_interactive_add(client, project_id, project_name, ignore_cfg))

        elif action == _ACTION_REMOVE:
            done.extend(_interactive_remove(ignore_cfg, key))

    if done:
        ignore_cfg.save()
        for line in done:
            logger.info(line)


def _interactive_add(
    client: CvatClient,
    project_id: int,
    project_name: str,
    ignore_cfg: IgnoreConfig,
) -> list[str]:
    """Show TUI checkbox of project tasks to add to the ignore list.

    Returns one success line per added task, for the caller to log after
    the save. Unlike ``select_tasks``, a cancel or empty selection here
    returns an empty list instead of terminating the program, so the
    interactive loop can continue.
    """
    key = ignore_cfg.project_key(project_name, project_id)
    ignored_ids = set(ignore_cfg.get_ignored_tasks(key))
    tasks = client.list_project_tasks(project_id)
    if ignored_ids:
        tasks = [t for t in tasks if t.id not in ignored_ids]
    if not tasks:
        logger.info("Нет доступных задач для добавления.")
        return []

    selected = interactive.pick_tasks(
        tasks,
        message="Выберите задачи для добавления в ignore-список:",
        hint=_ADD_HINT,
    )
    if not selected:
        return []

    description = (
        interactive.text(
            "Описание / причина (Enter — пропустить):",
            hint=_ADD_HINT,
            on_cancel="none",
            history_key="ignore-reason",
        )
        or ""
    )
    silent = interactive.confirm(
        "Не показывать предупреждение при fetch (silent)?",
        hint=_ADD_HINT,
    )

    for task in selected:
        ignore_cfg.add_task(key, task.id, task.name, description, silent=silent)
    echo_cli_command(
        "ignore",
        {
            "-p": project_cli_spec(client, project_name),
            "--add": [task.id for task in selected],
            "--description": description or None,
            "--silent": silent,
        },
    )
    return [f"Задача {task.name!r} (id={task.id}) добавлена" for task in selected]


def _interactive_remove(
    ignore_cfg: IgnoreConfig,
    project_name: str,
) -> list[str]:
    """Show a checkbox list of ignored tasks to remove.

    Returns one success line per removed task, for the caller to log after
    the save.
    """
    entries = ignore_cfg.get_ignored_entries(project_name)
    if not entries:
        logger.info("Ignore-список пуст — нечего удалять.")
        return []

    choices = [
        interactive.Choice(
            title=_format_ignored_entry(e),
            value=e.id,
        )
        for e in entries
    ]
    answer = interactive.select_many(
        "Выберите задачи для удаления из ignore-списка:",
        choices,
        hint="Pass task ID(s) or name(s) with --remove to remove non-interactively.",
        on_cancel="none",
        allow_empty=True,
    )

    if not answer:
        return []

    removed: list[str] = []
    for value in answer:
        task_id = cast("int", value)
        ignore_cfg.remove_task(project_name, task_id)
        removed.append(f"Задача id={task_id} удалена")

    return removed
