"""CLI adapters for ``cveta2 fetch`` and ``cveta2 fetch-task``.

Only argument mapping, interactive prompts and ``sys.exit`` UX live here;
the pipeline itself is :mod:`cveta2.application.use_cases.fetch`.
"""

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger

from cveta2.application.use_cases.fetch import FetchOptions, FetchTarget
from cveta2.application.use_cases.resolve import (
    infer_project_from_tasks,
    resolve_project_spec,
)
from cveta2.composition.configuration import (
    ImageCacheConfig,
    prompts_available,
    resolve_cache_locations,
    resolve_images_cache_dir,
)
from cveta2.composition.workflows import (
    fetch_project,
    fetch_selected_tasks,
    load_ignore_sets,
    project_cloud_storage,
)
from cveta2.domain.errors import Cveta2Error
from cveta2.interfaces.commands import interactive
from cveta2.interfaces.commands._bootstrap import open_client
from cveta2.interfaces.commands._helpers import (
    echo_if_prompted,
    project_cli_spec,
    resolve_project_and_cloud_storage,
)
from cveta2.interfaces.commands.interactive import select_tasks

if TYPE_CHECKING:
    import argparse

    from cveta2.composition.client import CvatClient
    from cveta2.domain.storage import CloudStorageInfo


from cveta2.interfaces.commands._parsers import add_project_arg

_OUTPUT_DIR_HINT = "Pass a new directory with --output-dir / -o, or set CVETA2_NO_INTERACTIVE=true to overwrite."


def _add_common_fetch_args(parser: "argparse.ArgumentParser") -> None:
    """Add arguments shared between ``fetch`` and ``fetch-task``."""
    parser.add_argument(
        "--completed-only",
        action="store_true",
        help="Process only tasks with status 'completed'.",
    )
    parser.add_argument(
        "--no-images",
        action="store_true",
        help="Skip downloading images from S3 cloud storage.",
    )
    parser.add_argument(
        "--images-dir",
        type=str,
        default=None,
        help=("Override image cache directory for this run (takes precedence over config mapping)."),
    )
    parser.add_argument(
        "--save-tasks",
        action="store_true",
        help=("Keep per-task CSV files in .tasks/ subdirectory. By default .tasks is left untouched."),
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help=("Disable the task annotation cache entirely (no reads, no writes)."),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=("Re-download annotations from CVAT even for cached tasks and refresh the cache."),
    )


def configure_fetch(parser: "argparse.ArgumentParser") -> None:
    """Declare the ``fetch`` command arguments."""
    add_project_arg(parser)
    parser.add_argument(
        "--skip-validation",
        action="store_true",
        help="Accept completed annotation jobs in eligible tasks in CVAT before fetching.",
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        required=True,
        help="Directory to save partitioned CSV files (dataset, obsolete, in_progress, deleted).",
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Save all records (including deletions) as raw.csv without partitioning.",
    )
    _add_common_fetch_args(parser)


def configure_fetch_task(parser: "argparse.ArgumentParser") -> None:
    """Declare the ``fetch-task`` command arguments."""
    add_project_arg(
        parser,
        help_text=(
            "Project ID or name (see fetch --help for the ORG/PROJECT form). "
            "If omitted, the project is inferred from the first numeric task "
            "ID; otherwise interactive selection is shown."
        ),
    )
    parser.add_argument(
        "--task",
        "-t",
        type=str,
        nargs="*",
        default=None,
        metavar="TASK",
        help=(
            "Task ID(s) or name(s) to fetch: -t 42 43. "
            "If passed without values (-t), interactive "
            "multi-select is shown."
        ),
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        required=True,
        help="Directory to save dataset.csv and deleted.csv.",
    )
    _add_common_fetch_args(parser)


