"""The key rule shared by every writer of project definitions."""

import itertools

import pytest

from cveta2.domain.configuration.models import ProjectDefinition
from cveta2.domain.configuration.project_keys import assign_project_keys, project_key_for
from cveta2.domain.models import ProjectInfo


def _keys(*projects: tuple[int, str], existing: dict[str, int] | None = None) -> dict[str, int]:
    assigned = assign_project_keys([ProjectInfo(id=i, name=n) for i, n in projects], existing or {})
    return {key: definition.id for key, definition in assigned.items()}


@pytest.mark.parametrize(
    ("name", "project_id", "taken", "key"),
    [
        ("retail", 7, (), "retail"),
        ("Retail shelves", 7, (), "project-7"),
        ("2024", 9, (), "project-9"),
        ("", 55, (), "project-55"),
        ("_retail", 4, (), "project-4"),
        ("retail", 7, ("retail",), "project-7"),
        ("x y", 7, ("project-7", "project-7-2"), "project-7-3"),
    ],
)
def test_project_key_for(name: str, project_id: int, taken: tuple[str, ...], key: str) -> None:
    assert project_key_for(name, project_id, taken) == key


def test_assigned_definitions_carry_the_cvat_id_only() -> None:
    assert assign_project_keys([ProjectInfo(id=7, name="retail")], {}) == {"retail": ProjectDefinition(id=7)}


def test_duplicate_names_keep_every_project() -> None:
    assert _keys((5, "shelves"), (3, "shelves")) == {"shelves": 3, "project-5": 5}


def test_name_equal_to_another_projects_fallback_key() -> None:
    assert _keys((7, "Retail shelves"), (5, "project-7")) == {"project-7": 5, "project-7-2": 7}


def test_ids_with_a_definition_are_skipped() -> None:
    assert _keys((7, "renamed"), (8, "retail"), existing={"retail": 7}) == {"project-8": 8}


def test_a_repeated_id_is_assigned_once() -> None:
    assert _keys((7, "a"), (7, "b")) == {"a": 7}


def test_listing_order_does_not_change_keys() -> None:
    listed = [(5, "project-7"), (7, "Retail shelves"), (3, "shelves"), (4, "shelves")]
    results = {tuple(_keys(*order).items()) for order in itertools.permutations(listed)}
    assert results == {(("shelves", 3), ("project-4", 4), ("project-7", 5), ("project-7-2", 7))}
