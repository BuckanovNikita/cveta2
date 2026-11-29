"""Controlled HTTP regressions for CVAT failure diagnostics and SDK retries."""

import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from email.utils import formatdate
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import override
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest
import urllib3.exceptions
from cvat_sdk import Client
from cvat_sdk.api_client.exceptions import ApiException
from urllib3 import HTTPHeaderDict
from urllib3.util import Retry

from cveta2.adapters.config.settings import CvatConfig
from cveta2.adapters.cvat.connection import open_sdk_api
from cveta2.adapters.cvat.diagnostics import _response_summary, _safe_endpoint
from cveta2.adapters.cvat.sdk_adapter import SdkCvatApiAdapter
from cveta2.adapters.cvat.transport import cvat_read, install_global_request_timeout
from cveta2.adapters.execution.retry import RetryPolicy, configure_retries
from cveta2.application.client.fetch import _FetchMixin
from cveta2.application.client.shared import FetchContext
from cveta2.domain.errors import CvatApiError, CvatRequestDiagnostics, Cveta2Error, TaskDataNotUploadedError
from cveta2.exceptions import CvatRequestDiagnostics as PublicDiagnostics
from tests.helpers import make_task

type Reply = tuple[int, dict[str, str] | HTTPHeaderDict, bytes]
type Route = Callable[[str, str], Reply]


