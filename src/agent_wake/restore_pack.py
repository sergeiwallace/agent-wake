"""One packed copy of the ledger rows and cancellation keys, so a restore reads one file.

Each row file stays the ledger's durable record; the pack is only a cache of it. A row is
taken from the pack when its file's (inode, mtime_ns, size) still equals the key the
dispatcher captured after it last saved that row. write_record renames a new file in
for every change, so any later write, including one a crash or stop interrupted before
the key was captured, forces a file read. A cancellation record never changes and is
named by its key's digest, so its file name proves the packed key. A missing, unreadable
or older-format pack means every file is read, as before the pack existed.
"""

import json

from .events import write_record

NAME = "restore-pack.json"
VERSION = 1


def file_key(stat):
    return [stat.st_ino, stat.st_mtime_ns, stat.st_size]


def record(row, key):
    """The packed record when its captured key is the file's key now, else None."""
    if isinstance(row, list) and len(row) == len(("key", "record")) and row[0] == key:
        return row[1]
    return None


def load(root):
    """Return (rows, cancellations): identity -> [key, record], file stem -> key."""
    try:
        body = json.loads((root / NAME).read_bytes())
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(body, dict) or body.get("version") != VERSION:
        return {}, {}
    rows, cancellations = body.get("obligations"), body.get("cancellations")
    if not isinstance(rows, dict) or not isinstance(cancellations, dict):
        return {}, {}
    return rows, cancellations


def write(root, rows, cancellations):
    write_record(
        root / NAME,
        {"version": VERSION, "obligations": rows, "cancellations": cancellations},
    )
