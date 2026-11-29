"""Compare diagnostic quotations in command pages with the source tree being documented."""

import ast
import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cache
from itertools import product
from pathlib import Path

HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
SPAN = re.compile(r'`([^`]+)`|«([^«»]+)»|“([^“”]+)”|"([^"]+)"')
COMMAND = re.compile(r"^(?:cveta2|uv run|python|export|task)(?:\s|$)")
PLACEHOLDER = r"(?:<[^<>\n]+>|…|\.\.\.)"
# An example value can be a path, number, identifier, quoted value or comma-separated list.
# Prose belongs to a source expression or a separately labelled external response.
ATOM = rf"(?:{PLACEHOLDER}|\[[^\]\n]*\]|'[^'\n]*'|\"[^\"\n]*\"|[\w~/+@<>=:-]+(?:[.][\w~/+@<>=:-]+)*)"
VALUE = rf"{ATOM}(?:, {ATOM})*"


@dataclass(frozen=True)
class Quote:
    """A diagnostic and its first line in the command page."""

    line: int
    value: str
    external: str = ""
    fatal: bool = False


def _provider(line: str) -> str:
    match = re.search(r"пример (?:ответа|сообщения|вывода) (CVAT|argparse|ОС|ClearML|Pydantic)", line, re.IGNORECASE)
    return match[1] if match else ""


def _spans(line: str, number: int, *, message: bool = False) -> list[Quote]:
    external = _provider(line)
    quotes = []
    for match in SPAN.finditer(line):
        value = next(group for group in match.groups() if group is not None).replace(r"\|", "|").replace("<br>", "\n")
        if COMMAND.match(value) and ": error:" not in value:
            continue
        if not message and (
            value.startswith(("[", "/", "-p ", "my-team/", "dataset "))
            or re.fullmatch(r"(?:[a-z_]+: (?:true|false|[0-9]+)|(?:--?[\w-]+)(?: [^ ]+){0,3})", value)
        ):
            continue
        one_word = re.fullmatch(r"[^\W\d_]+[.!?]", value) is not None
        quoted_prose = (match[1] is None or "сообщени" in line.casefold() or message) and one_word
        if quoted_prose or (
            (" " in value or message) and not re.fullmatch(r"(?:--?[\w-]+(?:[ /]+--?[\w-]+)*|[\w./-]+)", value)
        ):
            quotes.append(Quote(number, value, external))
    return quotes


def _inline_quotes(line: str, number: int, column: int | None, prefix: str, *, fatal: bool) -> list[Quote]:
    if line.startswith("|"):
        cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
        result = []
        for i, cell in enumerate(cells):
            for quote in _spans(cell, number, message=i == column):
                terminal_error = i == column and fatal and "(в `failed`)" not in cell
                result.append(
                    Quote(
                        number, prefix + quote.value if terminal_error else quote.value, quote.external, terminal_error
                    )
                )
        return result
    if line.startswith(("Ошибка:", "Ошибка проверки:", "Ошибка публикации:")):
        return [Quote(number, line)]
    return _spans(line, number, message=line.startswith("**`"))


def _section_depth(heading: re.Match[str], depth: int) -> int:
    level = len(heading[1])
    if heading[2].casefold() == "частые ошибки":
        return level
    return 0 if level <= depth else depth


def quotes(page: Path) -> list[Quote]:
    """Read nested common-error sections, retaining fenced multiline output as one unit."""
    depth = 0
    column = None
    prefix = ""
    fatal = False
    result: list[Quote] = []
    fence = ""
    start = 0
    lines = page.read_text(encoding="utf-8").splitlines()
    for n, line in enumerate(lines, 1):
        if fence:
            if line.strip().startswith(fence):
                if start:
                    previous = next((line for line in reversed(lines[: start - 2]) if line.strip()), "")
                    fatal_fence = page.stem == "verify" and "blockers" not in previous
                    result.append(Quote(start, "\n".join(lines[start - 1 : n - 1]), _provider(previous), fatal_fence))
                fence = ""
            continue
        if marker := re.match(r"^\s*(`{3,}|~{3,})(\w*)", line):
            fence = marker[1]
            start = n + 1 if depth and marker[2] in {"", "text", "console"} else 0
            continue
        if heading := HEADING.match(line):
            depth = _section_depth(heading, depth)
            column = None
            continue
        if not depth:
            continue
        if not line.startswith("|"):
            column = None
            prefix = ""
        elif re.search(r"\| Сообщение(?: после `[^`]+`)? \|", line):
            prefix_match = re.search(r"Сообщение после `([^`]+)`", line)
            prefix = prefix_match[1] + " " if prefix_match else ""
            fatal = page.stem == "dataset" or (page.stem == "upload-dataset" and "Что делать" in line)

            column = next((i for i, c in enumerate(line.strip("|").split("|")) if "Сообщение" in c), None)
            continue
        result.extend(_inline_quotes(line, n, column, prefix, fatal=fatal))
    return result