@contextmanager
def _server(route: Route, *, received_cookies: list[str] | None = None) -> Iterator[tuple[str, list[tuple[str, str]]]]:
    calls: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.respond()

        def do_POST(self) -> None:
            self.respond()

        def do_DELETE(self) -> None:
            self.respond()

        def respond(self) -> None:
            calls.append((self.command, self.path))
            if received_cookies is not None:
                received_cookies.append(self.headers.get("Cookie", ""))
            status, headers, body = route(self.command, self.path)
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        @override
        def log_message(self, _format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", calls
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _json_reply(status: int, data: object, request_id: str = "request-123") -> Reply:
    return (
        status,
        {"Content-Type": "application/json", "X-Request-Id": request_id},
        json.dumps(data).encode(),
    )


@pytest.fixture(autouse=True)
def _retry_budget() -> Iterator[None]:
    previous = (RetryPolicy.attempts, RetryPolicy.max_wait)
    configure_retries(attempts=1, max_wait=0)
    yield
    configure_retries(*previous)


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
def test_exhausted_sdk_response_retains_status_request_and_cause(status: int) -> None:
    with (
        _server(lambda _method, _path: _json_reply(status, {"detail": "busy"})) as (
            host,
            calls,
        ),
        Client(host, check_server_version=False) as client,
    ):
        manager = client.api_client.rest_client.pool_manager
        pool = manager.connection_from_url(host)
        original = Retry(total=1, status_forcelist=[status], backoff_factor=0)
        pool.retries = original
        with pytest.raises(CvatApiError) as caught:
            SdkCvatApiAdapter(client).get_task_annotations(7)

        error = caught.value
        assert error.status_code == status
        assert error.__cause__ is not None
        assert error.diagnostics is not None
        assert error.diagnostics.operation == "get_task_annotations"
        assert error.diagnostics.method == "GET"
        assert urlsplit(error.diagnostics.endpoint).path == "/api/tasks/7/annotations/"
        assert ("task_id", 7) in error.diagnostics.resource_ids
        assert ("X-Request-Id", "request-123") in error.diagnostics.request_ids
        assert error.diagnostics.timestamp_utc.utcoffset() == timedelta(0)
        assert len(calls) == 2
        assert pool.retries is original
        assert original.raise_on_status


def test_public_exception_constructor_and_diagnostics_identity() -> None:
    old = CvatApiError("old", 503, 1.5)
    assert old.args == ("old",)
    assert old.status_code == 503
    assert old.retry_after == 1.5
    assert old.diagnostics is None
    assert PublicDiagnostics is CvatRequestDiagnostics


def test_failure_inside_pagination_names_the_failed_page() -> None:
    def route(_method: str, path: str) -> Reply:
        if parse_qs(urlsplit(path).query).get("page") == ["1"]:
            return _json_reply(200, {"results": [], "next": "page-2", "previous": None, "count": 1})
        return _json_reply(500, {"detail": "page failed"}, "page-two")

    with (
        _server(route) as (host, calls),
        Client(host, check_server_version=False) as client,
    ):
        with pytest.raises(CvatApiError) as caught:
            SdkCvatApiAdapter(client).list_organizations()
        diagnostic = caught.value.diagnostics
        assert diagnostic is not None
        assert diagnostic.operation == "list_organizations"
        assert parse_qs(urlsplit(diagnostic.endpoint).query) == {"page": ["2"]}
        assert ("X-Request-Id", "page-two") in diagnostic.request_ids
        assert len(calls) == 2


def test_issue_comments_failure_names_issue_and_originating_task() -> None:
    def route(_method: str, path: str) -> Reply:
        if urlsplit(path).path == "/api/issues":
            return _json_reply(
                200,
                {
                    "results": [
                        {
                            "id": 12,
                            "frame": 0,
                            "resolved": False,
                            "position": [0, 0],
                            "comments": {
                                "count": 1,
                                "url": "/api/comments?issue_id=12",
                            },
                        }
                    ],
                    "next": None,
                    "previous": None,
                    "count": 1,
                },
            )
        return _json_reply(500, {"detail": "comments failed"})

    with (
        _server(route) as (host, _calls),
        Client(host, check_server_version=False) as client,
    ):
        with pytest.raises(CvatApiError) as caught:
            SdkCvatApiAdapter(client).get_task_issues(7)
        diagnostic = caught.value.diagnostics
        assert diagnostic is not None
        assert urlsplit(diagnostic.endpoint).path == "/api/comments"
        assert diagnostic.resource_ids == (("issue_id", 12), ("task_id", 7))
        assert parse_qs(urlsplit(diagnostic.endpoint).query) == {
            "issue_id": ["12"],
            "page": ["1"],
        }


def test_retry_logs_distinguish_cveta2_attempts_and_wait(
    capture_logs: list[str],
) -> None:
    configure_retries(attempts=2, max_wait=0)
    with (
        _server(lambda _method, _path: _json_reply(500, {"detail": "busy"})) as (
            host,
            calls,
        ),
        Client(host, check_server_version=False) as client,
        pytest.raises(CvatApiError),
    ):
        SdkCvatApiAdapter(client).get_task_annotations(42)
    assert len(calls) == 2
    retry_messages = [message for message in capture_logs if "попытка cveta2" in message]
    assert len(retry_messages) == 1
    assert "1/2" in retry_messages[0]
    assert "через 0.00 с" in retry_messages[0]
    assert "get_task_annotations" in retry_messages[0]
    assert "/api/tasks/42/annotations/" in retry_messages[0]


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
def test_controlled_task_failure_preserves_default_strict_and_429_policy(*, strict: bool, status: int) -> None:
    with (
        _server(lambda _method, _path: _json_reply(status, {"detail": "busy"})) as (
            host,
            _calls,
        ),
        Client(host, check_server_version=False) as client,
    ):
        client.api_client.rest_client.pool_manager.connection_from_url(host).retries = Retry(total=0)
        adapter = SdkCvatApiAdapter(client)
        task = make_task(7, name="sample", status="completed")
        context = FetchContext([task], {}, {}, raise_on_failure=strict)
        if strict or status == 429:
            with pytest.raises(Cveta2Error) as caught:
                _FetchMixin.fetch_one_task(adapter, task, context)
            if status == 429:
                assert "НЕ пропущена" in str(caught.value)
            else:
                assert isinstance(caught.value, CvatApiError)
                assert caught.value.status_code == status
        else:
            assert _FetchMixin.fetch_one_task(adapter, task, context) is None


_NO_DATA_BODY = ["Data is not uploaded for the task yet"]


def _task_without_data(status: int, body: object) -> Route:
    """Serve an empty jobs list and answer every task data read with *status* and *body*."""

    def route(_method: str, path: str) -> Reply:
        if path.startswith("/api/jobs"):
            return _json_reply(200, {"count": 0, "next": None, "previous": None, "results": []})
        return _json_reply(status, body)

    return route


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("body", [_NO_DATA_BODY, "Data is not uploaded for the task yet"])
def test_a_task_without_uploaded_data_is_skipped_with_a_notice(
    *, strict: bool, body: object, capture_logs: list[str]
) -> None:
    with (
        _server(_task_without_data(400, body)) as (host, _calls),
        Client(host, check_server_version=False) as client,
    ):
        adapter = SdkCvatApiAdapter(client)
        task = make_task(7, name="still uploading", status="annotation")
        context = FetchContext([task], {}, {}, raise_on_failure=strict)

        assert _FetchMixin.fetch_one_task(adapter, task, context) is None

    notices = [message for message in capture_logs if "#7" in message]
    assert len(notices) == 1
    assert "'still uploading'" in notices[0]
    assert "не загружены" in notices[0]
    assert "HTTP" not in notices[0]


def test_the_no_data_error_names_the_task_and_carries_no_http_dump() -> None:
    with (
        _server(_task_without_data(400, _NO_DATA_BODY)) as (host, _calls),
        Client(host, check_server_version=False) as client,
        pytest.raises(TaskDataNotUploadedError) as caught,
    ):
        SdkCvatApiAdapter(client).get_task_data_meta(7)

    assert str(caught.value) == "В задаче CVAT #7 ещё нет загруженных данных"
    assert caught.value.status_code == 400
    assert caught.value.diagnostics is not None


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (400, ["Some other validation error"]),
        (400, {"detail": "Data is not uploaded for the task yet"}),
        (400, ["Data is not uploaded for the task yet", "and something else"]),
        (404, _NO_DATA_BODY),
    ],
)
def test_only_the_exact_no_data_400_is_skipped(status: int, body: object) -> None:
    with (
        _server(_task_without_data(status, body)) as (host, _calls),
        Client(host, check_server_version=False) as client,
    ):
        adapter = SdkCvatApiAdapter(client)
        task = make_task(7, name="sample", status="annotation")
        with pytest.raises(CvatApiError) as caught:
            _FetchMixin.fetch_one_task(adapter, task, FetchContext([task], {}, {}))

    assert caught.value.status_code == status
    assert not isinstance(caught.value, TaskDataNotUploadedError)


