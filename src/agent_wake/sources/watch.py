"""Durable local queue backed by OS notifications, with no sampling fallback.

Linux uses close-write/moved-to inotify, macOS vnode kqueue, Windows overlapped
ReadDirectoryChangesW. Producers close complete newline-terminated records, or
rename a completed staging file. No content or arbitrary paths enter an Event.
"""

import ctypes
import errno
import json
import math
import os
from pathlib import Path
import re
import select
import socket
import stat
import sys
import threading
import time
import uuid

from .. import _fsflags as fsflags
from ..events import Event, LIFECYCLE_INPUT_KINDS, digest, sync_directory
from ..source import EventSource
from ..targets import MachineTarget, SessionTarget, safe_identity
from ..waiting import WatchFd

LINE = re.compile(
    rb"1 ([A-Za-z0-9_-]+) ([A-Za-z0-9_-]+) ([A-Za-z0-9_-]+) ([0-9]+)(?: ([A-Za-z0-9_=,:-]+))?\n\Z"
)
MAX_RECORD_BYTES = 512
MAX_POKE_BATCH_BYTES = 1024 * 1024
POKE_BATCH_SUFFIX = ".poke-batch"
CLAIM_PREFIX = ".claimed-"
#: An incomplete record left unchanged this long is abandoned: its hook is killed after
#: 5 s, and a hook that died between creating and writing it (a full disk, a kill) left
#: an empty file that held lifecycle recovery for ever.
ABANDONED_INTAKE_S = 60
ABANDON_CHECK = "intake-abandon"
WINNT_FILE_LIST_DIRECTORY = 0x0001


class WatchUnavailable(OSError):
    def __init__(self, reason, *, errno_number=None, operation=None):
        self.reason = reason
        self.errno_name = errno.errorcode.get(errno_number)
        self.operation = operation
        self.detail = {
            "reason": reason + (":" + self.errno_name if self.errno_name else ""),
            "errno": self.errno_name,
            "operation": operation,
        }
        if errno_number is None:
            super().__init__(reason)
        else:
            super().__init__(errno_number, reason)


IN_CLOSE_WRITE, IN_MOVED_TO, IN_MOVED_FROM = 0x8, 0x80, 0x40
IN_CREATE, IN_DELETE, IN_DELETE_SELF, IN_MOVE_SELF = 0x100, 0x200, 0x400, 0x800
IN_UNMOUNT, IN_Q_OVERFLOW, IN_IGNORED, IN_MASK_ADD = 0x2000, 0x4000, 0x8000, 0x20000000
IN_INVALIDATED = IN_DELETE_SELF | IN_MOVE_SELF | IN_IGNORED
IN_ALWAYS = IN_UNMOUNT | IN_Q_OVERFLOW | IN_IGNORED