def _slot(node: ast.expr) -> str:
    return "{" + ast.unparse(node) + "}"


def _formatted(part: ast.FormattedValue, bindings: dict[str, str]) -> list[str]:
    if part.conversion == ord("r"):
        return ["{repr:" + ast.unparse(part.value) + "}"]
    return _templates(part.value, bindings)


def _templates(node: ast.expr, constants: dict[str, str]) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.Name) and node.id in constants:
        return [constants[node.id]]
    if isinstance(node, ast.IfExp):
        return _templates(node.body, constants) + _templates(node.orelse, constants)
    if (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Add)
        and not any(isinstance(term, ast.Constant) and isinstance(term.value, int) for term in (node.left, node.right))
    ):
        return [a + b for a, b in product(_templates(node.left, constants), _templates(node.right, constants))]
    if isinstance(node, ast.JoinedStr):
        groups = [
            _formatted(part, constants) if isinstance(part, ast.FormattedValue) else _templates(part, constants)
            for part in node.values
        ]
        return ["".join(items) for items in product(*groups)]
    return [_slot(node)]


type Bindings = dict[str, str]


def _assigned(scope: ast.AST, constants: Bindings) -> Bindings:
    bindings = dict(constants)
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            values = _templates(node.value, constants)
            if len(values) == 1 and not values[0].startswith("{"):
                bindings[node.targets[0].id] = values[0]
    return bindings


def _sink(call: ast.Call) -> bool:
    name = ast.unparse(call.func)
    return name.endswith(("Error", "Required", "Cancelled")) or name in {
        "super().__init__",
        "sys.exit",
        "print",
        "logger.error",
        "logger.warning",
        "logger.info",
        "SystemExit",
        "MigrationRequired",
    }


def _emitted(node: ast.expr, functions: dict[str, ast.FunctionDef], bindings: Bindings) -> list[str]:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id not in functions:
        return _templates(node, bindings)
    fn = functions[node.func.id]
    arguments = dict(
        zip((arg.arg for arg in fn.args.args), (_templates(arg, bindings)[0] for arg in node.args), strict=False)
    )
    for param, default in zip(reversed(fn.args.args), reversed(fn.args.defaults), strict=False):
        arguments.setdefault(param.arg, _templates(default, bindings)[0])
    returned = [
        value
        for ret in ast.walk(fn)
        if isinstance(ret, ast.Return) and ret.value is not None
        for value in _templates(ret.value, {**bindings, **arguments})
    ]
    for assignment in ast.walk(fn):
        if isinstance(assignment, ast.Assign) and isinstance(assignment.value, ast.IfExp):
            for target in assignment.targets:
                slot = _slot(target)
                if any(slot in value for value in returned):
                    variants = _templates(assignment.value, {**bindings, **arguments})
                    returned = [value.replace(slot, option) for value in returned for option in variants]
    return returned


@dataclass
class Catalog:
    """Complete emitters and the narrower sets of fragments consumed at their substitution points."""

    roots: set[str] = field(default_factory=set)
    pieces: set[str] = field(default_factory=set)
    hints: set[str] = field(default_factory=set)
    contexts: set[str] = field(default_factory=set)
    versions: set[str] = field(default_factory=set)
    task_choices: set[str] = field(default_factory=set)
    choice_separator: str | None = None
    decisions: list[str] = field(default_factory=list)
    captions: set[str] = field(default_factory=set)
    wrappers: dict[str, str] = field(default_factory=dict)


