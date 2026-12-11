"""The Windows wait over process sentinels and pipes keeps ``wait_readable``'s contract.

Function-level by the value gate: Winsock select cannot wait on a process handle or a named
pipe, so on Windows the dispatcher waits through ``wait_handles`` whenever a rung child is
live. The entry point cannot be driven off Windows; this pins the contract it must keep with
``wait_readable`` (ready entries in input order, duplicates included, unready ones left out),
on the handle kinds the bridge hands it: an int handle and a multiprocessing pipe.
"""

from __future__ import annotations

import contextlib
import multiprocessing
import os
import subprocess
import sys

from agent_wake.waiting import wait_handles


@contextlib.contextmanager
def ready_int_handle():
    """A ready int handle: an exited child's process handle on Windows, else a pipe fd.

    On Windows an int is a Win32 handle, so a C runtime descriptor from ``os.pipe`` is a
    number that names some unrelated handle, or none.
    """
    if os.name == "nt":
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        try:
            yield int(child._handle)
        finally:
            child.__exit__(None, None, None)
        return
    read_fd, write_fd = os.pipe()
    try:
        os.write(write_fd, b"1")
        yield read_fd
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_ready_handles_come_back_in_input_order_with_duplicates_and_unready_ones_are_left_out():
    quiet_reader, quiet_writer = multiprocessing.Pipe(duplex=False)
    ready_reader, ready_writer = multiprocessing.Pipe(duplex=False)
    try:
        ready_writer.send(True)
        with ready_int_handle() as ready:
            handles = [quiet_reader, ready, ready_reader, ready]
            assert wait_handles(handles, 5) == [ready, ready_reader, ready]
    finally:
        for end in (quiet_reader, quiet_writer, ready_reader, ready_writer):
            end.close()


def test_nothing_ready_returns_nothing_after_the_timeout():
    reader, writer = multiprocessing.Pipe(duplex=False)
    try:
        assert wait_handles([reader], 0.05) == []
    finally:
        reader.close()
        writer.close()