class InotifyHub:
    """One inotify instance per process carries every watch.

    An instance per watch exhausted fs.inotify.max_user_instances on a busy host. The
    shared descriptor is demultiplexed by watch descriptor into per-watch eventfds,
    so each watch keeps its own readiness. A thread blocks on the kernel descriptor
    to raise that readiness; a caller about to wait or drain reads the queue itself
    first, so readiness never lags the kernel queue at the moment it is asked.

    Interface: callers build watches with ``native_watch``/``InotifyWatch`` and never
    touch the hub. A watch's one readable handle is its eventfd, a plain descriptor
    that any selector or event loop reader can wait on. ``shared()`` is the only
    constructor; ``add``, ``remove`` and ``pump`` exist for ``InotifyWatch``.
    """

    _current = None
    _lock = threading.Lock()

    def __init__(self):
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd < 0:
            raise WatchUnavailable(
                "inotify-unavailable",
                errno_number=ctypes.get_errno(),
                operation="inotify_init1",
            )
        self.pid = os.getpid()
        self.lock = threading.Lock()
        self.watchers = {}
        self.failed = False
        self.thread = threading.Thread(
            target=self._observe, name="inotify-hub", daemon=True
        )
        self.thread.start()

    @classmethod
    def shared(cls):
        with cls._lock:
            # A failed hub stays failed for its own watches, which are already
            # invalidated; a later watch gets a fresh instance.
            if cls._current is None or cls._current.failed:
                cls._current = cls()
            return cls._current

    @classmethod
    def _after_fork_in_child(cls):
        # The child has no observer thread and may inherit a held lock. Its
        # inherited watches are inert; a watch opened in the child gets a new hub.
        cls._lock = threading.Lock()
        cls._current = None

    def owned(self):
        return self.pid == os.getpid()

    def add(self, watch, path, mask):
        with self.lock:
            if self.failed:
                raise WatchUnavailable("inotify-unavailable")
            wd = self.libc.inotify_add_watch(
                self.fd, os.fsencode(path), mask | IN_MASK_ADD
            )
            if wd < 0:
                raise WatchUnavailable(
                    "inotify-watch-unavailable",
                    errno_number=ctypes.get_errno(),
                    operation="inotify_add_watch",
                )
            self.watchers.setdefault(wd, []).append(watch)
            return wd

    def remove(self, watch):
        if not self.owned():
            return
        with self.lock:
            watchers = self.watchers.get(watch.wd, [])
            if watch in watchers:
                watchers.remove(watch)
                if not watchers:
                    del self.watchers[watch.wd]
                    self.libc.inotify_rm_watch(self.fd, watch.wd)

    def _observe(self):
        from ..waiting import wait_readable

        try:
            while True:
                # An indefinite kernel wait, never a timed sample.
                wait_readable((self.fd,), None)
                self.pump()
        except Exception:
            with self.lock:
                self.failed = True
                for watchers in self.watchers.values():
                    for watch in watchers:
                        watch.invalidate()

    def pump(self):
        """Move every queued notification to its watch; True when one was read."""
        if not self.owned():
            return False
        with self.lock:
            records = self._read()
            touched = set()
            for wd, mask, name in records:
                touched.update(self._route(wd, mask, name))
            for watch in touched:
                watch.signal()
            return bool(records)

    def _read(self):
        import struct

        # A buffer boundary is not a completed collection boundary: a later ready
        # chunk may cancel work from an earlier one. Read through EAGAIN before any
        # watch becomes ready.
        records = []
        while True:
            try:
                raw = os.read(self.fd, 65536)
            except BlockingIOError:
                return records
            offset = 0
            while offset < len(raw):
                wd, mask, _, size = struct.unpack_from("iIII", raw, offset)
                name = raw[offset + 16 : offset + 16 + size].split(b"\0", 1)[0]
                records.append((wd, mask, name))
                offset += 16 + size

    def _route(self, wd, mask, name):
        if mask & IN_Q_OVERFLOW:
            # The kernel dropped events for the whole instance.
            every = [watch for watchers in self.watchers.values() for watch in watchers]
            for watch in every:
                watch.overflow = True
            return every
        accepted = [w for w in self.watchers.get(wd, ()) if w.accept(mask, name)]
        if mask & IN_IGNORED:
            self.watchers.pop(wd, None)
        return accepted


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=InotifyHub._after_fork_in_child)


