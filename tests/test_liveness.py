"""A pid liveness probe never signals the pid, on any OS.

``os.kill(pid, 0)`` is not a probe on Windows: signal 0 is ``CTRL_C_EVENT`` and any other
number calls ``TerminateProcess``. The helper asks ``OpenProcess`` on Windows and keeps
``os.kill(pid, 0)`` on POSIX.

No real process is signalled here: Windows is a monkeypatched ``sys.platform`` plus a fake
kernel32 behind the helper's ``_windows_kernel32`` seam, and POSIX reads this test's own pid
and a child it started and reaped.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from agent_wake import liveness

BOGUS_PID = 2**22 + 12345


class FakeKernel32:
    """The ``_Kernel32`` seam with one scripted answer."""

    def __init__(self, open_result: tuple[object | None, int], exit_code: int | None):
        self.open_result = open_result
        self.code = exit_code
        self.closed: list[object] = []

    def open_process(self, _pid: int) -> tuple[object | None, int]:
        return self.open_result

    def exit_code(self, _handle: object) -> int | None:
        return self.code

    def close(self, handle: object) -> None:
        self.closed.append(handle)


WINDOWS_ANSWERS = [
    pytest.param(("h", 0), 259, "alive", id="running"),
    pytest.param(("h", 0), 0, "gone", id="exited-but-handle-held"),
    pytest.param((None, 87), None, "gone", id="no-such-pid"),
    pytest.param((None, 5), None, "denied", id="access-denied"),
    pytest.param((None, 6), None, "unknown", id="other-open-error"),
    pytest.param(("h", 0), None, "unknown", id="exit-code-unreadable"),
]


def _refuse_kill(*_args: object) -> None:
    raise AssertionError("os.kill was called as a liveness probe on Windows")


@pytest.fixture
def on_windows(monkeypatch: pytest.MonkeyPatch):
    """Windows as the helper sees it, with ``os.kill`` refusing to be called at all."""

    def install(kernel32: FakeKernel32) -> None:
        monkeypatch.setattr(liveness, "_windows_kernel32", lambda: kernel32)
        monkeypatch.setattr(sys, "platform", "win32")
        monkeypatch.setattr(os, "kill", _refuse_kill)

    return install


@pytest.mark.parametrize(("open_result", "exit_code", "expected"), WINDOWS_ANSWERS)
def test_given_windows_when_a_pid_is_probed_then_os_kill_is_never_called(
    on_windows, open_result, exit_code, expected: str
) -> None:
    kernel32 = FakeKernel32(open_result, exit_code)
    on_windows(kernel32)

    assert liveness.pid_state(4242) == expected
    assert kernel32.closed == ([] if open_result[0] is None else [open_result[0]])


def test_given_windows_when_the_pid_is_outside_the_dword_range_then_overflow_is_raised(
    on_windows,
) -> None:
    on_windows(FakeKernel32(("h", 0), 259))

    with pytest.raises(OverflowError):
        liveness.pid_state(2**32)


def test_given_posix_when_this_process_and_a_reaped_child_are_probed_then_alive_and_gone() -> (
    None
):
    if sys.platform == "win32":
        pytest.skip("POSIX semantics")
    with subprocess.Popen([sys.executable, "-c", "pass"]) as proc:
        reaped = proc.pid

    assert liveness.pid_state(os.getpid()) == "alive"
    assert liveness.pid_state(reaped) == "gone"
    assert liveness.pid_state(BOGUS_PID) == "gone"


def test_given_posix_eperm_when_probed_then_denied_reads_alive_by_default_and_gone_on_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX semantics")

    def eperm(_pid: int, _signal: int) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "kill", eperm)

    assert liveness.pid_state(4242) == "denied"
    assert liveness.pid_alive(4242) is True
    assert liveness.pid_alive(4242, denied=False) is False


@pytest.mark.skipif(sys.platform != "win32", reason="the real OpenProcess path")
def test_given_windows_when_this_process_and_a_reaped_child_are_probed_then_alive_and_gone() -> (
    None
):
    with subprocess.Popen([sys.executable, "-c", "pass"]) as proc:
        reaped = proc.pid

    assert liveness.pid_state(os.getpid()) == "alive"
    assert liveness.pid_state(reaped) == "gone"
