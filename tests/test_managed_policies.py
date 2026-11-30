"""Behavioral contracts for stable split, overlap and comparison policies."""

import pandas as pd
import pytest

from cveta2.domain.managed.models import ManagedError
from cveta2.domain.managed.policies import (
    compare_frames,
    propagate_splits,
    rebuild_assignments,
    resolve_overlaps,
    split_collisions,
    split_conflicts,
)


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "image_name": ["a.jpg", "b.jpg", "c.jpg"],
            "image_path": ["/images/a.jpg", "/images/b.jpg", "/images/c.jpg"],
            "instance_label": ["helmet", "person", ""],
            "split": ["wrong", "wrong", "wrong"],
            "source_id": ["main", "main", "imported"],
        }
    )


@pytest.mark.parametrize(
    ("frame", "hashes", "published"),
    [
        (pd.DataFrame({"image_path": ["/a.jpg"]}), {"/a.jpg": "a"}, {"a": "other"}),
        (
            pd.DataFrame([["/a.jpg", "/b.jpg"]], columns=["image_path", "image_path"]),
            {},
            {},
        ),
    ],
)
def test_propagate_splits_rejects_duplicate_columns_and_invalid_published_splits(
    frame: pd.DataFrame, hashes: dict[str, str], published: dict[str, str]
) -> None:
    """No ambiguous identity or invalid published split is silently propagated."""
    with pytest.raises(ManagedError):
        propagate_splits(frame, hashes, published)


FRAME = pd.DataFrame(
    {
        "image_name": ["a.png", "a.png", "b.png", "new.png"],
        "image_path": ["/i/a", "/i/a", "/i/b", "/i/new"],
        "split": ["val", "val", "", ""],
    }
)
HASHES = {"/i/a": "ha", "/i/b": "hb", "/i/new": "hn"}


def test_propagate_splits_writes_published_split_and_counts_rows() -> None:
    result, replaced = propagate_splits(FRAME, HASHES, {"ha": "train", "hb": "test"})
    assert result["split"].tolist() == ["train", "train", "test", ""]
    assert replaced == 3
    assert FRAME["split"].tolist() == ["val", "val", "", ""]  # input untouched


def test_propagate_splits_leaves_a_row_without_a_hash_unchanged() -> None:
    result, replaced = propagate_splits(FRAME, {"/i/b": "hb"}, {"ha": "train", "hb": "test"})
    assert result["split"].tolist() == ["val", "val", "test", ""]
    assert replaced == 1


def test_propagate_splits_adds_an_empty_split_column() -> None:
    result, replaced = propagate_splits(FRAME.drop(columns="split"), HASHES, {})
    assert result["split"].tolist() == ["", "", "", ""]
    assert replaced == 0


def test_rebuild_assignments_keeps_removed_images_and_skips_empty_splits() -> None:
    assert rebuild_assignments(FRAME, HASHES, {"ha": "train", "gone": "test"}) == {"gone": "test", "ha": "val"}


def test_rebuild_assignments_rejects_an_unknown_split() -> None:
    with pytest.raises(ManagedError, match=r"Invalid split for image: a\.png"):
        rebuild_assignments(FRAME.assign(split="holdout"), HASHES, {})


def _overlap() -> tuple[pd.DataFrame, dict[str, str]]:
    frame = pd.DataFrame(
        {
            "image_name": ["a.jpg", "a.jpg", "b.jpg"],
            "image_path": ["/one/a.jpg", "/two/a.jpg", "/two/b.jpg"],
            "source_id": ["first", "second", "second"],
            "instance_label": ["one", "two", "three"],
        }
    )
    return frame, {"/one/a.jpg": "same", "/two/a.jpg": "same", "/two/b.jpg": "other"}


def _with_tasks(frame: pd.DataFrame, tasks: list[int | str | None]) -> pd.DataFrame:
    return frame.assign(task_id=pd.Series(tasks, index=frame.index, dtype=object))


@pytest.mark.parametrize("order", [["first", "second"], ["second", "first"]])
def test_overlap_keeps_the_source_with_the_highest_task_id_whatever_the_order(order: list[str]) -> None:
    """As in merge --by-task, the later CVAT task owns the content."""
    frame, hashes = _overlap()
    frame = _with_tasks(frame, [7, 12, 12])
    original = frame.copy(deep=True)
    result = resolve_overlaps(frame, hashes, order)
    assert result["instance_label"].tolist() == ["two", "three"]
    pd.testing.assert_frame_equal(frame, original)


def test_overlap_source_with_a_task_id_beats_an_earlier_source_without_one() -> None:
    """An S3 CSV listed first without task IDs loses to a CVAT source."""
    frame, hashes = _overlap()
    frame = _with_tasks(frame, [None, 120, 120])
    result = resolve_overlaps(frame, hashes, ["first", "second"])
    assert result["instance_label"].tolist() == ["two", "three"]


@pytest.mark.parametrize(("order", "kept"), [(["first", "second"], "one"), (["second", "first"], "two")])
def test_overlap_without_task_ids_keeps_the_first_listed_source(order: list[str], kept: str) -> None:
    """With no task ID on any side, the dataset's source order decides."""
    frame, hashes = _overlap()
    result = resolve_overlaps(frame, hashes, order)
    assert result["instance_label"].tolist() == [kept, "three"]
    result = resolve_overlaps(_with_tasks(frame, ["", "n/a", ""]), hashes, order)
    assert result["instance_label"].tolist() == [kept, "three"]


def test_overlap_task_id_tie_keeps_the_first_listed_source() -> None:
    frame, hashes = _overlap()
    result = resolve_overlaps(_with_tasks(frame, [5, 5, 5]), hashes, ["second", "first"])
    assert result["instance_label"].tolist() == ["two", "three"]


