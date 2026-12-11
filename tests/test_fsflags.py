"""Every descriptor the package opens is binary, so a record's bytes never change."""

import os

from agent_wake import _fsflags


def test_given_a_platform_with_o_binary_when_flags_are_built_then_it_is_added(
    monkeypatch,
):
    monkeypatch.setattr(os, "O_BINARY", 0x8000, raising=False)

    assert _fsflags.binary(os.O_RDONLY) == os.O_RDONLY | 0x8000


def test_given_a_platform_without_o_binary_when_flags_are_built_then_they_are_unchanged(
    monkeypatch,
):
    monkeypatch.delattr(os, "O_BINARY", raising=False)

    assert _fsflags.binary(os.O_RDONLY | os.O_CREAT) == os.O_RDONLY | os.O_CREAT


def test_given_a_file_when_opened_and_written_then_its_bytes_are_exact(tmp_path):
    path = tmp_path / "record"
    fd = _fsflags.open_fd(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        os.write(fd, b"{}\n\x1a\r\n")
    finally:
        os.close(fd)
    fd = _fsflags.open_fd(path, os.O_RDONLY)
    try:
        assert os.read(fd, 64) == b"{}\n\x1a\r\n"
    finally:
        os.close(fd)
