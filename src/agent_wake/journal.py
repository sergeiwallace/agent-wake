"""Append-only delivery evidence shared by fallback and event-path writers."""

import json
import os
from pathlib import Path
from typing import Literal, TypedDict

from .events import sync_directory
from .targets import safe_identity

_Event = Literal[
    "item-observed",
    "queued",
    "queue-expired",
    "delivered",
    "rung-started",
    "rung-succeeded",
    "rung-failed",
    "fallback-on",
    "fallback-off",
    "source-state",
]


class JournalLine(TypedDict):
    schema: Literal["agent-wake/journal/1"]
    at: str
    slug: str
    event: _Event
    detail: dict


class Journal:
    """Writers append one complete UTF-8 line per write on a local filesystem."""

    def __init__(self, root, slug):
        self.slug = safe_identity(slug)
        self.path = Path(root) / "sessions" / slug / "journal.jsonl"

    def read(self) -> list[JournalLine]:
        """Read the complete records, including receipts from other writers."""
        return self._read_from(0)[0]

    def _read_from(self, offset):
        rows = []
        try:
            handle = self.path.open("rb")
        except FileNotFoundError:
            return rows, offset
        with handle:
            handle.seek(offset)
            for line in handle:
                if not line.endswith(b"\n"):
                    break
                offset += len(line)
                row = json.loads(line)
                if (
                    row.get("schema") == "agent-wake/journal/1"
                    and row.get("slug") == self.slug
                    and isinstance(row.get("detail"), dict)
                ):
                    rows.append(row)
        return rows, offset

    def append(self, event: _Event, detail: dict, *, at: str):
        """Durably append one record. Every write is an intentional event."""
        row = JournalLine(
            schema="agent-wake/journal/1",
            at=at,
            slug=self.slug,
            event=event,
            detail=detail,
        )
        data = (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode()
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        new = not self.path.exists()
        fd = os.open(
            self.path,
            os.O_APPEND | os.O_CREAT | os.O_WRONLY | getattr(os, "O_BINARY", 0),
            0o600,
        )
        try:
            if os.write(fd, data) != len(data):
                raise OSError("short journal write")
            os.fsync(fd)
        finally:
            os.close(fd)
        if new:
            sync_directory(self.path.parent)