class InotifyWatch:
    def __init__(self, path, *, entry_changes=False, hub=None):
        # Intake needs completion only. Config watches also follow creation/removal
        # of a previously absent overlay directory, without changing intake semantics.
        # Close-write and moved-to avoid exposing an ordinary partial hook write.
        self.mask = IN_CLOSE_WRITE | IN_MOVED_TO | IN_DELETE_SELF | IN_MOVE_SELF
        if entry_changes:
            self.mask |= IN_CREATE | IN_DELETE | IN_MOVED_FROM
        self.names = set()
        self.overflow = False
        self.invalidated = False
        self.closed = False
        self.event_fd = WatchFd(os.eventfd(0, os.EFD_NONBLOCK | os.EFD_CLOEXEC))
        try:
            self.hub = hub or InotifyHub.shared()
            self.wd = self.hub.add(self, path, self.mask)
        except BaseException:
            os.close(self.event_fd)
            raise

    def accept(self, mask, name):
        """Keep only what this watch asked for; the shared watch may carry more."""
        if not mask & (self.mask | IN_ALWAYS):
            return False
        if mask & IN_INVALIDATED:
            self.invalidated = True
        if name:
            decoded = os.fsdecode(name)
            # Our rename is ownership transfer, not producer completion.
            # An open claimed prefix finishes only on its close-write event.
            if not (mask & IN_MOVED_TO and decoded.startswith(CLAIM_PREFIX)):
                self.names.add(decoded)
        return True

    def invalidate(self):
        self.invalidated = True
        self.signal()

    def signal(self):
        if not self.closed:
            os.eventfd_write(self.event_fd, 1)

    def readable_handles(self):
        self.hub.pump()
        return (self.event_fd,)

    def drain(self):
        # An invalidated watch cannot be replaced with a state-reading retry.
        if not self.hub.owned():
            # Inherited across fork: the parent's observer and lock are not ours.
            raise WatchUnavailable("watch-invalidated")
        self.hub.pump()
        with self.hub.lock:
            names, overflow, invalidated = self.names, self.overflow, self.invalidated
            self.names, self.overflow = set(), False
            try:
                os.eventfd_read(self.event_fd)
            except BlockingIOError:
                pass  # Nothing was signalled since the last drain.
        if invalidated:
            raise WatchUnavailable("watch-invalidated")
        return None if overflow else names

    def close(self):
        if self.closed:
            return
        self.hub.remove(self)
        self.closed = True
        os.close(self.event_fd)


class KqueueWatch:
    def __init__(self, path):
        self.fd = fsflags.open_fd(path, os.O_RDONLY)
        self.files = {}
        try:
            self.queue = select.kqueue()
            self._handle = WatchFd(self.queue.fileno())
            event = select.kevent(
                self.fd,
                filter=select.KQ_FILTER_VNODE,
                flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                fflags=select.KQ_NOTE_WRITE
                | select.KQ_NOTE_RENAME
                | select.KQ_NOTE_DELETE,
            )
            self.queue.control([event], 0)
        except BaseException:
            os.close(self.fd)
            raise

    def readable_handles(self):
        return (self._handle,)

    def drain(self):
        for event in self.queue.control(None, 64, 0):
            if event.ident == self.fd and event.fflags & (
                select.KQ_NOTE_RENAME | select.KQ_NOTE_DELETE
            ):
                raise WatchUnavailable("watch-invalidated")
            if event.fflags & (select.KQ_NOTE_RENAME | select.KQ_NOTE_DELETE):
                for path, fd in list(self.files.items()):
                    if event.ident == fd:
                        self.forget(path)

    def track(self, path):
        if path not in self.files:
            fd = fsflags.open_fd(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                event = select.kevent(
                    fd,
                    filter=select.KQ_FILTER_VNODE,
                    flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                    fflags=select.KQ_NOTE_WRITE
                    | select.KQ_NOTE_RENAME
                    | select.KQ_NOTE_DELETE,
                )
                self.queue.control([event], 0)
            except BaseException:
                os.close(fd)
                raise
            self.files[path] = fd

    def forget(self, path):
        fd = self.files.pop(path, None)
        if fd is not None:
            os.close(fd)

    def close(self):
        self.queue.close()
        for fd in self.files.values():
            os.close(fd)
        self.files.clear()
        os.close(self.fd)


class WindowsWatch:
    """A native overlapped wait bridges Windows HANDLEs to the socket wait set."""

    def __init__(self, path, *, entry_changes=False):
        import win32con
        import win32event
        import win32file
        import pywintypes

        self.api, self.events = win32file, win32event
        self.filter = 0x1 | 0x10 | (0x2 if entry_changes else 0)
        self.handle = win32file.CreateFile(
            str(path),
            WINNT_FILE_LIST_DIRECTORY,
            win32con.FILE_SHARE_READ
            | win32con.FILE_SHARE_WRITE
            | win32con.FILE_SHARE_DELETE,
            None,
            win32con.OPEN_EXISTING,
            win32con.FILE_FLAG_BACKUP_SEMANTICS | win32con.FILE_FLAG_OVERLAPPED,
            None,
        )
        self.stop_handle = win32event.CreateEvent(None, True, False, None)
        self.overlap = pywintypes.OVERLAPPED()
        self.overlap.hEvent = win32event.CreateEvent(None, True, False, None)
        self.buffer = win32file.AllocateReadBuffer(65536)
        self.reader, self.writer = socket.socketpair()
        self.writer.setblocking(False)
        self.error = None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._observe, daemon=True)
        self.thread.start()
        self.ready.wait()
        if self.error:
            self.close()
            raise WatchUnavailable("directory-watch-failed")

    def _signal(self):
        try:
            self.writer.send(b"1")
        except BlockingIOError:
            pass  # A queued notification already makes the socket readable.

    def _observe(self):
        try:
            while True:
                self.events.ResetEvent(self.overlap.hEvent)
                self.api.ReadDirectoryChangesW(
                    self.handle, self.buffer, False, self.filter, self.overlap, None
                )
                self.ready.set()
                result = self.events.WaitForMultipleObjects(
                    (self.stop_handle, self.overlap.hEvent), False, self.events.INFINITE
                )
                if result == self.events.WAIT_OBJECT_0:
                    self.api.CancelIo(self.handle)
                    return
                self.api.GetOverlappedResult(self.handle, self.overlap, True)
                self._signal()
        except Exception as exc:
            self.error = type(exc).__name__
            self.ready.set()
            self._signal()

    def readable_handles(self):
        return (self.reader,)

    def drain(self):
        self.reader.recv(65536)
        if self.error:
            raise WatchUnavailable("directory-watch-failed")

    def close(self):
        self.events.SetEvent(self.stop_handle)
        self.thread.join()
        self.handle.Close()
        self.stop_handle.Close()
        self.overlap.hEvent.Close()
        self.reader.close()
        self.writer.close()


