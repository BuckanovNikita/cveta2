"""Replay the saved class registry from the first fetch to a clean checkout through the dataset commands."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd
import yaml

from cveta2.domain.verification.schema import BOX_COLUMNS
from cveta2.interfaces.cli import main
from tests.integration.test_managed_cycles import _mutable_registry, _Registry, _versions
from tests.integration.test_managed_dataset import Scenario, _first_fetch, offline, scenario
from tests.integration.test_upload import IMAGE_NAMES
from tests.managed.layout import expect_only_used_classes, load_classes, save_entries

__all__ = ["scenario"]

if TYPE_CHECKING:
    import pytest

_USED, _RENAMED = "person", "pedestrian"
_REQUIRED, _LIVE_ONLY = "bicycle", "bike"
_FORBIDDEN = "car"
_REVIEWED = IMAGE_NAMES[0]
_COMPARED = ("tasks.csv", "snapshot.yaml", "classes.yaml", "dataset.csv")


@dataclass(frozen=True)
class _Run:
    stdout: str
    stderr: str
    error: str | None

    def printed(self, prefix: str) -> str:
        """Return the rest of the stdout line that starts with *prefix*."""
        return next(line.removeprefix(prefix) for line in self.stdout.splitlines() if line.startswith(prefix))


def _csv(directory: Path) -> pd.DataFrame:
    return pd.read_csv(directory / "dataset.csv", dtype=str, keep_default_na=False)


def _entry(entries: list[dict[str, Any]], name: str) -> dict[str, Any]:
    return next(entry for entry in entries if entry["api"]["name"] == name)


def _boxes(rows: pd.DataFrame) -> set[tuple[str, ...]]:
    return {(row["instance_label"], *(str(float(row[column])) for column in BOX_COLUMNS)) for _, row in rows.iterrows()}


@dataclass
class _Replay:
    """One managed dataset driven through the CLI against a run-owned class registry."""

    root: Path
    fixture: Scenario
    registry: _Registry
    capsys: pytest.CaptureFixture[str]

    def cveta2(self, *args: str | Path) -> _Run:
        """Run one command; a refused command keeps the message that the shell prints on stderr."""
        self.capsys.readouterr()
        error = None
        try:
            main([str(arg) for arg in args])
        except SystemExit as stop:
            error = str(stop.code)
        out, err = self.capsys.readouterr()
        return _Run(out, err, error)

    def review_and_rename(self) -> Path:
        """Inspect the all-false defaults, review the expectations, then update through a used-class rename."""
        records = json.loads(self.registry.document.read_bytes())
        draft = _first_fetch(self.root / "draft", self.fixture, review=False)
        self.capsys.readouterr()
        assert draft.metadata.api_url == self.registry.url
        assert self.registry.requests == ["GET /classes.json HTTP/1.1 200"]
        labels = set(_csv(draft.directory).instance_label) - {""}
        assert labels == {_USED}
        assert {record["name"] for record in records} > labels
        assert load_classes(draft.directory) == [
            {"api": record, "retired": False, "old_names": [], "is_empty": False} for record in records
        ]
        expect_only_used_classes(draft.directory)
        reviewed = load_classes(draft.directory)
        assert [entry["api"]["name"] for entry in reviewed if not entry["is_empty"]] == [_USED]
        initial = _csv(draft.directory)

        self.registry.rename(_USED, _RENAMED)
        calls = len(self.registry.requests)
        updated = self.root / "updated"
        run = self.cveta2(
            "dataset",
            "update",
            "--from-dir",
            draft.directory,
            "--output",
            updated,
            "--raw",
            "--save-tasks",
            "--no-skip-validation",
        )
        assert run.error is None, run
        assert run.printed("Обновлённый черновик: ") == str(updated)
        assert self.registry.requests[calls:] == ["GET /classes.json HTTP/1.1 200"]
        expected = json.loads(json.dumps(reviewed))
        _entry(expected, _USED).update(old_names=[_USED])
        _entry(expected, _USED)["api"]["name"] = _RENAMED
        assert load_classes(updated) == expected
        rows = _csv(updated)
        assert set(rows.instance_label) - {""} == {_RENAMED}
        number, boxes = _entry(expected, _RENAMED)["api"]["number"], int(rows.instance_label.eq(_RENAMED).sum())
        assert f"#{number} name: '{_USED}' → '{_RENAMED}'" in run.stdout
        assert f"#{number} label '{_USED}' → '{_RENAMED}' in {boxes} box" in run.stdout
        pd.testing.assert_frame_equal(rows.replace({"instance_label": {_RENAMED: _USED}}), initial)
        snapshot = yaml.safe_load((updated / "snapshot.yaml").read_bytes())
        sources = [name for name in snapshot["extended"]["archives"] if name.startswith("extended/sources/")]
        assert len(sources) == len(self.fixture.sources)
        for name in sources:
            assert set(pd.read_csv(updated / name).instance_label.dropna()) == {_USED}, name
        return updated

    def refuse_publication(self, draft: Path) -> None:
        """Put a forbidden box beside the only box of a required class and check that nothing is published."""
        rows = _csv(draft)
        rows["split"] = rows.image_name.map(lambda name: "val" if name == IMAGE_NAMES[3] else "train")
        assert rows.loc[rows.image_name != _REVIEWED, "instance_label"].eq(_RENAMED).any()
        source = rows.loc[rows.image_name == _REVIEWED].iloc[0].to_dict()
        added = [
            source | {"instance_shape": "box", "instance_label": label} | dict(zip(BOX_COLUMNS, box, strict=True))
            for label, box in ((_REQUIRED, ("10", "10", "30", "30")), (_FORBIDDEN, ("40", "10", "60", "30")))
        ]
        rows = pd.concat([rows, pd.DataFrame(added)], ignore_index=True)
        rows.to_csv(draft / "dataset.csv", index=False)
        entries = load_classes(draft)
        _entry(entries, _REQUIRED)["is_empty"] = False
        save_entries(draft, entries)
        required, forbidden = (_entry(entries, name)["api"]["number"] for name in (_REQUIRED, _FORBIDDEN))
        finding = f"The box belongs to class {forbidden} '{_FORBIDDEN}', which classes.yaml marks is_empty: true."
        missing = (
            f"classes.yaml requires class {required} '{_REQUIRED}' (is_empty: false), "
            "but no valid box of it remains for publication."
        )
        versions = _versions(self.fixture)
        review = self.root / "blocked-review"

        verified = self.cveta2("dataset", "verify", draft, "--for-publish", "--output", review)
        assert verified.error == "Управляемый набор пока не готов к публикации.", verified
        table = {line.partition(" | ")[0]: line for line in verified.stdout.splitlines() if " | " in line}
        assert table["forbidden_class"].startswith("forbidden_class | 1 изображений | " + finding), table
        assert table["missing_class"] == f"missing_class | 1 замечаний | {missing}", table
        log = Path(verified.printed("Журнал: ")).read_text(encoding="utf-8").splitlines()
        issues = {issue["code"]: issue for issue in map(json.loads, (line for line in log if line.startswith("{")))}
        assert issues["forbidden_class"]["row_position"] == len(rows) - 1
        assert issues["missing_class"]["row_position"] is None
        assert issues["missing_class"]["message"] == missing

        published = self.cveta2("dataset", "publish", draft)
        assert published.error == (
            "Boxes in dataset.csv of classes that classes.yaml marks is_empty: true: 1. "
            f"Remove them or change the expectations, then verify again.\n{missing}"
        ), published
        assert published.stderr.endswith(f"Отчёт: {draft / 'report.json'}\nCSV для проверки: {draft / 'errors.csv'}\n")
        assert _versions(self.fixture) == versions

        for errors in (review / "errors.csv", draft / "errors.csv"):
            flagged = pd.read_csv(errors, dtype=str, keep_default_na=False)
            assert set(flagged.image_name) == {_REVIEWED}, errors
            assert _boxes(flagged) == _boxes(rows.loc[rows.image_name == _REVIEWED]), errors
            assert set(flagged.instance_label) == {_RENAMED, _REQUIRED, _FORBIDDEN}, errors
            new = flagged.loc[flagged.issue_state == "new"]
            assert new.instance_label.tolist() == [_FORBIDDEN], errors
            assert new.issue_text.iloc[0].startswith(finding), errors

    def publish_and_check_out(self, draft: Path, patch: pytest.MonkeyPatch) -> None:
        """Publish the corrected draft after a later live rename, then verify a fresh checkout offline."""
        rows = _csv(draft)
        rows.loc[rows.instance_label != _FORBIDDEN].to_csv(draft / "dataset.csv", index=False)
        reviewed = {name: (draft / name).read_bytes() for name in _COMPARED}
        self.registry.rename(_REQUIRED, _LIVE_ONLY)

        verified = self.cveta2("dataset", "verify", draft, "--for-publish", "--output", self.root / "final-review")
        assert verified.error is None, verified
        preview = self.root / "final-review" / "preview"
        assert verified.printed("Предпросмотр: ") == str(preview)
        published = self.cveta2("dataset", "publish", draft)
        assert published.error is None, published
        version = re.fullmatch(r"(\S+?)(?: · .*)?\.", published.printed("Опубликована версия ClearML "))
        assert version is not None, published
        assert _versions(self.fixture) == {version.group(1)}

        clearml_cache, checkout = self.root / "clearml-cache", self.root / "checkout"
        clearml_cache.mkdir()
        patch.setenv("CLEARML_CACHE_DIR", str(clearml_cache))
        patch.setenv("XDG_CACHE_HOME", str(self.root / "fresh-cache"))
        got = self.cveta2("dataset", "get", "--from-version", version.group(1), "--output", checkout)
        assert got.error is None, got
        assert any(clearml_cache.iterdir())
        with offline(self.root / "offline"):
            local = self.cveta2("dataset", "verify", checkout)
        assert local.error is None, local
        snapshot = yaml.safe_load((checkout / "snapshot.yaml").read_bytes())
        assert local.printed("Локальная проверка пройдена · ") == (
            f"{checkout}. Строк — {len(_csv(checkout))}, архивов — {len(snapshot['extended']['archives'])}; "
            "замечаний — 0, блокирующих условий — 0."
        ), local

        from clearml import Dataset

        payload = {"dataset.yaml", *_COMPARED, *snapshot["extended"]["archives"]}
        assert set(Dataset.get(dataset_id=version.group(1)).list_files()) == payload
        for name in payload:
            assert (checkout / name).read_bytes() == (preview / name).read_bytes(), name
        for name in ("tasks.csv", "snapshot.yaml", "classes.yaml"):
            assert (checkout / name).read_bytes() == reviewed[name], name
        # Publication adds only the image path in the first configured cache folder that holds the image.
        stored = _csv(checkout)
        roots = yaml.safe_load((checkout / "dataset.yaml").read_bytes())["images"]["local_root"]
        assert [str(Path(path).parent) for path in stored.image_path] == [roots[0]] * len(stored)
        assert (stored.image_path.map(lambda path: Path(path).name) == stored.image_name).all()
        assert (draft / "dataset.csv").read_bytes() == reviewed["dataset.csv"]
        pd.testing.assert_frame_equal(stored.assign(image_path=""), _csv(draft))
        names = {entry["api"]["name"] for entry in load_classes(checkout)}
        assert _REQUIRED in names
        assert _LIVE_ONLY not in names


def run_class_lifecycle(
    root: Path, fixture: Scenario, patch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Drive init, review, update, a refused and a corrected publication, then a clean checkout."""
    with _mutable_registry(root / "registry") as registry:
        patch.setenv("CLASS_API_URL", registry.url)
        replay = _Replay(root, fixture, registry, capsys)
        draft = replay.review_and_rename()
        calls = len(registry.requests)
        replay.refuse_publication(draft)
        replay.publish_and_check_out(draft, patch)
        # Verify, publish, get and the checkout's verify read only the saved classes.yaml.
        assert registry.requests[calls:] == []


def test_managed_class_lifecycle(
    tmp_path: Path, scenario: Scenario, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run_class_lifecycle(tmp_path, scenario, monkeypatch, capsys)