def test_redaction_bounds_response_and_allowlists_request_metadata() -> None:
    body = {
        "detail": "password=plain-secret Bearer bearer-secret " + "busy " * 250,
        "token": "json-secret",
        "cookies": "session-secret",
    }

    def route(_method: str, _path: str) -> Reply:
        status, headers, content = _json_reply(500, body)
        headers.update({"Set-Cookie": "session=cookie-secret", "X-Private": "private-secret"})
        return status, headers, content

    with (
        _server(route) as (host, _calls),
        Client(host, check_server_version=False) as client,
    ):
        adapter = SdkCvatApiAdapter(client)

        @cvat_read
        def fetch(task_id: int) -> None:
            adapter.client.api_client.rest_client.GET(
                host + f"/api/tasks/7/annotations/?token=url-secret&page=2&task_id={task_id}"
                "&password=query-secret#fragment-secret",
                headers={
                    "Authorization": "Bearer request-secret",
                    "Cookie": "request-cookie",
                },
            )

        with pytest.raises(CvatApiError) as caught:
            fetch(7)
        diagnostic = caught.value.diagnostics
        assert diagnostic is not None
        text = str(caught.value) + repr(diagnostic)
        for secret in (
            "plain-secret",
            "bearer-secret",
            "json-secret",
            "session-secret",
            "cookie-secret",
            "private-secret",
            "url-secret",
            "fragment-secret",
            "query-secret",
            "request-secret",
            "request-cookie",
        ):
            assert secret not in text
        assert len(diagnostic.response_summary) <= 512
        assert diagnostic.request_ids == (("X-Request-Id", "request-123"),)
        assert parse_qs(urlsplit(diagnostic.endpoint).query) == {
            "page": ["2"],
            "task_id": ["7"],
        }