def native_watch(path, *, platform=None, entry_changes=False):
    platform = sys.platform if platform is None else platform
    if platform.startswith("linux"):
        return InotifyWatch(path, entry_changes=entry_changes)
    if platform == "darwin" and hasattr(select, "kqueue"):
        return KqueueWatch(path)
    if platform == "win32":
        return WindowsWatch(path, entry_changes=entry_changes)
    raise WatchUnavailable("unsupported-platform")


def parse_record(raw):
    match = LINE.fullmatch(raw)
    if not match or len(raw) > MAX_RECORD_BYTES:
        raise ValueError("invalid-intake")
    kind, session_id, slug, epoch, args = match.groups()
    safe_identity(slug.decode())
    if not math.isfinite(float(epoch)):
        raise ValueError("invalid-epoch")
    # args are reserved content-free lifecycle metadata for later handlers.
    metadata = (args or b"").decode()
    turn = re.search(r"(?:^|,)turn=([0-9]{1,18})(?:,|$)", metadata)
    sequence = re.search(r"(?:^|,)seq=([0-9]{1,18})(?:,|$)", metadata)
    trigger = re.search(r"(?:^|,)trigger=(auto|manual)(?:,|$)", metadata)
    return Event(
        kind.decode(),
        digest([session_id.decode(), kind.decode(), epoch.decode(), metadata]),
        epoch.decode(),
        SessionTarget(slug.decode(), session_id.decode()),
        requires_action=kind == b"poke",
        observed_at=float(epoch),
        turn_generation=int(turn[1]) if turn else 0,
        lifecycle_sequence=int(sequence[1]) if sequence else 0,
        disposition_hint=trigger[1] if trigger else "",
    )


def parse_poke_batch(raw):
    if len(raw) > MAX_POKE_BATCH_BYTES:
        raise ValueError("oversize-poke-batch")
    record = json.loads(raw)
    if (
        not isinstance(record, dict)
        or record.get("schema") != 1
        or not isinstance(rows := record.get("rows"), list)
        or not rows
        or not all(isinstance(row, str) for row in rows)
    ):
        raise ValueError("invalid-poke-batch")
    events = [parse_record(row.encode()) for row in rows]
    if any(event.source != "poke" for event in events) or len(
        {event.target for event in events}
    ) != len(events):
        raise ValueError("invalid-poke-batch")
    return events


