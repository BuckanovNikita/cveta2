"""Project publication settings, URL validation and credential redaction."""

import copy
from typing import Any

import pytest
from pydantic import ValidationError

from cveta2.domain.configuration.models import (
    ClearMLDestination,
    ProjectConfig,
    PublicationSettings,
    has_url_userinfo,
    hide_url_userinfo,
)

_PUBLICATION: dict[str, Any] = {
    "clearml": {"project": "Retail/Datasets", "dataset": "retail-shelves", "output_uri": "s3://my-bucket/.clearml"},
    "api_url": "https://classes.example.com/api",
    "empty_classes": [12],
    "s3_roots": ["s3://my-bucket/images"],
}
_RETAIL: dict[str, Any] = {
    "id": 123,
    "name": "Retail shelves",
    "sync_root": "s3://my-bucket/images",
    "publication": _PUBLICATION,
}


def _global(**extra: Any) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "cvat": {"host": "https://cvat.example", "organization": "my-team"},
        "projects": {"retail": copy.deepcopy(_RETAIL)},
        **extra,
    }


def test_publication_block_parses_the_design_example() -> None:
    config = ProjectConfig.model_validate(_global(local_overrides=True))

    publication = config.projects["retail"].publication
    assert "local_overrides" not in config.model_dump()
    assert publication is not None
    assert publication.clearml.output_uri == "s3://my-bucket/.clearml"
    assert publication.empty_classes == [12]
    assert publication.s3_roots == ["s3://my-bucket/images"]


@pytest.mark.parametrize(
    ("drop", "loc"),
    [
        (("clearml", "project"), ("projects", "retail", "publication", "clearml", "project")),
        (("clearml", "dataset"), ("projects", "retail", "publication", "clearml", "dataset")),
        (("api_url",), ("projects", "retail", "publication", "api_url")),
    ],
)
def test_publication_requires_project_dataset_and_api_url(drop: tuple[str, ...], loc: tuple[str, ...]) -> None:
    raw = _global()
    node = raw["projects"]["retail"]["publication"]
    for key in drop[:-1]:
        node = node[key]
    del node[drop[-1]]

    with pytest.raises(ValidationError) as error:
        ProjectConfig.model_validate(raw)

    assert loc in [item["loc"] for item in error.value.errors()]


def test_publication_api_url_rejects_credentials() -> None:
    raw = _global()
    raw["projects"]["retail"]["publication"]["api_url"] = "https://u:p@x/api"

    with pytest.raises(ValidationError, match="without embedded credentials"):
        ProjectConfig.model_validate(raw)


@pytest.mark.parametrize("output_uri", ["s3://key:secret@bucket/x", ""])
def test_output_uri_rejects_embedded_credentials_and_empty(output_uri: str) -> None:
    with pytest.raises(ValidationError):
        ClearMLDestination(project="p", dataset="d", output_uri=output_uri)


# Secrets often hold an unencoded "/", "?" or "#", which ends the authority for urlsplit.
_USERINFO = [
    "https://u:p@cvat.example.com",
    "https://user@cvat.example.com",
    "s3://AKIAEXAMPLE:wJalr/K7MDENG@bucket/.clearml",
    "https://user:pa/ss@cvat.example.com",
    "https://user:pa?ss@cvat.example.com",
    "https://user:p#ss@cvat.example.com",
    "https://u:p@[::1",
    "user:pass@cvat.example.com",
    "key:secret@bucket/x",
    # A secret that starts with digits looks like a port; it is flagged all the same.
    "https://u:12/34@cvat.example.com",
]


@pytest.mark.parametrize("value", _USERINFO)
def test_url_userinfo_is_detected(value: str) -> None:
    assert has_url_userinfo(value)


