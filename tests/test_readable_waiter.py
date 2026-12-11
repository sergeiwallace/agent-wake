"""Persistent selector readiness, lifecycle, edge cases and cost budget."""

import contextlib
from contextlib import ExitStack
import errno
import os
import select
import selectors
import socket
import statistics
import threading
import time

import pytest

from agent_wake.waiting import ReadableWaiter, WatchFd


class CountingSelector:
    """Wrap a real DefaultSelector while counting lifecycle and ctl operations."""

    def __init__(self, stats, inner_factory=selectors.DefaultSelector):
        self._inner = inner_factory()
        self._stats = stats
        self._stats["created"] += 1

    def fileno(self):
        return self._inner.fileno()

    def register(self, fileobj, events, data=None):
        self._stats["register"] += 1
        return self._inner.register(fileobj, events, data)

    def unregister(self, fileobj):
        self._stats["unregister"] += 1
        return self._inner.unregister(fileobj)

    def select(self, timeout=None):
        self._stats["select"] += 1
        self._stats["timeouts"].append(timeout)
        return self._inner.select(timeout)

    def close(self):
        self._stats["closed"] += 1
        return self._inner.close()


def _make_counting_waiter(inner_factory=selectors.DefaultSelector):
    stats = {
        "created": 0,
        "register": 0,
        "unregister": 0,
        "select": 0,
        "closed": 0,
        "timeouts": [],
    }
    waiter = ReadableWaiter(
        selector_factory=lambda: CountingSelector(stats, inner_factory)
    )
    return waiter, stats


def _ensure_nofile(cleanup, required):
    resource = pytest.importorskip(
        "resource", reason="requires POSIX descriptor limits"
    )
    limit = resource.RLIMIT_NOFILE
    original = resource.getrlimit(limit)
    if original[0] != resource.RLIM_INFINITY and original[0] < required:
        try:
            resource.setrlimit(limit, (required, original[1]))
        except (OSError, ValueError) as exc:
            pytest.skip(f"cannot raise RLIMIT_NOFILE to {required}: {exc}")
        cleanup.callback(resource.setrlimit, limit, original)


def _open_idle_watches(cleanup, count):
    if hasattr(os, "eventfd"):
        watches = []
        for _ in range(count):
            fd = os.eventfd(0, os.EFD_NONBLOCK | os.EFD_CLOEXEC)
            cleanup.callback(os.close, fd)
            watches.append(WatchFd(fd))
        return watches, lambda fd: os.eventfd_write(fd, 1), os.eventfd_read

    writers = {}
    watches = []
    for _ in range(count):
        reader, writer = os.pipe()
        cleanup.callback(os.close, reader)
        cleanup.callback(os.close, writer)
        token = WatchFd(reader)
        writers[token] = writer
        watches.append(token)
    return (
        watches,
        lambda fd: os.write(writers[fd], b"1"),
        lambda fd: os.read(fd, 1),
    )