def test_overlap_compares_the_highest_task_id_of_each_source() -> None:
    """Every row of the content counts, not the first one met."""
    frame, hashes = _overlap()
    frame.loc[3] = ["a.jpg", "/one/a2.jpg", "first", "four"]
    hashes["/one/a2.jpg"] = "same"
    result = resolve_overlaps(_with_tasks(frame, [3, 9, 9, 10]), hashes, ["second", "first"])
    assert result["instance_label"].tolist() == ["one", "three", "four"]


def test_overlap_source_missing_from_the_definition_ranks_after_listed_ones() -> None:
    frame, hashes = _overlap()
    result = resolve_overlaps(frame, hashes, ["second"])
    assert result["instance_label"].tolist() == ["two", "three"]


def test_overlap_keeps_rows_without_a_source() -> None:
    """Rows the user added without source_id are not ranked and stay."""
    frame, hashes = _overlap()
    frame.loc[3] = ["a.jpg", "/third/a.jpg", "", "mine"]
    hashes["/third/a.jpg"] = "same"
    result = resolve_overlaps(frame, hashes, ["first", "second"])
    assert result["instance_label"].tolist() == ["one", "three", "mine"]


def test_duplicate_content_within_one_source_is_untouched() -> None:
    frame, hashes = _overlap()
    frame["source_id"] = "first"
    result = resolve_overlaps(_with_tasks(frame, [1, 2, 3]), hashes, ["second", "first"])
    assert result["instance_label"].tolist() == ["one", "two", "three"]


def test_filename_conflicts_are_not_resolved_by_source_selection() -> None:
    """Same basenames with different bytes must be corrected before training."""
    frame, hashes = _overlap()
    hashes["/two/a.jpg"] = "different"
    with pytest.raises(ManagedError, match="filename"):
        resolve_overlaps(frame, hashes, ["first", "second"])


def test_unmapped_transformed_rows_are_preserved_without_invented_sources() -> None:
    """Lack of lineage remains honest instead of being guessed from filenames."""
    frame = _frame().drop(columns="source_id")
    hashes = {path: path for path in frame["image_path"]}
    result = resolve_overlaps(frame, hashes, ["main"])
    pd.testing.assert_frame_equal(result, frame)


def test_compare_reports_multiset_row_and_image_class_split_changes() -> None:
    """Duplicate counts, additions/removals and retained-image edits are visible."""
    old = pd.DataFrame(
        {
            "image_name": ["a.jpg", "a.jpg", "b.jpg"],
            "instance_label": ["cat", "cat", "dog"],
            "split": ["train", "train", "val"],
        }
    )
    new = pd.DataFrame(
        {
            "split": ["test", "train"],
            "instance_label": ["fox", "bird"],
            "image_name": ["a.jpg", "c.jpg"],
        }
    )
    summary = compare_frames(old, new)
    assert summary["rows"] == {
        "old": 3,
        "new": 2,
        "added": 2,
        "removed": 3,
        "unchanged": 0,
    }
    assert summary["images"] == {
        "added": ["c.jpg"],
        "removed": ["b.jpg"],
        "changed": ["a.jpg"],
    }
    assert summary["classes"] == {"added": ["bird", "fox"], "removed": ["cat", "dog"]}
    assert summary["splits"]["old"] == {"train": 1, "val": 1}
    assert summary["splits"]["new"] == {"test": 1, "train": 1}
    assert compare_frames(old, old.iloc[::-1])["rows"]["unchanged"] == 3


def test_compare_normalizes_missing_cells_and_rejects_opaque_values() -> None:
    """Missing lexical cells compare consistently; unsupported values fail clearly."""
    old = pd.DataFrame({"image_name": ["a.jpg"], "label": [None]})
    new = pd.DataFrame({"label": [float("nan")], "image_name": ["a.jpg"]})
    assert compare_frames(old, new)["rows"]["unchanged"] == 1
    old = pd.DataFrame({"image_name": ["a.jpg"], "opaque": [object()]})
    with pytest.raises(ManagedError, match="Unsupported"):
        compare_frames(old, new)


def test_split_collisions_go_by_content() -> None:
    frame = pd.DataFrame(
        {
            "image_name": ["a.png", "copy.png", "b.png", "b.png"],
            "image_path": ["/i/a", "/i/copy", "/i/b", "/i/b"],
            "split": ["train", "val", "train", ""],
        }
    )
    assert split_collisions(frame, {"/i/a": "h", "/i/copy": "h", "/i/b": "hb"}) == ("a.png", "copy.png")


def test_split_collisions_fall_back_to_the_path_and_skip_unhashed_rows() -> None:
    frame = pd.DataFrame({"image_path": ["/i/a", "/i/c", "/i/x"], "split": ["train", "val", "val"]})
    assert split_collisions(frame, {"/i/a": "h", "/i/c": "h"}) == ("/i/a", "/i/c")


def test_split_conflicts_name_each_moved_image_with_its_published_and_current_split() -> None:
    assert split_conflicts(FRAME, HASHES, {"ha": "train", "hb": "test"}) == (("a.png", "train", "val"),)


def test_split_collisions_do_not_name_pending_copies() -> None:
    frame = pd.DataFrame(
        {
            "image_name": ["a.png", "b.png", "pending.png"],
            "image_path": ["/i/a", "/i/b", "/i/p"],
            "split": ["train", "val", ""],
        }
    )
    assert split_collisions(frame, {"/i/a": "h", "/i/b": "h", "/i/p": "h"}) == ("a.png", "b.png")