@pytest.mark.parametrize(
    "value",
    [
        "https://cvat.example.com/a@b",
        "https://classes.example.com/api?x=a@b",
        "https://classes.example.com/api#a@b",
        "s3://minio:9000/bucket/x",
        "s3://bucket/prefix",
        "bare/prefix",
        "https://[::1]:8080/api",
    ],
)
def test_an_at_sign_in_the_path_or_query_is_not_userinfo(value: str) -> None:
    assert not has_url_userinfo(value)
    assert hide_url_userinfo(value) == value


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("s3://AKIAEXAMPLE:wJalr/K7MDENG@bucket/.clearml", "s3://***@bucket/.clearml"),
        ("https://user:p#ss@cvat.example.com", "https://***@cvat.example.com"),
        ("https://u:p@[::1", "https://***@[::1"),
        ("user:pass@cvat.example.com", "***@cvat.example.com"),
        # Cannot be split and has no "@": hidden whole.
        ("https://[::1", "***"),
    ],
)
def test_hide_url_userinfo(value: str, shown: str) -> None:
    assert hide_url_userinfo(value) == shown


@pytest.mark.parametrize("value", [v for v in _USERINFO if v.startswith("https://")])
def test_publication_api_url_rejects_every_userinfo_form(value: str) -> None:
    raw = _global()
    raw["projects"]["retail"]["publication"]["api_url"] = value

    with pytest.raises(ValidationError, match="without embedded credentials"):
        ProjectConfig.model_validate(raw)


@pytest.mark.parametrize("host", [v for v in _USERINFO if v.startswith("https://")])
def test_cvat_host_rejects_every_userinfo_form(host: str) -> None:
    raw = _global()
    raw["cvat"]["host"] = host

    with pytest.raises(ValidationError, match="without credentials"):
        ProjectConfig.model_validate(raw)


@pytest.mark.parametrize("output_uri", _USERINFO)
def test_output_uri_rejects_every_userinfo_form(output_uri: str) -> None:
    with pytest.raises(ValidationError, match="without embedded credentials"):
        ClearMLDestination(project="p", dataset="d", output_uri=output_uri)


def test_output_uri_refuses_an_unparsable_uri() -> None:
    with pytest.raises(ValidationError, match="without embedded credentials"):
        ClearMLDestination(project="p", dataset="d", output_uri="s3://[bad")


@pytest.mark.parametrize(("field", "message"), [("api_url", "without embedded credentials"), ("host", "CVAT host")])
def test_http_urls_refuse_an_unparsable_url(field: str, message: str) -> None:
    raw = _global()
    if field == "host":
        raw["cvat"]["host"] = "https://[bad"
    else:
        raw["projects"]["retail"]["publication"]["api_url"] = "https://[bad/api"

    with pytest.raises(ValidationError, match=message):
        ProjectConfig.model_validate(raw)


def test_url_validators_accept_an_at_sign_in_the_path_or_query() -> None:
    raw = _global()
    raw["projects"]["retail"]["publication"]["api_url"] = "https://classes.example.com/api?owner=a@b"
    raw["projects"]["retail"]["publication"]["clearml"]["output_uri"] = "s3://bucket/team@lab/.clearml"

    publication = ProjectConfig.model_validate(raw).projects["retail"].publication
    assert publication is not None
    assert publication.api_url == "https://classes.example.com/api?owner=a@b"


def test_new_fields_are_not_serialized_at_default() -> None:
    config = ProjectConfig.model_validate(
        {"schema_version": 1, "cvat": {"host": "https://cvat.example"}, "projects": {"a": {"id": 1}}}
    )
    publication = PublicationSettings(
        clearml=ClearMLDestination(project="p", dataset="d"), api_url="https://classes.example.com/api"
    )

    dumped = config.model_dump()
    assert "local_overrides" not in dumped
    assert "publication" not in dumped["projects"]["a"]
    assert ClearMLDestination(project="p", dataset="d").model_dump(mode="json") == {"project": "p", "dataset": "d"}
    assert "s3_roots" not in publication.model_dump()
    assert "output_uri" not in publication.model_dump()["clearml"]


def test_destination_pairs_unique_across_projects() -> None:
    raw = _global()
    raw["projects"]["second"] = {"id": 124, "publication": copy.deepcopy(_PUBLICATION)}
    with pytest.raises(ValidationError) as caught:
        ProjectConfig.model_validate(raw)
    assert caught.value.errors()[0]["msg"] == "Value error, ClearML destination pairs must be unique"