def run_fetch(args: "argparse.Namespace") -> None:
    """Run the ``fetch`` command (all project tasks)."""
    output_dir = _resolve_output_dir(Path(args.output_dir))
    prompted = not args.project or output_dir != Path(args.output_dir)
    with open_client() as client:
        project_id, project_name, cs_info = resolve_project_and_cloud_storage(client, args.project)
        options = _build_project_fetch_options(args, project_name, project_id)
        echo_if_prompted(
            "fetch",
            {
                "-p": project_cli_spec(client, project_name),
                "-o": str(output_dir),
                "--raw": options.raw,
                "--skip-validation": options.skip_validation,
            }
            | _common_fetch_echo_args(args),
            prompted=prompted,
        )
        target = FetchTarget(project_id, project_name, output_dir, cs_info)
        fetch_project(client, target, options)


def run_fetch_task(args: "argparse.Namespace") -> None:
    """Run the ``fetch-task`` command (selected task(s) only).

    When ``--project`` is omitted but numeric task ids are given, the
    project is inferred from the first such task instead of prompting.
    """
    output_dir = Path(args.output_dir)
    explicit_tasks = [v.strip() for v in (args.task or []) if v.strip()]
    prompted = not args.project or not explicit_tasks
    with open_client() as client:
        project_id, project_name, cs_info = _resolve_fetch_task_project(client, args.project, explicit_tasks)
        options = _build_task_fetch_options(args, explicit_tasks, client, project_id, project_name)
        echo_if_prompted(
            "fetch-task",
            {
                "-p": project_cli_spec(client, project_name),
                "-t": options.task_selector,
                "-o": str(output_dir),
            }
            | _common_fetch_echo_args(args),
            prompted=prompted,
        )
        target = FetchTarget(project_id, project_name, output_dir, cs_info)
        fetch_selected_tasks(client, target, options)


def _resolve_fetch_task_project(
    client: "CvatClient",
    project_arg: str | None,
    explicit_tasks: list[str],
) -> "tuple[int, str, CloudStorageInfo | None]":
    """Resolve the fetch-task project: explicit arg, task inference, or TUI."""
    project_spec: str | int | None = project_arg
    if not project_spec:
        project_spec = infer_project_from_tasks(client, explicit_tasks)
    if isinstance(project_spec, int):
        project_id, project_name = resolve_project_spec(client, project_spec)
        cs_info = project_cloud_storage(client, project_id, project_name)
        return project_id, project_name, cs_info
    return resolve_project_and_cloud_storage(client, project_spec)


def _common_fetch_echo_args(args: "argparse.Namespace") -> dict[str, object]:
    """Map the shared fetch/fetch-task flags onto echo_cli_command pairs."""
    return {
        "--completed-only": args.completed_only,
        "--no-images": args.no_images,
        "--images-dir": args.images_dir,
        "--save-tasks": args.save_tasks,
        "--no-cache": args.no_cache,
        "--force": args.force,
    }


def _build_project_fetch_options(
    args: "argparse.Namespace",
    project_name: str,
    project_id: int,
) -> FetchOptions:
    """Map ``fetch`` CLI args onto FetchOptions (whole-project run)."""
    ignore_set, silent_set = load_ignore_sets(project_name, project_id=project_id)
    to_folders = _images_to_cache_folders(args)
    return FetchOptions(
        completed_only=args.completed_only,
        skip_validation=args.skip_validation,
        ignore_task_ids=ignore_set,
        silent_task_ids=silent_set,
        use_cache=not args.no_cache,
        force=args.force,
        save_tasks=args.save_tasks,
        images_dir=None if to_folders else _resolve_images_dir(args, project_name, project_id),
        raw=args.raw,
        images_to_cache_folders=to_folders,
    )


