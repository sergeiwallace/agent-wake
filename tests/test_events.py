"""Event records: validation, the record shape, identity and the atomic writer."""

import json
import os
from pathlib import Path

import pytest

from agent_wake import events
from agent_wake.events import (
    LIFECYCLE_INPUT_KINDS,
    LIFECYCLE_KINDS,
    Event,
    digest,
    write_record,
)
from agent_wake.targets import (
    AssigneeTarget,
    MachineTarget,
    RoleTarget,
    SessionTarget,
)

FIXTURES = Path(__file__).parent / "fixtures" / "pre_move_records"
FIXTURE_NAMES = ("minimal", "full", "machine", "assignee")


def event(**overrides):
    values = {
        "source": "poke",
        "key": "item-1",
        "revision": "1",
        "target": SessionTarget("session-a"),
    }
    values.update(overrides)
    return Event(**values)


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_given_a_record_written_before_the_move_when_read_then_every_field_and_the_identity_match(
    name, tmp_path
):
    raw = (FIXTURES / f"{name}.json").read_bytes()
    record = json.loads(raw)
    restored = Event.from_record(record)

    assert restored.as_record() == record
    assert restored.identity == (FIXTURES / f"{name}.identity").read_text().strip()
    rewritten = tmp_path / f"{name}.json"
    write_record(rewritten, restored.as_record())
    assert rewritten.read_bytes() == raw


def test_given_the_full_fixture_when_read_then_each_field_has_its_recorded_value():
    restored = Event.from_record(json.loads((FIXTURES / "full.json").read_bytes()))

    assert restored.source == "message"
    assert restored.key == "inbox/item-2"
    assert restored.revision == "rev-7"
    assert restored.target == SessionTarget("session-b", "0f3c9a")
    assert restored.requires_action is True
    assert restored.deadline == 1765400000.5
    assert restored.origin_machine == "host-a"
    assert restored.observed_at == 1765399990.25
    assert restored.disposition_hint == "manual"
    assert restored.turn_generation == 3
    assert restored.lifecycle_sequence == 9
    assert restored.scope == "addressed"
    assert restored.sender == "sender-a"
    assert restored.message_ref == "refs/messages/2"
    assert restored.body_bytes == 512


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"sender": 7}, "invalid-event-sender"),
        ({"message_ref": None}, "invalid-message-metadata"),
        ({"body_bytes": -1}, "invalid-message-metadata"),
        ({"body_bytes": True}, "invalid-message-metadata"),
        ({"scope": "everyone"}, "invalid-event-scope"),
        ({"turn_generation": -1}, "invalid-turn-generation"),
        ({"turn_generation": 1.0}, "invalid-turn-generation"),
        ({"lifecycle_sequence": -1}, "invalid-lifecycle-sequence"),
        ({"schema": 2}, "invalid-event"),
        ({"target": "session-a"}, "invalid-event"),
        ({"source": ""}, "invalid-event"),
        ({"key": 1}, "invalid-event"),
        ({"origin_machine": ""}, "invalid-event"),
        ({"requires_action": 1}, "invalid-event"),
        ({"observed_at": float("nan")}, "invalid-event"),
        ({"deadline": float("inf")}, "invalid-deadline"),
    ],
)
def test_given_an_invalid_field_when_an_event_is_built_then_it_is_refused_by_name(
    overrides, reason
):
    with pytest.raises(ValueError, match=f"^{reason}$"):
        event(**overrides)


def test_given_unset_message_metadata_when_recorded_then_those_keys_are_left_out():
    record = event().as_record()

    assert "message_ref" not in record
    assert "body_bytes" not in record
    assert set(record) == {
        "schema",
        "source",
        "key",
        "revision",
        "target",
        "requires_action",
        "deadline",
        "origin_machine",
        "observed_at",
        "disposition_hint",
        "turn_generation",
        "lifecycle_sequence",
        "scope",
        "sender",
    }


def test_given_two_observations_of_one_revision_when_compared_then_the_identity_is_the_same():
    first = event(observed_at=1.0, deadline=5.0)
    second = event(observed_at=2.0, deadline=9.0)

    assert first.identity == second.identity
    assert first.identity == digest(["poke", "item-1", "1", first.target.as_record()])
    assert event(revision="2").identity != first.identity


def test_given_a_pane_binding_when_events_are_compared_then_it_is_ignored():
    assert event(pane_binding="a") == event(pane_binding="b")
    assert "pane_binding" not in event(pane_binding="a").as_record()


def test_given_each_target_kind_when_round_tripped_then_the_target_is_kept():
    for target in (
        SessionTarget("session-a", "sid"),
        RoleTarget("reviewer"),
        AssigneeTarget("agent@host-a"),
        MachineTarget("host-a"),
    ):
        restored = Event.from_record(event(target=target).as_record())
        assert restored.target == target


def test_digest_is_sorted_json_sha256():
    assert digest({"b": 1, "a": [2]}) == digest({"a": [2], "b": 1})
    assert len(digest("x")) == 64


def test_the_lifecycle_kind_sets_are_unchanged():
    assert LIFECYCLE_KINDS == {
        "user-prompt",
        "stop",
        "idle-prompt",
        "precompact",
        "postcompact",
        "session-end",
    }
    assert LIFECYCLE_INPUT_KINDS == {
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
        "goal-marker-expiry",
        "goal-marker-fallback",
        "pickup-observe",
        "pickup-due",
    }


def test_given_a_record_when_written_then_it_is_sorted_compact_json_with_one_newline(
    tmp_path,
):
    path = tmp_path / "nested" / "record.json"
    write_record(path, {"b": 1, "a": "x"})

    assert path.read_bytes() == b'{"a":"x","b":1}\n'
    assert [entry.name for entry in path.parent.iterdir()] == ["record.json"]


def test_given_the_same_record_when_written_again_then_the_file_is_not_replaced(
    tmp_path,
):
    path = tmp_path / "record.json"
    write_record(path, {"a": 1})
    before = path.stat()
    called = []

    write_record(path, {"a": 1}, before_replace=lambda: called.append(True))

    after = path.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
    assert called == []


def test_given_a_changed_record_when_written_then_before_replace_runs_and_the_body_changes(
    tmp_path,
):
    path = tmp_path / "record.json"
    write_record(path, {"a": 1})
    seen = []

    write_record(path, {"a": 2}, before_replace=lambda: seen.append(path.read_bytes()))

    assert seen == [b'{"a":1}\n']
    assert path.read_bytes() == b'{"a":2}\n'


def test_given_a_failing_replace_when_written_then_no_staged_file_is_left(
    tmp_path,
):
    path = tmp_path / "record.json"

    def refuse():
        raise OSError("refused")

    with pytest.raises(OSError, match="refused"):
        write_record(path, {"a": 1}, before_replace=refuse)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="symlinks need a privilege on Windows")
def test_given_a_symlink_at_the_path_when_written_then_it_is_refused(tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_text("{}\n")
    path = tmp_path / "record.json"
    path.symlink_to(target)

    with pytest.raises(ValueError, match="^symlink-state$"):
        write_record(path, {"a": 1})

    assert target.read_text() == "{}\n"


def test_given_an_unchanged_record_with_sync_existing_when_written_then_the_directory_is_synced(
    tmp_path, monkeypatch
):
    path = tmp_path / "record.json"
    write_record(path, {"a": 1})
    synced = []
    monkeypatch.setattr(events, "sync_directory", synced.append)

    write_record(path, {"a": 1}, sync_existing=True)
    write_record(path, {"a": 1}, sync_existing=True, durable=False)

    assert synced == [tmp_path]
