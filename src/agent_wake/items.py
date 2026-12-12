"""Content-free pending item records shared by host providers and adapters."""

from datetime import datetime, timezone
from typing import Literal, TypedDict


class Item(TypedDict):
    schema: Literal["agent-wake/item/1"]
    source: str
    item_id: str
    created_at: str | None
    observed_at: str
    deadline: str


def _timestamp(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    else:
        raise ValueError("invalid-timestamp")
    if parsed.utcoffset() is None:
        raise ValueError("timestamp-needs-offset")
    return parsed.timestamp()


def _stamp(now):
    return datetime.fromtimestamp(now, timezone.utc).isoformat()


def _validate(item):
    record = Item(**{key: item[key] for key in Item.__annotations__})
    if record["schema"] != "agent-wake/item/1" or any(
        not isinstance(record[key], str) or not record[key]
        for key in ("source", "item_id")
    ):
        raise ValueError("invalid-item")
    for key in ("observed_at", "deadline", "created_at"):
        if key != "created_at" or record[key] is not None:
            _timestamp(record[key])
    return record