def test_raw_html_and_cookies_do_not_reach_sdk_advisory_version_warning(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Retry, "sleep", lambda _self, _response=None: None)

    def route(_method: str, path: str) -> Reply:
        if urlsplit(path).path == "/api/server/about":
            return (
                503,
                {"Content-Type": "text/html", "Set-Cookie": "secret-cookie"},
                b"<html>secret-html</html>",
            )
        return _json_reply(401, {"detail": "login denied"}, "login-id")

    with _server(route) as (host, calls):
        config = CvatConfig(host=host, username="user", password="password")
        with pytest.raises(CvatApiError) as caught, open_sdk_api(config):
            pass
        assert caught.value.status_code == 401
        assert caught.value.diagnostics is not None
        assert urlsplit(caught.value.diagnostics.endpoint).path == "/api/auth/login"
        assert len(calls) == 5
        assert "server API version" in caplog.text
        assert "secret-html" not in caplog.text
        assert "secret-cookie" not in caplog.text


def test_concurrent_calls_keep_resources_independent_and_clear_stale_context() -> None:
    barrier = threading.Barrier(2, timeout=5)

    def route(_method: str, path: str) -> Reply:
        barrier.wait()
        task_id = urlsplit(path).path.split("/")[3]
        return _json_reply(500, {"detail": "failed"}, f"request-{task_id}")

    def fetch(adapter: SdkCvatApiAdapter, task_id: int) -> CvatApiError:
        configure_retries(attempts=1, max_wait=0)
        try:
            adapter.get_task_annotations(task_id)
        except CvatApiError as error:
            return error
        raise AssertionError("Expected failure")

    with (
        _server(route) as (host, _calls),
        Client(host, check_server_version=False) as client,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        adapter = SdkCvatApiAdapter(client)
        futures = [pool.submit(fetch, adapter, task_id) for task_id in (7, 8)]
        for task_id, future in zip((7, 8), futures, strict=True):
            diagnostic = future.result().diagnostics
            assert diagnostic is not None
            assert diagnostic.resource_ids == (("task_id", task_id),)
            assert diagnostic.request_ids == (("X-Request-Id", f"request-{task_id}"),)

    fake = MagicMock()
    fake.api_client.tasks_api.retrieve_annotations.side_effect = ApiException(status=404)
    with pytest.raises(CvatApiError) as caught:
        SdkCvatApiAdapter(fake).get_task_annotations(99)
    assert caught.value.diagnostics is None
    assert "request-7" not in str(caught.value)


def test_non_idempotent_write_keeps_sdk_method_restriction() -> None:
    with (
        _server(lambda _method, _path: _json_reply(503, {"detail": "ambiguous"})) as (
            host,
            calls,
        ),
        Client(host, check_server_version=False) as client,
    ):
        adapter = SdkCvatApiAdapter(client)

        @cvat_read
        def post_once() -> None:
            adapter.client.api_client.rest_client.POST(host + "/api/task", body={})

        with pytest.raises(CvatApiError) as caught:
            post_once()
        assert caught.value.status_code == 503
        assert calls == [("POST", "/api/task")]


def test_warm_injected_pool_keeps_policy_and_connection_configuration() -> None:
    def route(_method: str, path: str) -> Reply:
        return _json_reply(200 if path == "/warm" else 503, {"detail": "busy"})

    with (
        _server(route) as (host, calls),
        Client(host, check_server_version=False) as client,
    ):
        manager = client.api_client.rest_client.pool_manager
        pool = manager.connection_from_url(host)
        policy = Retry(
            total=1,
            status=1,
            read=2,
            connect=2,
            status_forcelist=[503],
            allowed_methods=frozenset({"GET"}),
        )
        pool.retries = policy
        before = dict(manager.connection_pool_kw)
        assert manager.request("GET", host + "/warm").status == 200
        with pytest.raises(CvatApiError) as caught:
            SdkCvatApiAdapter(client).get_task_annotations(7)
        assert caught.value.status_code == 503
        assert len(calls) == 3
        assert manager.connection_pool_kw == before
        assert pool.retries is policy
        assert policy.raise_on_status
        assert policy.allowed_methods == frozenset({"GET"})


@pytest.mark.parametrize("content_type", ["text/plain", "text/html", ""])
def test_html_fragments_are_omitted_even_without_html_content_type(
    content_type: str,
) -> None:
    assert _response_summary(b"<h1>gateway</h1><pre>secret</pre>", content_type) == "HTML-ответ скрыт"


def test_url_userinfo_and_nonidentifier_queries_are_removed() -> None:
    assert (
        _safe_endpoint("https://user:password@example.test/api/tasks/7?token=secret&page=2&task_id=7#secret")
        == "https://example.test/api/tasks/7?page=2&task_id=7"
    )


def _about_reply() -> Reply:
    return _json_reply(
        200, {"version": "2.82.0", "name": "CVAT", "description": "test", "logo_url": "", "subtitle": "test"}
    )


def test_bootstrap_redacts_unlabeled_echoed_request_credentials() -> None:
    def route(_method: str, path: str) -> Reply:
        if urlsplit(path).path == "/api/server/about":
            return _about_reply()
        return _json_reply(401, {"detail": "Refused login for alice with s3cret-value"})

    with _server(route) as (host, _calls):
        config = CvatConfig(host=host, username="alice", password="s3cret-value")
        with pytest.raises(CvatApiError) as caught, open_sdk_api(config):
            pass
        assert "alice" not in str(caught.value)
        assert "s3cret-value" not in str(caught.value)
        assert caught.value.diagnostics is not None
        assert "[redacted]" in caught.value.diagnostics.response_summary


def test_request_context_does_not_survive_a_swallowed_failure_or_success() -> None:
    with (
        _server(lambda _method, _path: _json_reply(500, {"detail": "failed"})) as (
            host,
            _calls,
        ),
        Client(host, check_server_version=False) as client,
    ):
        with pytest.raises(CvatApiError):
            SdkCvatApiAdapter(client).get_task_annotations(7)

        @cvat_read
        def later(task_id: int) -> None:
            raise ApiException(status=404, reason=f"Missing task {task_id}")

        with pytest.raises(CvatApiError) as caught:
            later(99)
        assert caught.value.diagnostics is None
        assert "request-123" not in str(caught.value)


def test_exhausted_connection_failure_retains_actual_request_and_cause(
    capture_logs: list[str],
) -> None:
    configure_retries(attempts=2, max_wait=0)
    # A bound but non-listening owned socket reliably refuses connections and
    # prevents another process from reusing the chosen port during the test.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        host = f"http://127.0.0.1:{reserved.getsockname()[1]}"
        with Client(host, check_server_version=False) as client:
            pool = client.api_client.rest_client.pool_manager.connection_from_url(host)
            pool.retries = Retry(total=0)
            with pytest.raises(CvatApiError) as caught:
                SdkCvatApiAdapter(client).get_task_annotations(11)
        error = caught.value
        assert error.status_code == 0
        assert isinstance(error.__cause__, urllib3.exceptions.MaxRetryError)
        assert error.diagnostics is not None
        assert error.diagnostics.endpoint == host + "/api/tasks/11/annotations/"
        assert error.diagnostics.resource_ids == (("task_id", 11),)
        assert error.diagnostics.status_code == 0
        assert error.diagnostics.request_ids == ()
        assert any("попытка cveta2 1/2" in message for message in capture_logs)

    @cvat_read
    def unrelated() -> None:
        raise ApiException(status=404)

    with pytest.raises(CvatApiError) as next_error:
        unrelated()
    assert next_error.value.diagnostics is None


def test_explicit_request_retry_policy_overrides_warm_pool_without_mutation() -> None:
    with (
        _server(lambda _method, _path: _json_reply(503, {"detail": "busy"})) as (
            host,
            calls,
        ),
        Client(host, check_server_version=False) as client,
    ):
        manager = client.api_client.rest_client.pool_manager
        pool = manager.connection_from_url(host)
        pool_policy = Retry(total=0)
        pool.retries = pool_policy
        with pytest.raises(CvatApiError):
            SdkCvatApiAdapter(client).get_task_annotations(7)
        request_policy = Retry(total=1, status_forcelist=[503], backoff_factor=0)
        response = manager.request("GET", host + "/api/tasks/8", retries=request_policy)
        assert response.status == 503
        assert len(calls) == 3
        assert pool.retries is pool_policy
        assert request_policy.raise_on_status
        assert request_policy.total == 1


@pytest.mark.parametrize(
    ("headers", "query", "url_query", "secret"),
    [
        (
            {"Cookie": "sessionid=session-private-value"},
            [],
            "",
            "session-private-value",
        ),
        (
            {"Cookie": 'sessionid="quoted-private-value"; csrftoken=csrf-value'},
            [],
            "",
            "quoted-private-value",
        ),
        (
            {"Cookie": "sessionid=session-value; csrftoken=csrf-private-value"},
            [],
            "",
            "csrf-private-value",
        ),
        ({"X-API-Key": "header-private-value"}, [], "", "header-private-value"),
        (
            {"X-CSRFToken": "csrf-header-private-value"},
            [],
            "",
            "csrf-header-private-value",
        ),
        (
            {"Proxy-Authorization": "Bearer proxy-private-value"},
            [],
            "",
            "proxy-private-value",
        ),
        ({}, [("token", "query-private-value")], "", "query-private-value"),
        (
            {},
            [("opaque_credential", "opaque-private-value")],
            "",
            "opaque-private-value",
        ),
        ({}, [], "?token=url-private-value", "url-private-value"),
    ],
)
def test_echoed_cookie_header_and_query_secrets_are_redacted(
    headers: dict[str, str], query: list[tuple[str, str]], url_query: str, secret: str
) -> None:
    def route(_method: str, _path: str) -> Reply:
        status, response_headers, body = _json_reply(500, {"detail": f"Refused cookie {secret}"})
        response_headers["X-Correlation-Id"] = secret
        return status, response_headers, body

    with (
        _server(route) as (host, _calls),
        Client(host, check_server_version=False) as client,
    ):
        SdkCvatApiAdapter(client)

        @cvat_read
        def fetch() -> None:
            client.api_client.rest_client.GET(host + "/api/tasks/7" + url_query, query_params=query, headers=headers)

        with pytest.raises(CvatApiError) as caught:
            fetch()
        diagnostic = caught.value.diagnostics
        assert diagnostic is not None
        assert secret not in str(caught.value)
        assert secret not in repr(diagnostic)
        assert "[redacted]" in diagnostic.response_summary
        assert ("X-Correlation-Id", "[redacted]") in diagnostic.request_ids
        assert urlsplit(diagnostic.endpoint).query == ""


_JOB_WITH_NULL_UPDATED_DATE = {
    "url": "http://x/api/jobs/1",
    "id": 1,
    "task_id": 7,
    "project_id": 1,
    "assignee": None,
    "guide_id": None,
    "dimension": "2d",
    "bug_tracker": None,
    "status": "annotation",
    "stage": "annotation",
    "state": "new",
    "mode": "annotation",
    "frame_count": 1,
    "start_frame": 0,
    "stop_frame": 0,
    "data_chunk_size": 1,
    "data_compressed_chunk_type": "imageset",
    "data_original_chunk_type": "imageset",
    "created_date": "2026-01-01T00:00:00Z",
    "updated_date": None,
    "issues": {"url": "x", "count": 0},
    "labels": {"url": "x"},
    "type": "annotation",
    "organization": None,
    "target_storage": None,
    "source_storage": None,
    "assignee_updated_date": None,
    "parent_job_id": None,
}


def test_a_cookie_flag_does_not_blank_the_request_id() -> None:
    """CVAT sends ``sessionfresh=1``; as a "secret" it removed every 1 from the ID the user is told to look up."""
    request_id = "1dafa591-eed1-4fce-88e8-1ae19b1fd2a8"

    def route(_method: str, _path: str) -> Reply:
        status, response_headers, body = _json_reply(500, {"detail": "Worker 11 failed."})
        response_headers["X-Request-Id"] = request_id
        return status, response_headers, body

    with (
        _server(route) as (host, _calls),
        Client(host, check_server_version=False) as client,
    ):
        SdkCvatApiAdapter(client)

        @cvat_read
        def fetch() -> None:
            client.api_client.rest_client.GET(
                host + "/api/tasks/7",
                headers={"Cookie": "sessionid=session-private-value; sessionfresh=1"},
            )

        with pytest.raises(CvatApiError) as caught:
            fetch()
        diagnostic = caught.value.diagnostics
        assert diagnostic is not None
        assert ("X-Request-Id", request_id) in diagnostic.request_ids
        assert "Worker 11 failed." in diagnostic.response_summary
        assert "session-private-value" not in str(caught.value)


def test_sdk_session_cookies_preserve_request_id_and_redact_echoed_credentials() -> None:
    request_id = "1dafa591-eed1-4fce-88e8-1ae19b1fd2a8"
    session = "synthetic-session-value"
    csrf = "synthetic-csrf-value"
    cookies: list[str] = []

    def route(method: str, path: str) -> Reply:
        if (method, path) == ("GET", "/api/server/about"):
            return _about_reply()
        if (method, path) == ("POST", "/api/auth/login"):
            status, headers, body = _json_reply(200, {"key": "synthetic-login-key"})
            login_headers = HTTPHeaderDict(headers)
            # CVAT 2.82.0 response middleware sets CSRF, freshness, then session.
            for cookie, age, flags in (
                (f"csrftoken={csrf}", 31449600, ""),
                ("sessionfresh=1", 86400, " HttpOnly;"),
                (f"sessionid={session}", 1209600, " HttpOnly;"),
            ):
                expires = formatdate(time.time() + age, usegmt=True)
                login_headers.add(
                    "Set-Cookie", f"{cookie}; expires={expires};{flags} Max-Age={age}; Path=/; SameSite=Lax"
                )
            return status, login_headers, body
        return _json_reply(404, {"detail": f"Worker 11 failed. {session} {csrf}"}, request_id)

    with (
        _server(route, received_cookies=cookies) as (host, calls),
        open_sdk_api(CvatConfig(host=host, username="offline-user", password="offline-password")) as adapter,
        pytest.raises(CvatApiError) as caught,
    ):
        adapter.get_task_annotations(7)

    assert calls == [("GET", "/api/server/about"), ("POST", "/api/auth/login"), ("GET", "/api/tasks/7/annotations/")]
    about_cookie, login_cookie, task_cookie = cookies
    assert not about_cookie
    assert not login_cookie
    assert {name: item.value for name, item in SimpleCookie(task_cookie).items()} == {
        "sessionid": session,
        "csrftoken": csrf,
        "sessionfresh": "1",
    }
    diagnostic = caught.value.diagnostics
    assert diagnostic is not None
    assert diagnostic.request_ids == (("X-Request-Id", request_id),)
    assert "Worker 11 failed." in diagnostic.response_summary
    rendered = str(caught.value)
    assert request_id in rendered
    assert "Worker 11 failed." in rendered
    for secret in (session, csrf):
        assert secret not in rendered
        assert secret not in diagnostic.response_summary


def test_undeserializable_payload_becomes_cvat_api_error() -> None:
    """A payload the SDK cannot parse must not cross the port as an SDK error."""
    page = {"count": 1, "next": None, "previous": None, "results": [_JOB_WITH_NULL_UPDATED_DATE]}
    with (
        _server(lambda _method, _path: _json_reply(200, page)) as (host, _calls),
        Client(host, check_server_version=False) as client,
        pytest.raises(CvatApiError) as caught,
    ):
        SdkCvatApiAdapter(client).get_task_jobs(7)

    assert caught.value.status_code == 0
    assert isinstance(caught.value.__cause__, TypeError)


def test_data_meta_with_null_chunks_updated_date_still_uses_raw_fallback() -> None:
    meta = {
        "chunks_updated_date": None,
        "chunk_size": 1,
        "size": 1,
        "image_quality": 70,
        "start_frame": 0,
        "stop_frame": 0,
        "frame_filter": "",
        "frames": [{"name": "a.jpg", "width": 4, "height": 3, "related_files": 0, "has_related_context": False}],
        "deleted_frames": [],
        "included_frames": None,
    }
    with (
        _server(lambda _method, _path: _json_reply(200, meta)) as (host, _calls),
        Client(host, check_server_version=False) as client,
    ):
        result = SdkCvatApiAdapter(client).get_task_data_meta(7)

    assert [(frame.name, frame.width, frame.height) for frame in result.frames] == [("a.jpg", 4, 3)]


def test_mistyped_host_scheme_becomes_cvat_api_error_naming_the_host() -> None:
    """The SDK rejects the scheme before any request; the CLI needs a typed error."""
    config = CvatConfig(host="htps://cvat.example", username="user", password="password")

    with pytest.raises(CvatApiError) as caught, open_sdk_api(config):
        pass

    assert "htps://cvat.example" in str(caught.value)
    assert caught.value.__cause__ is not None
    assert not isinstance(caught.value.__cause__, Cveta2Error)


def test_delete_answered_503_with_retry_after_is_sent_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """urllib3 honours Retry-After for any method; a replayed DELETE then reports 404."""
    monkeypatch.setattr(Retry, "sleep", lambda _self, _response=None: None)
    reply = (503, {"Content-Type": "application/json", "Retry-After": "1"}, b'{"detail": "busy"}')
    with (
        _server(lambda _method, _path: reply) as (host, calls),
        Client(host, check_server_version=False) as client,
    ):
        with pytest.raises(CvatApiError) as caught:
            SdkCvatApiAdapter(client).delete_task(42)
        assert caught.value.status_code == 503
        assert calls == [("DELETE", "/api/tasks/42")]


def test_pool_status_retries_apply_to_reads_but_not_to_delete() -> None:
    with (
        _server(lambda _method, _path: _json_reply(503, {"detail": "busy"})) as (host, calls),
        Client(host, check_server_version=False) as client,
    ):
        pool = client.api_client.rest_client.pool_manager.connection_from_url(host)
        policy = Retry(total=2, status_forcelist=[503], allowed_methods=None, backoff_factor=0)
        pool.retries = policy
        adapter = SdkCvatApiAdapter(client)

        with pytest.raises(CvatApiError):
            adapter.delete_task(42)
        assert [method for method, _path in calls] == ["DELETE"]

        calls.clear()
        with pytest.raises(CvatApiError):
            adapter.get_task_annotations(7)
        assert [method for method, _path in calls] == ["GET", "GET", "GET"]
        assert pool.retries is policy
        assert policy.status is None
        assert policy.respect_retry_after_header


def test_delete_read_timeout_is_not_replayed() -> None:
    release = threading.Event()

    def route(_method: str, _path: str) -> Reply:
        release.wait(timeout=2)
        return _json_reply(204, {})

    with (
        _server(route) as (host, calls),
        Client(host, check_server_version=False) as client,
    ):
        install_global_request_timeout(0.2)
        try:
            with pytest.raises(CvatApiError):
                SdkCvatApiAdapter(client).delete_task(42)
        finally:
            release.set()
            install_global_request_timeout(None)
        assert calls == [("DELETE", "/api/tasks/42")]
