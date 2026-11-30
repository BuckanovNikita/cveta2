"""Every long option advertised by an interactive hint belongs to its emitting CLI command."""

import ast
import re
from collections import defaultdict
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

import pytest

from cveta2.cli import main

_ROOT = Path(__file__).resolve().parents[1]
_TASK_ACTIONS = ("task mark-deleted", "task drop-label", "task delete", "task status")
_PROJECT_PICKERS = ("fetch", "fetch-task", "labels", "upload", "whats-new", *_TASK_ACTIONS)
_NETWORK = (*_PROJECT_PICKERS, "ignore", "s3-sync", "setup")
# Command modules with multiple entry points and shared helpers need a caller-specific mapping.
_EMITTERS = {
    "fetch._resolve_output_dir": ("fetch",),
    "fetch._resolve_images_dir": ("fetch", "fetch-task"),
    "task_ops.run_task_drop_label": ("task drop-label",),
    "task_ops.run_task_delete": ("task delete",),
    "entities.select_project": _PROJECT_PICKERS,
    "entities._ask_project_page": _PROJECT_PICKERS,
    "entities.select_project_name": ("ignore",),
    "entities.select_tasks": ("fetch-task",),
    "entities.select_label": ("labels",),
    "entities.select_labels": ("labels",),
    "credentials.prompt_credentials": _NETWORK,
    "primitives.prompt_password": _NETWORK,
}
_COMMAND_MODULES = {
    "ignore": "ignore",
    "labels": "labels",
    "setup": "setup",
    "upload": "upload",
    "wizard": "setup",
    "setup_attachment": "setup",
    "setup_upgrade": "setup",
}
_OPTION = re.compile(r"--[\w][\w-]*")


@dataclass(frozen=True)
class Site:
    path: Path
    owner: str
    callee: str
    value: ast.expr
    line: int
    value_path: Path

    @property
    def location(self) -> str:
        return f"{self.path}:{self.line}"


def _signatures(modules: dict[Path, ast.Module]) -> tuple[set[str], dict[str, tuple[Path, ast.expr]]]:
    forwarders = set()
    defaults = {}
    for path, tree in modules.items():
        for func in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
            for param, default in zip(func.args.kwonlyargs, func.args.kw_defaults, strict=True):
                if param.arg == "hint":
                    forwarders.add(func.name)
                    if default is not None:
                        defaults[func.name] = (path, default)
    return forwarders, defaults


def _inventory() -> tuple[list[Site], set[str]]:
    sites = []
    modules = {
        path.relative_to(_ROOT): ast.parse(path.read_text(encoding="utf-8"))
        for path in (_ROOT / "cveta2").rglob("*.py")
    }
    forwarders, defaults = _signatures(modules)
    for path, tree in modules.items():
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
            callee = ast.unparse(call.func).rsplit(".", 1)[-1]
            value_path = path
            value = next((kw.value for kw in call.keywords if kw.arg == "hint"), None)
            if value is None and callee in defaults:
                value_path, value = defaults[callee]
            if callee in {"require_interactive", "_ask"} and call.args:
                value = call.args[0]
            if value is None:
                continue
            owner: ast.AST = call
            while owner in parents and not isinstance(owner, ast.FunctionDef):
                owner = parents[owner]
            assert isinstance(owner, ast.FunctionDef), f"Unclassified hint at {path}:{call.lineno}"
            sites.append(Site(path, owner.name, callee, value, call.lineno, value_path))
    return sites, forwarders


def _commands(site: Site, callers: dict[str, list[Site]], forwarders: set[str]) -> set[str]:
    if site.owner in forwarders:
        assert site.owner in callers, f"Unclassified hint forwarder at {site.location}"
        return {command for parent in callers[site.owner] for command in _commands(parent, callers, forwarders)}
    key = f"{site.path.stem}.{site.owner}"
    if key in _EMITTERS:
        return set(_EMITTERS[key])
    assert site.path.stem in _COMMAND_MODULES, f"Unclassified hint at {site.location} ({key})"
    return {_COMMAND_MODULES[site.path.stem]}


def _hint_text(site: Site) -> str:
    value = site.value
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value.value
    if isinstance(value, ast.JoinedStr):
        # project_name is user data in a configuration key. All option names remain literal.
        for part in value.values:
            assert isinstance(part, ast.Constant) or ast.unparse(part) == "{project_name}", site.location
        return ast.unparse(value).replace("{project_name}", "example-project")
    assert isinstance(value, (ast.Name, ast.Attribute)), f"Unclassified hint expression at {site.location}"
    namespace: object = import_module(".".join(site.value_path.with_suffix("").parts))
    for component in ast.unparse(value).split("."):
        namespace = getattr(namespace, component)
    assert isinstance(namespace, str), f"Unclassified hint value at {site.location}"
    return namespace


def _advertised_options() -> dict[str, list[tuple[str, str]]]:
    sites, forwarders = _inventory()
    callers: dict[str, list[Site]] = defaultdict(list)
    for site in sites:
        callers[site.callee].append(site)
    advertised: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for site in sites:
        commands = _commands(site, callers, forwarders)
        if isinstance(site.value, ast.Name) and site.value.id == "hint":
            assert site.owner in forwarders, f"Unclassified forwarded hint at {site.location}"
            continue  # Its concrete arguments (including omitted defaults) are in the caller inventory.
        flags = _OPTION.findall(_hint_text(site))
        for command in commands:
            advertised[command].extend((site.location, flag) for flag in flags)
    return advertised


@pytest.mark.parametrize(("command", "advertised"), sorted(_advertised_options().items()))
def test_hint_options_appear_in_the_emitting_commands_help(
    command: str, advertised: list[tuple[str, str]], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main([*command.split(), "--help"])
    assert exit_info.value.code == 0
    # Only the option column declares a flag. Descriptions can mention flags from other commands.
    declarations = re.findall(r"^  (-\S.*?)(?: {2,}|$)", capsys.readouterr().out, re.MULTILINE)
    accepted = set(_OPTION.findall(" ".join(declarations)))
    for location, flag in advertised:
        assert flag in accepted, f"cveta2 {command}: {location} advertises {flag}"