def _interleaved_us_per_call(first_fn, second_fn, *, rounds=9, iterations=120):
    first_samples = []
    second_samples = []
    for _ in range(rounds):
        started = time.perf_counter()
        for _ in range(iterations):
            first_fn()
        first_samples.append((time.perf_counter() - started) / iterations * 1e6)
        started = time.perf_counter()
        for _ in range(iterations):
            second_fn()
        second_samples.append((time.perf_counter() - started) / iterations * 1e6)
    return statistics.median(first_samples), statistics.median(second_samples)


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX descriptor watches")
def test_persistent_waiter_reuses_selector_and_meets_5x_select_budget():
    # Without eventfd each watch is a pipe, two descriptors, and the select() baseline
    # cannot take a descriptor at or above FD_SETSIZE (1024).
    watch_count = 565 if hasattr(os, "eventfd") else 480
    with ExitStack() as cleanup:
        _ensure_nofile(cleanup, watch_count * 2 + 64)
        watches, signal_watch, drain_watch = _open_idle_watches(cleanup, watch_count)

        steady_waits = 20
        waiter, stats = _make_counting_waiter()
        cleanup.enter_context(waiter)
        for _ in range(steady_waits):
            assert waiter.wait_readable(watches, 0) == []

        assert stats["created"] == 1
        assert stats["register"] == watch_count
        assert stats["unregister"] == 0
        assert stats["select"] == steady_waits

        target = watches[-1]
        signal_watch(target)
        assert waiter.wait_readable(watches, 0) == [target]
        drain_watch(target)
        assert waiter.wait_readable(watches, 0) == []

        with ReadableWaiter() as benchmark_waiter:
            assert benchmark_waiter.wait_readable(watches, 0) == []
            select_us, persistent_us = _interleaved_us_per_call(
                lambda: select.select(watches, [], [], 0),
                lambda: benchmark_waiter.wait_readable(watches, 0),
            )
        assert persistent_us <= select_us * 5.0, (
            f"persistent wait {persistent_us:.2f} us exceeded 5x select {select_us:.2f} us"
        )


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX descriptor limits")
def test_persistent_waiter_above_select_ceiling():
    ceiling = 1024
    with ExitStack() as cleanup:
        _ensure_nofile(cleanup, ceiling + 16)
        readers = []
        while not readers or readers[-1] <= ceiling:
            try:
                reader, writer = os.pipe()
            except OSError as exc:
                if exc.errno in (errno.EMFILE, errno.ENFILE):
                    pytest.skip(f"cannot open a pipe above fd {ceiling}: {exc}")
                raise
            cleanup.callback(os.close, reader)
            cleanup.callback(os.close, writer)
            readers.append(WatchFd(reader))

        idle_reader, high_reader = readers[0], readers[-1]
        with ReadableWaiter() as waiter:
            assert waiter.wait_readable((idle_reader, high_reader), 0) == []
            os.write(writer, b"ready")
            assert waiter.wait_readable((idle_reader, high_reader), 0) == [high_reader]
            assert os.read(high_reader, 5) == b"ready"
            assert waiter.wait_readable((idle_reader, high_reader), 0) == []


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX pipes")
def test_persistent_waiter_dynamic_add_and_remove_diffs_only_changes():
    with ExitStack() as cleanup:
        pipes = []
        for _ in range(3):
            reader, writer = os.pipe()
            cleanup.callback(os.close, reader)
            cleanup.callback(os.close, writer)
            pipes.append((WatchFd(reader), writer))
        (r0, w0), (r1, w1), (r2, w2) = pipes

        waiter, stats = _make_counting_waiter()
        cleanup.enter_context(waiter)

        assert waiter.wait_readable((r0, r1), 0) == []
        assert (stats["register"], stats["unregister"]) == (2, 0)

        assert waiter.wait_readable((r0, r1), 0) == []
        assert (stats["register"], stats["unregister"]) == (2, 0)

        assert waiter.wait_readable((r0, r1, r2), 0) == []
        assert (stats["register"], stats["unregister"]) == (3, 0)

        os.write(w2, b"2")
        assert waiter.wait_readable((r0, r1, r2), 0) == [r2]
        assert os.read(r2, 1) == b"2"

        os.write(w1, b"1")
        assert waiter.wait_readable((r0, r2), 0) == []
        assert (stats["register"], stats["unregister"]) == (3, 1)

        os.write(w0, b"0")
        assert waiter.wait_readable((r0, r2), 0) == [r0]
        assert os.read(r0, 1) == b"0"
        assert os.read(r1, 1) == b"1"


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX pipes")
def test_persistent_waiter_handles_mid_wait_closed_descriptor():
    r1, w1 = os.pipe()
    r2, w2 = os.pipe()
    closed_r1 = False
    try:
        with ReadableWaiter() as waiter:
            assert waiter.wait_readable((r1, r2), 0) == []
            result = []
            errors = []
            started = threading.Event()

            def block():
                started.set()
                try:
                    result.extend(waiter.wait_readable((r1, r2), 5.0))
                except BaseException as exc:
                    errors.append(exc)

            worker = threading.Thread(target=block)
            worker.start()
            assert started.wait(5.0)
            os.close(r1)
            closed_r1 = True
            os.write(w2, b"wake")
            worker.join(timeout=5.0)
            assert not worker.is_alive()
            assert not errors
            assert result == [r2]
            assert os.read(r2, 4) == b"wake"

            assert waiter.wait_readable((r2,), 0) == []
            os.write(w2, b"next")
            assert waiter.wait_readable((r2,), 0) == [r2]
            assert os.read(r2, 4) == b"next"
    finally:
        if not closed_r1:
            os.close(r1)
        os.close(w1)
        os.close(r2)
        os.close(w2)


