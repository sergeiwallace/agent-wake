"""Content-free immutable facts and durable, atomic state helpers."""

import functools
import hashlib
import json
import math
import os
import tempfile
from abc import ABC
from dataclasses import dataclass, field
from pathlib import Path

from .targets import TargetSelector, target_from_record
from . import _fsflags as fsflags


@dataclass(frozen=True)
class Event(ABC):
    source: str
    key: str
    revision: str
    target: TargetSelector
    requires_action: bool = False
    deadline: float | None = None
    origin_machine: str = "local"
    observed_at: float = 0.0
    disposition_hint: str = ""
    schema: int = 1
    turn_generation: int = 0
    lifecycle_sequence: int = 0
    scope: str = "addressed"
    sender: str | None = None
    message_ref: str = ""
    body_bytes: int | None = None
    pane_binding: str | None = field(
        default=None, kw_only=True, compare=False, repr=False
    )

    def __post_init__(self):
        if self.sender is not None and not isinstance(self.sender, str):
            raise ValueError("invalid-event-sender")
        if not isinstance(self.message_ref, str) or (
            self.body_bytes is not None
            and (type(self.body_bytes) is not int or self.body_bytes < 0)
        ):
            raise ValueError("invalid-message-metadata")
        if self.scope not in {"addressed", "machine"}:
            raise ValueError("invalid-event-scope")
        if type(self.turn_generation) is not int or self.turn_generation < 0:
            raise ValueError("invalid-turn-generation")
        if type(self.lifecycle_sequence) is not int or self.lifecycle_sequence < 0:
            raise ValueError("invalid-lifecycle-sequence")
        if self.schema != 1 or not isinstance(self.target, TargetSelector):
            raise ValueError("invalid-event")
        if any(
            not isinstance(value, str) or not value
            for value in (self.source, self.key, self.revision, self.origin_machine)
        ):
            raise ValueError("invalid-event")
        if type(self.requires_action) is not bool or not math.isfinite(
            self.observed_at
        ):
            raise ValueError("invalid-event")
        if self.deadline is not None and not math.isfinite(self.deadline):
            raise ValueError("invalid-deadline")

    def as_record(self):
        return {
            "schema": self.schema,
            "source": self.source,
            "key": self.key,
            "revision": self.revision,
            "target": self.target.as_record(),
            "requires_action": self.requires_action,
            "deadline": self.deadline,
            "origin_machine": self.origin_machine,
            "observed_at": self.observed_at,
            "disposition_hint": self.disposition_hint,
            "turn_generation": self.turn_generation,
            "lifecycle_sequence": self.lifecycle_sequence,
            "scope": self.scope,
            "sender": self.sender,
            **({"message_ref": self.message_ref} if self.message_ref else {}),
            **({"body_bytes": self.body_bytes} if self.body_bytes is not None else {}),
        }

    @functools.cached_property
    def identity(self):
        # Observation times do not reopen the same source revision after replay.
        # Cached: every field is frozen, and a restore hashed each row about five times.
        return digest([self.source, self.key, self.revision, self.target.as_record()])

    @classmethod
    def from_record(cls, record):
        values = dict(record)
        values["target"] = target_from_record(values["target"])
        return cls(**values)


LIFECYCLE_KINDS = frozenset(
    {"user-prompt", "stop", "idle-prompt", "precompact", "postcompact", "session-end"}
)


LIFECYCLE_INPUT_KINDS = frozenset(
    {
        "stop",
        "session-start",
        "session-end",
        "user-prompt",
        "precompact",
        "postcompact",
        "process-exit",
        "session-evidence",
        "pane-evidence",
        "pane-unavailable",
        "goal-due",
        "save-state-due",
        "compact-expiry",
        "compact-quiet",
        "compact-lifecycle",
        "idle-prompt",
        "fifo-enter",
        "goal-clear-expiry",
        "continuation-banner-expiry",
        "compact-rearm-due",
    }
)
LIFECYCLE_INPUT_KINDS = LIFECYCLE_INPUT_KINDS | {
    "goal-marker-expiry",
    "goal-marker-fallback",
    "pickup-observe",
    "pickup-due",
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def sync_directory(path: Path):
    # Windows flushes the file before replace; POSIX also persists directory entries.
    if os.name != "nt":
        fd = fsflags.open_fd(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_record(
    path: Path,
    record,
    *,
    durable: bool = True,
    sync_existing: bool = False,
    before_replace=None,
):
    """Replace changed records atomically and optionally reprove an existing rename."""
    body = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if path.is_symlink():
        raise ValueError("symlink-state")
    if path.exists() and path.read_bytes() == body:
        if durable and sync_existing:
            sync_directory(path.parent)
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    staged = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(body)
            handle.flush()
            if durable:
                os.fsync(handle.fileno())
        if before_replace is not None:
            before_replace()
        os.replace(staged, path)
        if durable:
            sync_directory(path.parent)
    finally:
        if staged.exists():
            staged.unlink()
