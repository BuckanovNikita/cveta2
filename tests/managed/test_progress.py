"""Observe managed operations while their underlying call is still held."""

import io
import sys
import threading
from itertools import chain, count
from typing import override

import pytest

from cveta2.adapters.execution import progress
from cveta2.adapters.execution.progress import ProgressEvent, observe_progress, phase
from cveta2.interfaces.managed_progress import command_progress


def test_nested_wait_is_visible_before_release_and_stops_after_exit() -> None:
    updates = threading.Event()
    messages: list[tuple[str, str]] = []

    def record(event: ProgressEvent) -> None:
        messages.append((event.stage, event.status))
        if messages.count(("download", "waiting")) >= 2:
            updates.set()

    with observe_progress(record, interval=0.01), phase("get"), phase("download"):
        assert updates.wait(3)
    assert messages[:2] == [("get", "started"), ("download", "started")]
    assert messages[-2:] == [("download", "finished"), ("get", "finished")]


def test_interrupted_phase_reports_termination_on_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(KeyboardInterrupt), phase("finalize"):
        raise KeyboardInterrupt
    out, err = capsys.readouterr()
    assert out == ""
    assert "started" in err
    assert "interrupted" in err


@pytest.mark.parametrize("interactive", [False, True])
def test_stalled_work_flushes_elapsed_updates_before_exit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *, interactive: bool
) -> None:
    seen = threading.Event()

    class Captured(io.StringIO):
        @override
        def isatty(self) -> bool:
            return interactive

        @override
        def flush(self) -> None:
            if self.getvalue().count("waiting") >= 2:
                seen.set()

    elapsed = chain((0, 0), count(10, 10))
    monkeypatch.setattr(progress, "monotonic", elapsed.__next__)
    stream = Captured()
    monkeypatch.setattr(sys, "stderr", stream)
    with observe_progress(interval=0.01), phase("validating archive"):
        assert "started (0.0s)" in stream.getvalue()
        assert seen.wait(3)
    output = stream.getvalue()
    assert "waiting (10.0s)" in output
    assert "waiting (20.0s)" in output
    assert capsys.readouterr().out == ""
    assert output.count("finished") == 1
    assert ("\r" in output) is interactive
    assert not any(t.name == "cveta2-progress" for t in threading.enumerate())


@pytest.mark.parametrize("interactive", [False, True])
@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
def test_command_progress_counts_successful_work_and_restores_parent(
    monkeypatch: pytest.MonkeyPatch, *, interactive: bool, failure: type[BaseException]
) -> None:

    stream = io.StringIO()
    monkeypatch.setattr(stream, "isatty", lambda: interactive)
    monkeypatch.setattr(sys, "stdout", stream)

    def run() -> None:
        with command_progress(), phase("update"), phase("tasks", 2) as advance:
            advance()
            with phase("download"):
                pass
            if interactive:
                assert "1/2" in stream.getvalue().split("\r")[-1]
            raise failure

    with pytest.raises(failure):
        run()
    output = stream.getvalue()
    assert "1/2" in output
    assert "2/2" not in output
    assert ("\r" in output) is interactive
    assert not any(t.name == "cveta2-progress" for t in threading.enumerate())


def test_command_respects_an_explicit_observer(capsys: pytest.CaptureFixture[str]) -> None:
    seen: list[ProgressEvent] = []
    with observe_progress(seen.append), command_progress(), phase("items", 1) as advance:
        advance()
    assert [event.status for event in seen] == ["started", "advanced", "finished"]
    assert seen[-1].completed == seen[-1].total == 1
    assert capsys.readouterr().out == ""
