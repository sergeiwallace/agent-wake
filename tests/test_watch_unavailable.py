"""A watch backend that cannot start raises ``WatchUnavailable``; it never returns a dead watch."""

import errno
import sys

import pytest

from agent_wake.sources import watch
from agent_wake.sources.watch import IntakeSource, WatchUnavailable, native_watch


@pytest.mark.parametrize("platform", ["sunos5", "aix", "unavailable"])
def test_given_a_platform_with_no_backend_when_a_watch_is_asked_for_then_unsupported_is_raised(
    tmp_path, platform
):
    with pytest.raises(WatchUnavailable) as raised:
        native_watch(tmp_path, platform=platform)

    assert raised.value.reason == "unsupported-platform"
    assert raised.value.detail == {
        "reason": "unsupported-platform",
        "errno": None,
        "operation": None,
    }


def test_given_macos_without_kqueue_when_a_watch_is_asked_for_then_unsupported_is_raised(
    tmp_path, monkeypatch
):
    monkeypatch.delattr(watch.select, "kqueue", raising=False)

    with pytest.raises(WatchUnavailable, match="unsupported-platform"):
        native_watch(tmp_path, platform="darwin")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="inotify")
def test_given_inotify_init_fails_when_a_watch_is_opened_then_the_errno_is_named(
    tmp_path, monkeypatch
):
    class NoInotify:
        def inotify_init1(self, _flags):
            return -1

    monkeypatch.setattr(watch.ctypes, "CDLL", lambda *_a, **_k: NoInotify())
    monkeypatch.setattr(watch.ctypes, "get_errno", lambda: errno.EMFILE)
    monkeypatch.setattr(watch.InotifyHub, "_current", None)

    with pytest.raises(WatchUnavailable) as raised:
        native_watch(tmp_path)

    assert raised.value.detail == {
        "reason": "inotify-unavailable:EMFILE",
        "errno": "EMFILE",
        "operation": "inotify_init1",
    }
    assert raised.value.errno == errno.EMFILE


def test_given_no_backend_when_an_intake_source_opens_then_the_error_reaches_the_caller(
    tmp_path,
):
    def unavailable(path):
        return native_watch(path, platform="unavailable")

    source = IntakeSource(tmp_path / "intake", watch_factory=unavailable)

    with pytest.raises(WatchUnavailable, match="unsupported-platform"):
        source.open()

    assert source.watch is None


@pytest.mark.skipif(
    not (sys.platform.startswith("linux") or sys.platform in {"darwin", "win32"}),
    reason="a platform with a native backend",
)
def test_given_this_platform_when_a_watch_opens_then_a_write_wakes_it(tmp_path):
    from agent_wake.waiting import wait_readable

    source = IntakeSource(tmp_path)
    source.open()
    try:
        (tmp_path / "one.event").write_bytes(b"1 poke sid session-a 123\n")
        assert wait_readable(source.readable_handles(), 5)
        events = source.drain()
        assert [event.target.value for event in events] == ["session-a"]
    finally:
        source.close()