def test_persistent_waiter_handles_closed_object_handle_before_wait(tmp_path):
    s1, p1 = socket.socketpair()
    s2, p2 = socket.socketpair()
    stream_path = tmp_path / "closed.txt"
    stream_path.write_text("data")
    stream = stream_path.open("rb")
    try:
        with ReadableWaiter() as waiter:
            assert waiter.wait_readable((s1, s2), 0) == []
            s1.close()
            stream.close()
            p2.sendall(b"ok")
            assert waiter.wait_readable((s1, stream, s2), 0) == [s2]
            assert s2.recv(2) == b"ok"
            assert waiter.wait_readable((s2,), 0) == []
    finally:
        for handle in (s1, p1, s2, p2, stream):
            with contextlib.suppress(OSError):
                handle.close()


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX pipes")
def test_persistent_waiter_recovers_from_select_ebadf_on_closed_fd():
    r1, w1 = os.pipe()
    r2, w2 = os.pipe()
    closed_r1 = False
    try:
        with ReadableWaiter(selector_factory=selectors.SelectSelector) as waiter:
            assert waiter.wait_readable((r1, r2), 0) == []
            os.close(r1)
            closed_r1 = True
            os.write(w2, b"live")
            assert waiter.wait_readable((r1, r2), 0) == [r2]
            assert os.read(r2, 4) == b"live"
            assert waiter.wait_readable((r2,), 0) == []
    finally:
        if not closed_r1:
            os.close(r1)
        os.close(w1)
        os.close(r2)
        os.close(w2)


def test_persistent_waiter_handles_socket_fd_reuse():
    s1, p1 = socket.socketpair()
    s2 = p2 = None
    try:
        with ReadableWaiter() as waiter:
            old_fd = s1.fileno()
            assert waiter.wait_readable((s1,), 0) == []
            s1.close()
            p1.close()
            s2, p2 = socket.socketpair()
            if os.name == "nt" and s2.fileno() != old_fd:
                pytest.skip("Windows did not reuse the closed socket's handle number")
            assert s2.fileno() == old_fd
            p2.sendall(b"reused")
            assert waiter.wait_readable((s2,), 0) == [s2]
            assert s2.recv(6) == b"reused"
    finally:
        for handle in (s1, p1, s2, p2):
            if handle is not None:
                with contextlib.suppress(OSError):
                    handle.close()


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX pipes and dup2")
def test_persistent_waiter_handles_watch_fd_and_raw_fd_reuse():
    with ExitStack() as cleanup:
        r1, w1 = os.pipe()
        h1 = WatchFd(r1)
        with ReadableWaiter() as waiter:
            assert waiter.wait_readable((h1,), 0) == []
            os.close(r1)
            os.close(w1)

            raw_r2, w2 = os.pipe()
            cleanup.callback(os.close, w2)
            if raw_r2 != r1:
                os.dup2(raw_r2, r1)
                os.close(raw_r2)
                raw_r2 = r1
            cleanup.callback(os.close, raw_r2)

            h2 = WatchFd(raw_r2)
            assert int(h2) == int(h1)
            assert h2 is not h1
            os.write(w2, b"x")
            assert waiter.wait_readable((h2,), 0) == [h2]
            assert os.read(h2, 1) == b"x"

            waiter.discard(h2)
            os.write(w2, b"y")
            assert waiter.wait_readable((int(h2),), 0) == [int(h2)]
            assert os.read(h2, 1) == b"y"


@pytest.mark.skipif(
    os.name == "nt",
    reason="on Windows an int handle is a process handle, waited through wait_handles",
)
def test_persistent_waiter_preserves_order_duplicates_empty_and_regular_files(tmp_path):
    first, first_peer = socket.socketpair()
    second, second_peer = socket.socketpair()
    try:
        waiter, stats = _make_counting_waiter()
        with waiter:
            with pytest.raises(ValueError, match="non-negative"):
                waiter.wait_readable((first,), -0.1)

            first_peer.sendall(b"a")
            assert waiter.wait_readable((second, first.fileno(), first, second), 0) == [
                first.fileno(),
                first,
            ]

            second_peer.sendall(b"b")
            assert waiter.wait_readable(
                (second, first.fileno(), first, second), None
            ) == [second, first.fileno(), first, second]

            empty_timeout = 0.02
            expected_unregisters = 2
            assert waiter.wait_readable([], empty_timeout) == []
            assert stats["unregister"] == expected_unregisters
            if os.name != "nt":
                assert stats["timeouts"][-1] == empty_timeout

            if os.name != "nt":
                regular = tmp_path / "empty"
                regular.touch()
                with regular.open("rb") as stream:
                    directory_fd = os.open(tmp_path, os.O_RDONLY)
                    try:
                        assert waiter.wait_readable(
                            (stream, second, directory_fd), 0
                        ) == [stream, second, directory_fd]
                    finally:
                        os.close(directory_fd)
    finally:
        for handle in (first, first_peer, second, second_peer):
            handle.close()
