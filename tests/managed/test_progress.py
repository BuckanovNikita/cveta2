"""Observe managed operations while their underlying call is still held."""

import io
import re
import sys
import threading
from itertools import chain, count
from typing import override

import pytest

from cveta2.adapters.execution import progress
from cveta2.adapters.execution.progress import ProgressEvent, observe_progress, phase
from cveta2.interfaces import managed_progress
from cveta2.interfaces.managed_progress import command_progress

_TIMER = re.compile(r"\((\d+\.\d)s\)")


class Terminal(io.StringIO):
    """Stand in for a terminal and signal once a stage has shown two different elapsed times."""

    def __init__(self, stage: str) -> None:
        """Watch the redraws that name ``stage``."""
        super().__init__()
        self.stage = stage
        self.updated = threading.Event()

    @override
    def isatty(self) -> bool:
        return True

    def frames(self) -> list[str]:
        """Return each redraw of the progress line that names the stage."""
        return [frame.rstrip() for frame in self.getvalue().split("\r") if self.stage in frame]

    def timers(self) -> set[str]:
        return {timer for frame in self.frames() for timer in _TIMER.findall(frame)}

    @override
    def write(self, text: str) -> int:
        written = super().write(text)
        if len(self.timers()) >= 2:
            self.updated.set()
        return written


def hold_terminal(monkeypatch: pytest.MonkeyPatch, stage: str) -> Terminal:
    """Attach stdout to a terminal whose clock advances ten seconds per reading."""
    terminal = Terminal(stage)
    # The stand-in has no window size, so an inherited one would shorten the watched stage names.
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.delenv("LINES", raising=False)
    monkeypatch.setattr(sys, "stdout", terminal)
    monkeypatch.setattr(progress, "monotonic", count(0, 10).__next__)
    return terminal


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


def test_terminal_shows_elapsed_time_of_an_opaque_step_inside_counted_work(monkeypatch: pytest.MonkeyPatch) -> None:
    terminal = hold_terminal(monkeypatch, "archive")
    with observe_progress(interval=0.01), command_progress(), phase("get"), phase("files", 7) as advance:
        for _ in range(6):
            advance()
        with phase("archive"):
            assert terminal.updated.wait(3)
    assert all("6/7" in frame for frame in terminal.frames())


def test_terminal_shows_elapsed_time_while_one_counted_item_is_held(monkeypatch: pytest.MonkeyPatch) -> None:
    terminal = hold_terminal(monkeypatch, "tasks")
    with observe_progress(interval=0.01), command_progress(), phase("update"), phase("tasks", 2):
        assert terminal.updated.wait(3)
        assert all("0/2" in frame for frame in terminal.frames())


def test_terminal_keeps_the_timer_and_counter_of_a_long_stage_on_a_narrow_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uri = "s3://example-bucket/" + "annotations/" * 12 + "extra.csv"
    terminal = hold_terminal(monkeypatch, "Чтение CSV s3://example-bucket")
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LINES", "24")
    with (
        observe_progress(interval=0.01),
        command_progress(),
        phase(f"Обновление {uri}"),
        phase("sources", 3) as advance,
    ):
        advance()
        with phase(f"Чтение CSV {uri}"):
            assert terminal.updated.wait(3)
            frames = terminal.frames()
    assert all("1/3" in frame and _TIMER.search(frame) for frame in frames)
    assert all(len(row) < 80 for redraw in terminal.getvalue().split("\r") for row in redraw.rstrip().splitlines())


def test_terminal_reporting_zero_columns_keeps_the_whole_stage_name(monkeypatch: pytest.MonkeyPatch) -> None:
    terminal = hold_terminal(monkeypatch, "Проверка управляемого датасета")
    # tqdm reads the width of a stream without a window as COLUMNS - 1.
    monkeypatch.setenv("COLUMNS", "1")
    monkeypatch.setenv("LINES", "24")
    with observe_progress(interval=0.01), command_progress(), phase("Проверка управляемого датасета"):
        assert terminal.updated.wait(3)


def test_terminal_restores_a_stage_with_the_time_its_inner_step_took(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0
    terminal = Terminal("tasks")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(sys, "stdout", terminal)
    monkeypatch.setattr(managed_progress, "monotonic", lambda: now)
    with command_progress(), phase("update"), phase("tasks", 4):
        with phase("download"):
            now = 60.0
        restored = terminal.getvalue().split("\r")[-1]
    assert "tasks (60.0s)" in restored
    assert "0/4" in restored


@pytest.mark.parametrize("interactive", [False, True])
def test_command_leaves_counted_totals_on_stdout(monkeypatch: pytest.MonkeyPatch, *, interactive: bool) -> None:
    stream = io.StringIO()
    monkeypatch.setattr(stream, "isatty", lambda: interactive)
    monkeypatch.setattr(sys, "stdout", stream)
    with command_progress(), phase("update"), phase("tasks", 2) as advance:
        advance()
        advance()
    assert re.search(r"^tasks · 2/2 · finished \(\d+\.\ds\)$", stream.getvalue().replace("\r", "\n"), re.MULTILINE)


def test_default_python_progress_counts_completed_items(capsys: pytest.CaptureFixture[str]) -> None:
    with phase("tasks", 2) as advance:
        advance()
        advance()
    out, err = capsys.readouterr()
    assert out == ""
    assert "tasks · 0/2 · started" in err
    assert "tasks · 2/2 · finished" in err


def test_redirected_command_output_keeps_the_start_held_waits_and_counted_totals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waited = threading.Event()

    class Captured(io.StringIO):
        @override
        def write(self, text: str) -> int:
            written = super().write(text)
            if self.getvalue().count("download · waiting") >= 2:
                waited.set()
            return written

    stream = Captured()
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setattr(progress, "monotonic", count(0, 10).__next__)
    with observe_progress(interval=0.01), command_progress(), phase("get"), phase("files", 2) as advance:
        advance()
        with phase("download"):
            assert waited.wait(3)
        advance()
    lines = stream.getvalue().splitlines()
    assert _TIMER.sub("(Ns)", lines[0]) == "get · started (Ns)"
    assert _TIMER.sub("(Ns)", lines[-1]) == "files · 2/2 · finished (Ns)"
    waits = lines[1:-1]
    assert {_TIMER.sub("(Ns)", line) for line in waits} == {"download · waiting (Ns)"}
    assert len(set(waits)) >= 2
