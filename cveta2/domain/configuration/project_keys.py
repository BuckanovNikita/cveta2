"""Pure key rule for new project definitions: one key per CVAT project, independent of listing order."""

import re
from collections.abc import Collection, Iterable, Mapping

from cveta2.domain.configuration.models import ProjectDefinition
from cveta2.domain.models import ProjectInfo

_PROJECT_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


def project_key_for(name: str, project_id: int, taken: Collection[str]) -> str:
    """Key a project by its CVAT name when that is a safe, free identifier, else by its ID.

    An all-digits name is never a key: it would read as a CVAT ID. The ID key is
    ``project-<ID>``, then ``project-<ID>-2``, ``-3`` and so on while taken.
    """
    if _PROJECT_KEY.fullmatch(name) and not name.isdecimal() and name not in taken:
        return name
    key = f"project-{project_id}"
    suffix = 1
    while key in taken:
        suffix += 1
        key = f"project-{project_id}-{suffix}"
    return key


def assign_project_keys(projects: Iterable[ProjectInfo], existing: Mapping[str, int]) -> dict[str, ProjectDefinition]:
    """Return definitions, in ascending CVAT ID, for the listed projects that have none.

    *existing* maps the keys already in the file to their CVAT IDs. A listed ID
    that has a definition is skipped, and an ID listed twice is assigned once,
    by its first occurrence. A definition carries the CVAT ID only.
    """
    known = set(existing.values())
    names: dict[int, str] = {}
    for project in projects:
        if project.id not in known:
            names.setdefault(project.id, project.name)
    taken = set(existing)
    assigned: dict[str, ProjectDefinition] = {}
    for project_id in sorted(names):
        key = project_key_for(names[project_id], project_id, taken)
        taken.add(key)
        assigned[key] = ProjectDefinition(id=project_id)
    return assigned
