"""Exercise wake readiness against real kernel descriptors."""

from contextlib import ExitStack
import errno
import os
import socket
import time

import pytest

from agent_wake.waiting import wait_readable


@pytest.fixture
def high_pipe():
    resource = pytest.importorskip(
        "resource", reason="requires POSIX descriptor limits"
    )
    limit = resource.RLIMIT_NOFILE
    original = resource.getrlimit(limit)
    ceiling = 1024
    # Leave room for both pipe ends, the receipt/files and the kernel selector.
    required = ceiling + 8
    with ExitStack() as cleanup:
        if original[0] != resource.RLIM_INFINITY and original[0] < required:
            try:
                resource.setrlimit(limit, (required, original[1]))
            except (OSError, ValueError) as exc:
                pytest.skip(f"cannot raise RLIMIT_NOFILE to {required}: {exc}")
            cleanup.callback(resource.setrlimit, limit, original)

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
            readers.append(reader)

        yield readers[0], reader, writer


def test_wait_readable_above_select_ceiling(high_pipe):
    idle_reader, reader, writer = high_pipe
    os.write(writer, b"ready")
    assert wait_readable((idle_reader, reader), 0) == [reader]
    assert os.read(reader, 5) == b"ready"
    assert wait_readable((reader,), 0) == []


@pytest.mark.skipif(
    os.name == "nt",
    reason="on Windows an int handle is a process handle, waited through wait_handles",
)
def test_wait_returns_original_handles_in_input_order_with_duplicates():
    first, first_peer = socket.socketpair()
    with first, first_peer:
        second, second_peer = socket.socketpair()
        with second, second_peer:
            first_peer.sendall(b"first")
            second_peer.sendall(b"second")
            assert wait_readable((second, first.fileno(), first, second), None) == [
                second,
                first.fileno(),
                first,
                second,
            ]


def test_wait_on_no_handles_honors_timeout():
    timeout = 0.02
    # Windows timers can return early: a 20 ms wait measured 19.58 ms on py3.15.
    early = 0.002 if os.name == "nt" else 0.0
    # perf_counter: before 3.13, monotonic() on Windows ticks in about 15.6 ms steps.
    started = time.perf_counter()
    assert wait_readable([], timeout) == []
    assert time.perf_counter() - started >= timeout - early


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX pipe descriptors")
def test_wait_on_a_closed_descriptor_raises_bad_fd():
    reader, writer = os.pipe()
    os.close(reader)
    try:
        with pytest.raises(OSError) as exc:
            wait_readable((reader,), 0)
        assert exc.value.errno == errno.EBADF
    finally:
        os.close(writer)


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX file descriptors")
def test_wait_accepts_regular_file_and_directory(tmp_path, high_pipe):
    idle_reader, reader, writer = high_pipe
    file = tmp_path / "empty"
    file.touch()
    with file.open("rb") as stream, ExitStack() as cleanup:
        directory_fd = os.open(tmp_path, os.O_RDONLY)
        cleanup.callback(os.close, directory_fd)
        os.write(writer, b"ready")
        assert wait_readable((stream, idle_reader, reader, directory_fd), 0) == [
            stream,
            reader,
            directory_fd,
        ]
