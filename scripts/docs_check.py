"""Check the user documentation against the CLI, dataset schema and repository tree."""

import argparse
import re
from pathlib import Path

from cveta2 import CSV_COLUMNS
from cveta2.interfaces.cli import CliApp
from scripts.docs_quotes import check_quotes

# Historical evidence and engineering decisions may describe a real test environment.
LEAK_EXCLUSIONS = ("docs/evidence/", "docs/adr/engineering/")
LEAK_PATTERNS = (
    r"cveta2-it-",
    r"/tmp/claude-",  # noqa: S108 - documentation pattern
    r"/mnt/wsl/",
    r"/(?:home|Users)/(?!(?:alice|user)/)[\w.-]+/",
    r"127\.0\.0\.1",
    r"docker-desktop",
    r"github\.com/[\w.-]+/[\w.-]+@[0-9a-f]{7,40}\b",
    r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----",
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
)
ROOT = Path.cwd()
LONG = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")
SHORT = re.compile(r"(?<![\w-])-[a-zA-Z]\b")
type Leaves = dict[str, list[tuple[str, argparse.ArgumentParser]]]


def _commands() -> Leaves:
    """Map each top-level command to its (full command, parser) pairs, subcommands included."""
    top = CliApp()._parser  # noqa: SLF001
    result: Leaves = {}

    def walk(name: str, parser: argparse.ArgumentParser, root: str) -> None:
        result.setdefault(root, []).append((name, parser))
        for action in parser._actions:  # noqa: SLF001
            if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
                for sub_name, sub in action.choices.items():
                    walk(f"{name} {sub_name}", sub, root)

    for action in top._actions:  # noqa: SLF001
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            for name, parser in action.choices.items():
                walk(name, parser, name)
    return result


def _required_flags(
    name: str,
    parsers: list[tuple[str, argparse.ArgumentParser]],
    text: str,
    named_long: set[str],
    named_short: set[str],
) -> tuple[int, set[str]]:
    failures = 0
    known_long: set[str] = set()
    for full, parser in parsers:
        for action in parser._actions:  # noqa: SLF001
            if isinstance(action, argparse._SubParsersAction) or action.dest == "help":  # noqa: SLF001
                continue
            for opt in action.option_strings:
                if opt.startswith("--"):
                    known_long.add(opt)
                if opt not in (named_long if opt.startswith("--") else named_short):
                    print(f"FAIL {name}: `{full}` flag {opt} is not named on the page")
                    failures += 1
            if not action.option_strings:
                label = action.metavar if isinstance(action.metavar, str) else action.dest
                if label.lower() not in text.lower() and action.dest.lower() not in text.lower():
                    print(f"FAIL {name}: `{full}` positional {label} is not named on the page")
                    failures += 1
    return failures, known_long


def check_flags() -> int:
    commands = _commands()
    every_flag = {o for ps in commands.values() for _, p in ps for a in p._actions for o in a.option_strings}  # noqa: SLF001
    total = 0
    for name in sorted(commands):
        page = ROOT / "docs/commands" / f"{name}.md"
        if not page.is_file():
            print(f"FAIL {name}: {page.relative_to(ROOT)} does not exist")
            total += 1
            continue
        text = page.read_text(encoding="utf-8")
        code = " ".join(re.findall(r"`([^`\n]+)`", text)) + " " + " ".join(re.findall(r"```.*?```", text, re.DOTALL))
        named_long, named_short = set(LONG.findall(code)), set(SHORT.findall(code))
        failures, known_long = _required_flags(name, commands[name], text, named_long, named_short)
        for flag in sorted(named_long - known_long - {"--help"}):
            where = "another command's flag" if flag in every_flag else "unknown flag"
            print(f"WARN {name}: page names {flag} ({where}); check it is intended")
        print(f"ok   {name}" if not failures else f"FAIL {name}: {failures} missing")
        total += failures
    return total


def check_names() -> int:
    wanted = list(CSV_COLUMNS)
    page = "docs/dataset-format.md"
    text = (ROOT / page).read_text(encoding="utf-8")
    cells = re.findall(r"^\|\s*(?:\d+\s*\|\s*)?`([^`|]+)`\s*\|", text, re.MULTILINE)
    seen: list[str] = []
    for cell in cells:
        if cell in wanted and cell not in seen:
            seen.append(cell)
    if seen == wanted:
        print(f"ok   {len(wanted)} names, in order")
        return 0
    print(f"FAIL names differ in {page}")
    print("  missing:", [n for n in wanted if n not in seen])
    print("  order on the page:", seen)
    print("  order in the code:", wanted)
    return 1


def _anchors(text: str) -> set[str]:
    anchors: set[str] = set()
    for heading in re.findall(r"^#{1,6}\s+(.+?)\s*$", re.sub(r"```.*?```", "", text, flags=re.DOTALL), re.MULTILINE):
        plain = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", heading.replace("`", ""))
        slug = re.sub(r"[^\w\- ]", "", plain.strip().lower(), flags=re.UNICODE).replace(" ", "-")
        base, n = slug, 0
        while slug in anchors:
            n += 1
            slug = f"{base}-{n}"
        anchors.add(slug)
    anchors.update(re.findall(r'<a\s+(?:id|name)="([^"]+)"', text))
    return anchors


def check_links(files: list[Path]) -> int:
    failures = 0
    for file in files:
        text = re.sub(r"```.*?```", "", file.read_text(encoding="utf-8"), flags=re.DOTALL)
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if re.match(r"[a-z][a-z0-9+.-]*:", target):
                continue
            path_part, _, anchor = target.partition("#")
            dest = file if not path_part else (file.parent / path_part).resolve()
            if not dest.exists():
                print(f"FAIL {file.relative_to(ROOT)}: {target} -> missing file")
                failures += 1
            elif anchor and dest.suffix == ".md" and anchor.lower() not in _anchors(dest.read_text(encoding="utf-8")):
                print(f"FAIL {file.relative_to(ROOT)}: {target} -> missing anchor")
                failures += 1
    print(f"ok   links in {len(files)} files" if not failures else f"FAIL {failures} broken links")
    return failures


def check_leaks(files: list[Path]) -> int:
    failures = 0
    for file in files:
        for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), 1):
            for pattern in LEAK_PATTERNS:
                if re.search(pattern, line):
                    print(f"FAIL {file.relative_to(ROOT)}:{number}: matches {pattern!r}")
                    failures += 1
    if not failures:
        print(f"ok   no leaks for {len(LEAK_PATTERNS)} patterns")
    return failures


def main() -> int:
    files = [ROOT / "README.md", ROOT / "GLOSSARY.md", *sorted((ROOT / "docs").rglob("*.md"))]
    user_files = [file for file in files if not file.relative_to(ROOT).as_posix().startswith(LEAK_EXCLUSIONS)]
    failures = check_flags() + check_names() + check_links(files) + check_leaks(user_files) + check_quotes(ROOT)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
