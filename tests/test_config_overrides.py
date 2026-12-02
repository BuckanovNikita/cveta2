"""Historical override settings cannot influence a dataset draft."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest
import yaml

import cveta2
from cveta2.adapters.class_api.http import HttpClassApi
from cveta2.domain.configuration.models import MigrationRequired
from cveta2.interfaces.cli import CliApp
from cveta2.interfaces.commands import setup_attachment
from cveta2.interfaces.commands.interactive import primitives
from tests.api_helpers import _scoped
from tests.helpers import CFG, patch_cli_client, write_config_yaml

if TYPE_CHECKING:
    from pathlib import Path

    from tests.fixtures.fake_cvat_project import LoadedFixtures

_DESTINATION = {"project": "Retail/Datasets", "dataset": "retail-shelves"}


@pytest.mark.parametrize("entry", ["cli", "python"])
def test_fetch_uses_team_publication(
    entry: str,
    normal_fake: LoadedFixtures,
    isolated_config_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(HttpClassApi, "fetch", lambda _self, _url: [])
    cache = tmp_path / "cache"
    cache.mkdir()
    team = write_config_yaml(
        tmp_path / "team.yaml",
        schema_version=1,
        cvat={"host": CFG.host},
        cache_folders=[str(cache)],
        local_overrides=True,
        projects={
            "retail": {
                "id": normal_fake.project.id,
                "publication": {"clearml": _DESTINATION, "api_url": "https://classes.example.com/api"},
            }
        },
    )
    credentials = {"username": "alice", "password": "private"}
    cfg = write_config_yaml(
        isolated_config_path,
        schema_version=1,
        global_config=str(team),
        cvat=credentials,
        overrides={"projects": {"retail": {"publication": {"clearml": {"dataset": "retail-shelves-alice"}}}}},
    )
    _, connection = _scoped(normal_fake, config_path=cfg)
    out = tmp_path / "out"
    original_personal = cfg.read_bytes()
    original_team = team.read_bytes()

    def run_fetch() -> None:
        if entry == "cli":
            with patch_cli_client(connection.client):
                CliApp().run(
                    ["fetch", "--project", str(normal_fake.project.id), "--output-dir", str(out), "--no-images"]
                )
        else:
            cveta2.fetch(normal_fake.project.id, out, connection=connection, download_images=False)

    with pytest.raises(SystemExit if entry == "cli" else MigrationRequired, match="cveta2 setup"):
        run_fetch()
    assert cfg.read_bytes() == original_personal
    assert not out.exists()

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.delenv("CVETA2_NO_INTERACTIVE", raising=False)
    monkeypatch.setattr(primitives, "text", lambda *_args, **options: options["default"])
    monkeypatch.setattr(primitives, "confirm", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(setup_attachment, "CvatClient", lambda _candidate: connection.client)
    CliApp().run(["setup"])

    migrated_personal = cfg.read_bytes()
    assert "overrides" not in yaml.safe_load(migrated_personal)
    run_fetch()

    assert yaml.safe_load((out / "dataset.yaml").read_text(encoding="utf-8"))["clearml"] == _DESTINATION
    assert team.read_bytes() == original_team
    assert cfg.read_bytes() == migrated_personal