def incomplete_record(raw):
    """Only a potentially valid prefix may await another native write event."""
    patterns = (
        rb"1",
        rb"[A-Za-z0-9_-]+",
        rb"[A-Za-z0-9_-]+",
        rb"[A-Za-z0-9][A-Za-z0-9_-]*",
        rb"[0-9]+",
        rb"[A-Za-z0-9_=,:-]+",
    )
    parts = raw.split(b" ")
    return (
        len(raw) <= MAX_RECORD_BYTES
        and len(parts) <= len(patterns)
        and all(
            re.fullmatch(patterns[index], part)
            or (index == len(parts) - 1 and not part)
            for index, part in enumerate(parts)
        )
    )


class IntakeSource(EventSource):
    def __init__(self, intake_dir: Path, watch_factory=native_watch):
        self.root = Path(intake_dir)
        self.watch_factory = watch_factory
        self.watch = None
        self.pending = {}
        self.batch_pending = {}
        self.incomplete = set()
        # Each incomplete record's bytes and the clock reading when they were first seen.
        self.held = {}
        self.status = "ok"
        self.deadlines, self.clock = None, time.monotonic
        self.abandon_check, self.abandon_generation = None, 0

    @property
    def recovery_complete(self):
        return not self.incomplete

    def recovery_blocks(self, event):
        # Intake carries prompt/compact cancellations. Missing catch-up authority
        # holds dependent lifecycle work, while independent sources still progress.
        return event.source in LIFECYCLE_INPUT_KINDS

    def bind_deadlines(self, deadlines, clock):
        self.deadlines, self.clock = deadlines, clock
        self.abandon_check = None
        # The held records are re-read at catch-up, which arms a fresh check.
        for key, row in list(deadlines.entries.items()):
            if row["event"]["source"] == ABANDON_CHECK:
                deadlines.acknowledge(key)

    def expire(self, event):
        if event.source != ABANDON_CHECK:
            return False
        if self.abandon_check is None or self.abandon_check.identity != event.identity:
            return True
        self.abandon_check = None
        self._abandon_aged()
        return True

    def _hold(self, path, raw):
        """Hold an incomplete record; True once it stayed unchanged past the grace."""
        now = self.clock()
        seen = self.held.get(path)
        if seen is None or seen[0] != raw:
            self.held[path] = (raw, now)
            self._arm_abandon_check()
            return False
        return now - seen[1] >= ABANDONED_INTAKE_S

    def _abandon(self, path):
        self._reject(path)
        self.incomplete.discard(path)
        self.held.pop(path, None)
        self.status = "degraded:abandoned-intake"

    def _abandon_aged(self):
        """Quarantine each held record its producer never finished; a completed one
        arrives through its own native write event."""
        for path in list(self.held):
            if path not in self.incomplete:
                self.held.pop(path)
                continue
            try:
                # Held records are claimed regular files of at most MAX_RECORD_BYTES.
                current = path.read_bytes()[: MAX_RECORD_BYTES + 1]
            except FileNotFoundError:
                self.incomplete.discard(path)
                self.held.pop(path)
                continue
            if self._hold(path, current) and incomplete_record(current):
                try:
                    self._abandon(path)
                except OSError:
                    # Retry after another grace, not on the next pass.
                    self.held[path] = (current, self.clock())
        self._arm_abandon_check()

    def _arm_abandon_check(self):
        if self.deadlines is None or not self.held:
            return
        due = min(since for _raw, since in self.held.values()) + ABANDONED_INTAKE_S
        if self.abandon_check is not None:
            if self.abandon_check.deadline <= due:
                return
            self.deadlines.acknowledge(self.abandon_check.identity)
        self.abandon_generation += 1
        self.abandon_check = Event(
            ABANDON_CHECK,
            "intake",
            str(self.abandon_generation),
            MachineTarget("local"),
            deadline=due,
        )
        self.deadlines.arm(self.abandon_check.identity, due, self.abandon_check)

    def open(self):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.watch = self.watch_factory(self.root)

    def readable_handles(self):
        return self.watch.readable_handles()

    def drain(self):
        names = self.watch.drain()
        if names is None:
            return self.catch_up(None)
        return self._collect([self.root / name for name in sorted(names)])

    def _reject(self, path):
        rejected = self.root / "rejected"
        rejected.mkdir(exist_ok=True, mode=0o700)
        name = (
            path.name.split(".", 2)[2]
            if path.name.startswith(CLAIM_PREFIX)
            else path.name
        )
        destination = rejected / name
        if destination.exists() or destination.is_symlink():
            destination = rejected / f"{path.name}-{digest(str(path.lstat()))}"
        if destination.exists():
            raise OSError("rejection-collision")
        path.rename(destination)
        self._forget(path)
        sync_directory(rejected)
        sync_directory(self.root)
        self.status = "degraded:invalid-intake"

    def _forget(self, path):
        forget = getattr(self.watch, "forget", None)
        if forget:
            forget(path)

    def catch_up(self, _cursor):
        return self._collect(sorted(self.root.iterdir()))

    def _claim(self, path):
        if path.name.startswith(CLAIM_PREFIX):
            return path
        mode = path.lstat().st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
            return None
        # The producer owns the public name and may replace it at any time.
        # Move this entry into our namespace before reading or acknowledging.
        claimed = self.root / f"{CLAIM_PREFIX}{uuid.uuid4().hex}.{path.name}"
        if claimed.exists() or claimed.is_symlink():
            raise OSError("claim-collision")
        try:
            path.rename(claimed)
        except PermissionError:
            # Windows can notify creation while the hook still holds a handle
            # without delete sharing. The next native write event retries it.
            self.status = "degraded:claim-unavailable"
            self.incomplete.add(path)
            return None
        self.incomplete.discard(path)
        self._forget(path)
        sync_directory(self.root)
        return claimed

    def _collect(self, paths):
        events = []
        for path in paths:
            if (
                path.name.startswith(".") and not path.name.startswith(CLAIM_PREFIX)
            ) or path.name == "rejected":
                continue
            try:
                path = self._claim(path)
            except FileNotFoundError:
                self.incomplete.discard(path)
                continue
            if path is None:
                continue
            self.incomplete.discard(path)
            mode = path.lstat().st_mode
            if not stat.S_ISREG(mode):
                if stat.S_ISLNK(mode):
                    self._reject(path)
                continue
            track = getattr(self.watch, "track", None)
            if track:
                track(path)
            events.extend(self._receive(path))
        return events

    def _receive(self, path):
        batch = path.name.endswith(POKE_BATCH_SUFFIX)
        limit = MAX_POKE_BATCH_BYTES if batch else MAX_RECORD_BYTES
        with path.open("rb") as handle:
            raw = handle.read(limit + 1)
        try:
            parsed = parse_poke_batch(raw) if batch else [parse_record(raw)]
        except ValueError:
            if batch:
                self._reject(path)
            else:
                self._unparsed(path, raw)
            return []
        self.held.pop(path, None)
        if batch:
            self.batch_pending[path] = {event.identity for event in parsed}
        for event in parsed:
            self.pending.setdefault(event.identity, {})[path] = raw
        return parsed

    def _unparsed(self, path, raw):
        if not incomplete_record(raw):
            self.held.pop(path, None)
            self._reject(path)
        elif self._hold(path, raw):
            self._abandon(path)
        else:
            # vnode and Windows can signal creation before the hook has closed
            # its redirection. The subsequent native write event finishes it.
            self.status = "degraded:incomplete-intake"
            self.incomplete.add(path)

    def commit(self, events):
        for event in events:
            for path, raw in self.pending.pop(event.identity, {}).items():
                if (remaining := self.batch_pending.get(path)) is not None:
                    remaining.discard(event.identity)
                    if remaining:
                        continue
                    del self.batch_pending[path]
                # Only consumer-owned names are acknowledged. A producer's successor
                # remains at the public name for the next native notification.
                if not path.is_symlink() and path.exists() and path.read_bytes() == raw:
                    path.unlink()
                    self._forget(path)
                    sync_directory(self.root)

    def close(self):
        if self.watch is not None:
            self.watch.close()
            self.watch = None