def _inputs(catalog: Catalog, call: ast.Call, bindings: Bindings) -> None:
    name = ast.unparse(call.func)
    for kw in call.keywords:
        if kw.arg == "hint":
            catalog.hints.update(_templates(kw.value, bindings))
    if not call.args:
        return
    value = _templates(call.args[0], bindings)
    if name in {"require_interactive", "primitives.require_interactive"}:
        catalog.hints.update(value)
    elif name == "_sdk_errors":
        catalog.contexts.update(value)
    elif name == "OperationalFailure":
        catalog.captions.update(value)
    elif name in {"problems.append", "fixes.append", "missing.append"}:
        catalog.pieces.update(value)
    elif name == "blockers.append":
        catalog.roots.update(value)
    elif name == "Decision" and call.args[1:]:
        catalog.decisions.extend(_templates(call.args[1], bindings))


def _read_wrapper(catalog: Catalog, fn: ast.FunctionDef, bindings: Bindings) -> None:
    if fn.name in {"run_verify", "run_upload_dataset"}:
        command = fn.name.removeprefix("run_").replace("_", "-")
        for handler in (
            h
            for h in ast.walk(fn)
            if isinstance(h, ast.ExceptHandler) and h.type and "Cveta2Error" in ast.unparse(h.type)
        ):
            for log in (
                n for n in ast.walk(handler) if isinstance(n, ast.Call) and ast.unparse(n.func).startswith("logger.")
            ):
                template = _templates(log.args[0], bindings)[0]
                if template.endswith("{error}"):
                    catalog.wrappers[command] = template.removesuffix("{error}")


def _read_fragment(catalog: Catalog, function: str, node: ast.AST, bindings: Bindings) -> None:
    if isinstance(node, ast.Return) and node.value is not None:
        if (
            function == "_format_task_choices"
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
        ):
            separator = node.value.func.value
            if (
                node.value.func.attr == "join"
                and isinstance(separator, ast.Constant)
                and isinstance(separator.value, str)
            ):
                catalog.choice_separator = separator.value
        # These callbacks return the displayed validation error or failed transfer.
        if function in {"_validate_hex_color", "_sync_project"}:
            catalog.roots.update(_templates(node.value, bindings))
        if function == "_version":
            catalog.versions.update(_templates(node.value, bindings))
        if function in {"_split_missing", "_place", "_journal_recovery_hint"}:
            catalog.pieces.update(_templates(node.value, bindings))
    elif isinstance(node, ast.JoinedStr) and function == "_format_task_choices":
        catalog.task_choices.update(_templates(node, bindings))
    elif isinstance(node, ast.JoinedStr) and function in {
        "_error_details",
        "_roots",
        "_login_problem",
        "validate_upload_boxes",
    }:
        catalog.pieces.update(_templates(node, bindings))
    elif isinstance(node, ast.AugAssign) and function == "_load_raw_yaml" and ast.unparse(node.target) == "details":
        catalog.pieces.update("{exception_type}" + v for v in _templates(node.value, bindings))


def _read_function(
    catalog: Catalog, fn: ast.FunctionDef, by_name: dict[str, ast.FunctionDef], constants: Bindings
) -> None:
    bindings = _assigned(fn, constants)
    before = len(catalog.decisions)
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            _inputs(catalog, node, bindings)
            if _sink(node) and node.args:
                catalog.roots.update(_emitted(node.args[0], by_name, bindings))
        else:
            _read_fragment(catalog, fn.name, node, bindings)
    _read_wrapper(catalog, fn, bindings)
    prompts = catalog.decisions[before:]
    if len(prompts) > 1:
        catalog.roots.add("\n".join(prompts))


@dataclass
class Module:
    """A parsed module and top-level constants used by its diagnostic emitters."""

    path: Path
    tree: ast.Module
    constants: Bindings
    functions: list[ast.FunctionDef]