def _build_task_fetch_options(
    args: "argparse.Namespace",
    explicit_tasks: list[str],
    client: "CvatClient",
    project_id: int,
    project_name: str,
) -> FetchOptions:
    """Resolve the task selector and map ``fetch-task`` CLI args onto FetchOptions."""
    ignore_set, silent_set = load_ignore_sets(project_name, project_id=project_id)
    to_folders = _images_to_cache_folders(args)
    return FetchOptions(
        completed_only=args.completed_only,
        task_selector=_resolve_task_selector(explicit_tasks, client, project_id, ignore_set),
        ignore_task_ids=ignore_set,
        silent_task_ids=silent_set,
        use_cache=not args.no_cache,
        force=args.force,
        save_tasks=args.save_tasks,
        images_dir=None if to_folders else _resolve_images_dir(args, project_name, project_id),
        images_to_cache_folders=to_folders,
    )


def _resolve_output_dir(output_dir: Path) -> Path:
    """Resolve output directory, prompting on overwrite if interactive."""
    if not output_dir.exists():
        return output_dir
    if not prompts_available():
        logger.info(f"Папка {output_dir} уже существует — перезапись (неинтерактивный режим).")
        return output_dir
    answer = interactive.select_one(
        f"Папка {output_dir} уже существует. Что делать?",
        [
            interactive.Choice(title="Перезаписать", value="overwrite"),
            interactive.Choice(title="Указать другой путь", value="change"),
            interactive.Choice(title="Отмена", value="cancel"),
        ],
        hint=_OUTPUT_DIR_HINT,
    )
    if answer == "cancel":
        sys.exit("Отменено.")
    if answer == "change":
        new_path = interactive.text(
            "Новый путь: ",
            hint=_OUTPUT_DIR_HINT,
            allow_empty=False,
            empty_message="Путь не указан.",
            history_key="output-dir",
        )
        return Path(new_path)  # type: ignore[arg-type]
    return output_dir


def _resolve_task_selector(
    explicit_tasks: list[str],
    client: "CvatClient",
    project_id: int,
    ignore_task_ids: set[int] | None,
) -> list[int | str]:
    """Turn the stripped, non-empty ``-t`` values into a task selector list.

    Returns a list of task IDs/names.  An empty *explicit_tasks* means
    ``-t`` was omitted or passed without a value: the interactive TUI is
    launched instead.
    """
    if explicit_tasks:
        return list(explicit_tasks)
    selected = select_tasks(client, project_id, exclude_ids=ignore_task_ids)
    return [t.id for t in selected]


def _images_to_cache_folders(args: "argparse.Namespace") -> bool:
    """Tell whether this run downloads its images into the shared cache folders.

    True when images are wanted, ``--images-dir`` is not given and the global
    configuration lists shared cache folders. The image directory is then
    never resolved, asked for or saved: the folder object owns the paths and
    never creates a folder root.
    """
    return not args.no_images and not args.images_dir and resolve_cache_locations().configured


def _resolve_images_dir(
    args: "argparse.Namespace",
    project_name: str,
    project_id: int | None = None,
) -> Path | None:
    """Resolve image cache directory for the given project.

    Returns None if ``--no-images`` or download should be skipped.
    """
    if args.no_images:
        return None
    if args.images_dir:
        return Path(args.images_dir).resolve()
    configured = resolve_images_cache_dir(project_name, project_id=project_id)
    if configured is not None:
        return configured

    if not prompts_available():
        raise Cveta2Error(
            f"Ошибка: путь кэширования изображений для проекта "
            f"{project_name!r} не настроен.\n"
            f"Укажите --images-dir, --no-images или добавьте "
            f"image_cache.{project_name} в конфигурацию."
        )

    new_path = interactive.path(
        f"Укажите путь для кэширования изображений проекта {project_name!r}: ",
        hint=(f"Укажите --images-dir, --no-images или добавьте image_cache.{project_name} в конфигурацию."),
        history_key="image-cache-dir",
    )
    if new_path is None:
        logger.warning("Путь не указан — загрузка изображений пропущена.")
        return None

    ic_cfg = ImageCacheConfig.load()
    ic_cfg.set_cache_dir(ic_cfg.project_key(project_name, project_id), new_path)
    ic_cfg.save()
    return new_path
