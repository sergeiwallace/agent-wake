"""Linux watches share one inotify instance, and each watch keeps its own readiness.

An instance per watched path once exhausted ``fs.inotify.max_user_instances`` (1024) on a
busy host: 817 of 912 belonged to one notifier process.
"""

import subprocess
import sys

import pytest

from agent_wake.sources.watch import native_watch
from agent_wake.waiting import wait_readable

pytestmark = pytest.mark.skipif(
    sys.platform != "linux", reason="inotify instances are a Linux kernel resource"
)


def test_given_two_watchers_on_one_directory_when_one_closes_then_the_other_still_wakes(
    tmp_path,
):
    entries = native_watch(tmp_path, entry_changes=True)
    completions = native_watch(tmp_path)
    try:
        (tmp_path / "new").mkdir()
        assert wait_readable(entries.readable_handles(), 2)
        assert entries.drain() == {"new"}
        assert not wait_readable(completions.readable_handles(), 0.2)
        (tmp_path / "record").write_text("1")
        assert wait_readable(completions.readable_handles(), 2)
        assert completions.drain() == {"record"}
        entries.close()
        entries = None
        (tmp_path / "second").write_text("2")
        assert wait_readable(completions.readable_handles(), 2)
        assert completions.drain() == {"second"}
    finally:
        completions.close()
        if entries is not None:
            entries.close()


FORK_PAYLOAD = """
import os, sys
from pathlib import Path
from agent_wake.waiting import wait_readable
from agent_wake.sources.watch import native_watch

root = Path(sys.argv[1])
parent = native_watch(root / "parent")
pid = os.fork()
if pid == 0:
    child = native_watch(root / "child")
    (root / "child" / "record").write_text("1")
    ready = wait_readable(child.readable_handles(), 5)
    os._exit(0 if ready and child.drain() == {"record"} else 3)
_, status = os.waitpid(pid, 0)
(root / "parent" / "after-fork").write_text("1")
ready = wait_readable(parent.readable_handles(), 5)
print(os.waitstatus_to_exitcode(status), sorted(parent.drain()) if ready else "not-ready")
"""


def test_given_a_live_shared_instance_when_the_process_forks_then_both_sides_still_wake(
    tmp_path,
):
    (tmp_path / "parent").mkdir()
    (tmp_path / "child").mkdir()
    result = subprocess.run(
        [sys.executable, "-c", FORK_PAYLOAD, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "0 ['after-fork']"


def test_given_a_kernel_queue_overflow_when_drained_then_the_whole_directory_is_read(
    tmp_path,
):
    from agent_wake.sources.watch import IN_Q_OVERFLOW, IntakeSource

    source = IntakeSource(tmp_path)
    source.open()
    try:
        hub = source.watch.hub
        with hub.lock:
            (tmp_path / "missed.event").write_bytes(b"1 poke sid session-a 1\n")
            hub._read()
            touched = hub._route(-1, IN_Q_OVERFLOW, b"")
        assert source.watch in touched
        events = source.drain()
        assert [event.target.value for event in events] == ["session-a"]
    finally:
        source.close()
