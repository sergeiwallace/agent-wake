"""The Windows wait over process sentinels and pipes keeps ``wait_readable``'s contract.

Function-level by the value gate: Winsock select cannot wait on a process handle or a named
pipe, so on Windows the dispatcher waits through ``wait_handles`` whenever a rung child is
live. The entry point cannot be driven off Windows; this pins the contract it must keep with
``wait_readable`` (ready entries in input order, duplicates included, unready ones left out),
on the handle kinds the bridge hands it: an int handle and a multiprocessing pipe.
"""

from __future__ import annotations

import multiprocessing
import os

from agent_wake.waiting import wait_handles


def test_ready_handles_come_back_in_input_order_with_duplicates_and_unready_ones_are_left_out():
    quiet_reader, quiet_writer = multiprocessing.Pipe(duplex=False)
    ready_reader, ready_writer = multiprocessing.Pipe(duplex=False)
    read_fd, write_fd = os.pipe()
    try:
        ready_writer.send(True)
        os.write(write_fd, b"1")

        handles = [quiet_reader, read_fd, ready_reader, read_fd]
        assert wait_handles(handles, 5) == [read_fd, ready_reader, read_fd]
    finally:
        for end in (quiet_reader, quiet_writer, ready_reader, ready_writer):
            end.close()
        os.close(read_fd)
        os.close(write_fd)


def test_nothing_ready_returns_nothing_after_the_timeout():
    reader, writer = multiprocessing.Pipe(duplex=False)
    try:
        assert wait_handles([reader], 0.05) == []
    finally:
        reader.close()
        writer.close()