def _modules(root: Path) -> list[Module]:
    modules = []
    for file in sorted((root / "cveta2").rglob("*.py")):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        constants = {
            target.id: node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
        modules.append(Module(file.relative_to(root), tree, constants, functions))
    return modules


def _entry_points(cli: Module) -> dict[str, set[str]]:
    registry = next(fn for fn in cli.functions if fn.name == "_command_specs")
    commands = next(node for node in ast.walk(registry) if isinstance(node, ast.Return))
    if not isinstance(commands.value, (ast.Tuple, ast.List)):
        raise TypeError("Cannot locate the command registry")
    return {
        str(command.args[0].value): {
            n.id for n in ast.walk(command) if isinstance(n, ast.Name) and n.id.startswith("run_")
        }
        for command in commands.value.elts
        if isinstance(command, ast.Call) and isinstance(command.args[0], ast.Constant)
    }


def _active_handlers(modules: list[Module]) -> dict[str, set[ast.FunctionDef]]:
    """Follow calls and callback references from each command's registered handler."""
    cli = next(m for m in modules if m.path.as_posix() == "cveta2/interfaces/cli.py")
    incoming = [m for m in modules if m.path.is_relative_to("cveta2/interfaces/commands")]
    by_name: dict[str, set[ast.FunctionDef]] = defaultdict(set)
    for module in incoming:
        for fn in module.functions:
            by_name[fn.name].add(fn)
    edges: dict[ast.FunctionDef, set[ast.FunctionDef]] = defaultdict(set)
    for module in incoming:
        local = {fn.name: {fn} for fn in module.functions}
        for fn in module.functions:
            for node in ast.walk(fn):
                if isinstance(node, ast.Name):
                    edges[fn].update(local.get(node.id, by_name.get(node.id, set())))
                elif isinstance(node, ast.Attribute):
                    edges[fn].update(by_name.get(node.attr, set()))
    return {
        command: _reachable({fn for entry in entries for fn in by_name[entry]}, edges)
        for command, entries in _entry_points(cli).items()
    }


def _reachable(
    entries: set[ast.FunctionDef], edges: dict[ast.FunctionDef, set[ast.FunctionDef]]
) -> set[ast.FunctionDef]:
    reached: set[ast.FunctionDef] = set()
    pending = list(entries)
    while pending:
        fn = pending.pop()
        if fn not in reached:
            reached.add(fn)
            pending.extend(edges[fn])
    return reached


# Operation packages implement named use cases. Config, shared models and transport errors
# can be used across commands. Incoming interfaces use handler reachability instead.
_OPERATIONS = {
    "managed": {"dataset"},
    "convert": {"convert"},
    "upload": {"upload"},
    "task_ops": {"task"},
    "whats_new": {"whats-new"},
    "merge": {"merge"},
    "fetch_draft": {"fetch"},
    "fetch": {"fetch", "fetch-task"},
    "dataset_bundle": {"verify", "upload-dataset", "dataset"},
    "verify": {"verify", "upload-dataset", "dataset"},
}


_CVAT_COMMANDS = {
    "dataset",
    "fetch",
    "fetch-task",
    "ignore",
    "labels",
    "s3-sync",
    "setup",
    "task",
    "upload",
    "whats-new",
}
_BUNDLE_COMMANDS = {"dataset", "fetch", "verify", "upload-dataset"}
# Adapters are injected through ports; their implementations need not be imported by the consumer.
_ADAPTER_OWNERS = {
    "adapters/cvat": _CVAT_COMMANDS,
    "application/client": _CVAT_COMMANDS,
    "adapters/class_api": _BUNDLE_COMMANDS,
    "adapters/clearml": _BUNDLE_COMMANDS | {"doctor"},
    "adapters/clearml/diagnostics": {"doctor"},
    "adapters/s3/diagnostics": {"doctor"},
    "adapters/files/conversion": {"convert"},
    "adapters/files/verification": {"verify", "dataset", "upload-dataset"},
    "domain/bundle": _BUNDLE_COMMANDS,
    "domain/verification": {"verify", "dataset", "upload-dataset"},
    "domain/conversion": {"convert"},
    "domain/upload": {"upload"},
    "domain/merge": {"merge"},
}


def _applies(module: Module, command: str) -> bool:
    if module.path.is_relative_to("cveta2/application/use_cases"):
        operation = module.path.relative_to("cveta2/application/use_cases").parts[0].removesuffix(".py")
        family = "managed" if operation.startswith("managed_") else operation
        return family not in _OPERATIONS or command in _OPERATIONS[family]
    relative = module.path.relative_to("cveta2").with_suffix("")
    if relative.name.startswith("managed_") and relative.parts[0] == "adapters":
        return command == "dataset"
    owners = next(
        (_ADAPTER_OWNERS[p.as_posix()] for p in (relative, *relative.parents) if p.as_posix() in _ADAPTER_OWNERS), None
    )
    return owners is None or command in owners


def _catalog(modules: list[Module], command: str, active: set[ast.FunctionDef]) -> Catalog:
    """Collect formatter inputs from product code at their point of use."""
    catalog = Catalog()
    for module in modules:
        if not _applies(module, command):
            continue
        tree, constants = module.tree, module.constants
        incoming = module.path.is_relative_to("cveta2/interfaces/commands")
        functions = [fn for fn in module.functions if not incoming or fn in active]
        by_name = {fn.name: fn for fn in module.functions}
        for fn in functions:
            _read_function(catalog, fn, by_name, constants)
        for node in tree.body:
            if (
                isinstance(node, ast.AnnAssign)
                and ast.unparse(node.target) == "_GAP_PENDING"
                and isinstance(node.value, ast.Dict)
            ):
                catalog.pieces.update(v for value in node.value.values for v in _templates(value, constants))
    if command != "dataset":
        catalog.captions.clear()
    catalog.roots.update(
        [
            t.replace("{failure.caption}", cap)
            for t in catalog.roots
            if "{failure.caption}" in t
            for cap in catalog.captions
        ]
    )
    for template in catalog.roots:
        if "{failure.caption}" in template and "{reason}" in template and len(catalog.captions) == 1:
            catalog.wrappers["dataset"] = template.replace("{failure.caption}", next(iter(catalog.captions))).split(
                "{reason}"
            )[0]
    # MissingDecisions joins the prompts in request order.
    catalog.roots.update(catalog.decisions)
    return catalog


_PART_KINDS = {
    "hint": "hint",
    "context": "context",
    "issue.message": "cause",
    "error": "cause",
    "reason": "cause",
    "e": "cause",
    "exc": "cause",
    "_error_details(error)": "field",
    **dict.fromkeys(
        (
            "what",
            "fix",
            "'; '.join(pending)",
            "_split_missing(count, bundle.directory)",
            "_journal_recovery_hint(journal_path, personal_path)",
            "prefix",
            "problem",
            "why",
            "p",
            "details",
            "shown",
        ),
        "inner",
    ),
}
_PART_VALUES = {
    "exception_type": r"\w+Error",
    "project_name": rf"(?:{VALUE}|[A-Z][a-z]+ [a-z]+)",
    "fields": rf"(?:{ATOM}(?:\.{ATOM})*)(?:, {ATOM}(?:\.{ATOM})*)*",
}
_VALUE_PATTERNS = (
    ("repr:", rf"(?:'[^'\n]*'|\[[^\]\n]*\]|-?\d+|{PLACEHOLDER})"),
    ("_listing(", rf"(?:  {VALUE}(?:\n  {VALUE})*|{PLACEHOLDER})"),
    ("type(", rf"(?:{PLACEHOLDER}|\w+(?:Error|Exception))"),
)


def _part_pattern(expr: str, index: int) -> str:
    for prefix, group in (("_version(", "version"), ("_format_task_choices(", "choices")):
        if expr.startswith(prefix):
            return rf"(?P<{group}{index}>.+?)"
    if kind := _PART_KINDS.get(expr):
        return rf"(?P<{kind}{index}>[\s\S]+)"
    if expr == "issues[0]['msg']":
        return rf"(?:Value\ error, (?:{PLACEHOLDER}|(?P<inner{index}>.+))|{PLACEHOLDER})"
    for prefix, pattern in _VALUE_PATTERNS:
        if expr.startswith(prefix):
            return pattern
    if "join(" in expr or "choices(" in expr:
        return rf"(?:{VALUE}|{ATOM}(?: \(id={ATOM}\))?(?:, {ATOM}(?: \(id={ATOM}\))?)*)"
    return _PART_VALUES.get(expr, rf"(?:{VALUE}|s3://{PLACEHOLDER}|{PLACEHOLDER}(?:/[\w.-]+)+)")


@cache
def _pattern(template: str) -> re.Pattern[str]:
    parts = re.split(r"(\{[^{}]+\})", template)
    return re.compile(
        "".join(_part_pattern(p[1:-1], i) if p.startswith("{") else re.escape(p) for i, p in enumerate(parts))
    )


def _external_example(value: str, provider: str) -> bool:
    if provider == "CVAT" and not re.match(r"(?:Ошибка|CVAT:)", value):
        return True
    if provider == "argparse" and re.fullmatch(r"cveta2 [a-z -]+: error: argument --[a-z-]+: .+", value):
        return True
    return provider == "ОС" and bool(re.fullmatch(r"\[Errno [0-9]+\] .+", value))


class Messages:
    """Match entire emitted messages and recursively check the wording of composed causes."""

    def __init__(self, catalog: Catalog) -> None:
        """Index complete messages and each family of interpolated text."""
        self.catalog = catalog
        self.indices = {
            kind: self._compile(templates, structured=kind in {"field", "task"})
            for kind, templates in {
                "root": catalog.roots,
                "cause": catalog.roots,
                "hint": catalog.hints,
                "context": catalog.contexts,
                "version": catalog.versions,
                "task": catalog.task_choices,
                "inner": catalog.pieces | catalog.roots,
                "field": {t for t in catalog.pieces if "item['msg']" in t},
            }.items()
        }

    @staticmethod
    def _compile(source: set[str], *, structured: bool) -> tuple[set[str], list[re.Pattern[str]]]:
        literals = {value for value in source if "{" not in value}
        patterns = []
        for template in source - literals:
            fixed = re.sub(r"\{[^{}]*\}", "", template)
            # Templates that are only arguments and separators need an explicit caller.
            if structured or re.search(r"[a-zа-я]{3}", fixed, re.IGNORECASE):
                patterns.append(_pattern(template))
        return literals, patterns

    def accepts(self, value: str, *, external: str = "", kind: str = "root") -> bool:
        """Require every fixed part and recursively match interpolated diagnostics."""
        if _external_example(value, external):
            return True
        if kind == "choices":
            separator = self.catalog.choice_separator
            return separator is not None and any(
                re.fullmatch(f"{item.pattern}(?:{re.escape(separator)}{item.pattern})*", value)
                for item in self.indices["task"][1]
            )
        if kind in {"inner", "field", "cause"} and re.fullmatch(PLACEHOLDER, value):
            return True
        literals, patterns = self.indices[kind]
        if value in literals:
            return True
        for pattern in patterns:
            match = pattern.fullmatch(value)
            if match and all(
                inner is None or self.accepts(inner, external=external, kind=group.rstrip("0123456789"))
                for group, inner in match.groupdict().items()
            ):
                return True
        return False


def check_quotes(root: Path) -> int:
    modules = _modules(root)
    active = _active_handlers(modules)
    failures = 0
    total = 0
    for page in sorted((root / "docs/commands").glob("*.md")):
        messages = Messages(_catalog(modules, page.stem, active.get(page.stem, set())))
        for quote in quotes(page):
            total += 1
            wrapper = messages.catalog.wrappers.get(page.stem, "")
            missing_prefix = quote.fatal and (not wrapper or not quote.value.startswith(wrapper))
            incomplete = bool(
                wrapper and quote.value.startswith(wrapper) and re.fullmatch(PLACEHOLDER, quote.value[len(wrapper) :])
            )
            if missing_prefix or incomplete or not messages.accepts(quote.value, external=quote.external):
                print(f"FAIL {page.relative_to(root)}:{quote.line}: stale diagnostic: {quote.value}")
                failures += 1
    if not failures:
        print(f"ok   {total} diagnostic quotations")
    return failures


if __name__ == "__main__":
    raise SystemExit(int(bool(check_quotes(Path.cwd()))))
