"""The ``agent-wake/intake/1`` record: parsing, poke batches, rejection and abandonment."""

import json
import os

import pytest

from agent_wake.deadlines import PersistentDeadlineSet
from agent_wake.events import LIFECYCLE_INPUT_KINDS, digest
from agent_wake.sources.watch import (
    ABANDON_CHECK,
    ABANDONED_INTAKE_S,
    IntakeSource,
    incomplete_record,
    parse_poke_batch,
    parse_record,
)
from agent_wake.targets import SessionTarget
from agent_wake.waiting import WakeSignal, wait_readable


def test_given_a_record_with_metadata_when_parsed_then_every_field_maps_to_the_event():
    event = parse_record(
        b"1 precompact sid-1 session-a 1700000000 turn=4,seq=7,trigger=auto\n"
    )

    assert event.source == "precompact"
    assert event.key == digest(
        ["sid-1", "precompact", "1700000000", "turn=4,seq=7,trigger=auto"]
    )
    assert event.revision == "1700000000"
    assert event.target == SessionTarget("session-a", "sid-1")
    assert event.requires_action is False
    assert event.observed_at == 1700000000.0
    assert event.turn_generation == 4
    assert event.lifecycle_sequence == 7
    assert event.disposition_hint == "auto"


def test_given_a_poke_without_metadata_when_parsed_then_it_requires_action_and_defaults_apply():
    event = parse_record(b"1 poke sid-1 session-a 5\n")

    assert event.requires_action is True
    assert (
        event.turn_generation,
        event.lifecycle_sequence,
        event.disposition_hint,
    ) == (0, 0, "")
    assert event.key == digest(["sid-1", "poke", "5", ""])


def test_given_unknown_or_oversized_metadata_when_parsed_then_it_is_ignored_or_refused():
    event = parse_record(
        b"1 stop sid-1 session-a 5 turn=1234567890123456789,trigger=other\n"
    )
    assert (event.turn_generation, event.disposition_hint) == (0, "")

    with pytest.raises(ValueError, match="^invalid-intake$"):
        parse_record(b"1 stop sid-1 session-a 5 " + b"a" * 600 + b"\n")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"", True),
        (b"1", True),
        (b"1 poke", True),
        (b"1 poke sid a 12", True),
        (b"1 poke sid a 12 turn=1", True),
        (b"2", False),
        (b"1 poke sid -a", False),
        (b"1 poke sid a 12 turn=1 extra", False),
        (b"1 poke sid a x", False),
        (b"1 " + b"a" * 600, False),
    ],
)
def test_only_a_potentially_valid_prefix_is_incomplete(raw, expected):
    assert incomplete_record(raw) is expected


def batch(rows, schema=1):
    return json.dumps({"schema": schema, "rows": rows}).encode()


def test_given_a_poke_batch_when_parsed_then_each_row_is_one_poke():
    events = parse_poke_batch(batch(["1 poke s1 a 1\n", "1 poke s2 b 1\n"]))

    assert [event.target.value for event in events] == ["a", "b"]
    assert all(event.source == "poke" for event in events)


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        (batch(["1 poke s1 a 1\n"], schema=2), "invalid-poke-batch"),
        (batch([]), "invalid-poke-batch"),
        (batch([1]), "invalid-poke-batch"),
        (b"[]", "invalid-poke-batch"),
        (batch(["1 stop s1 a 1\n"]), "invalid-poke-batch"),
        (batch(["1 poke s1 a 1\n", "1 poke s1 a 1\n"]), "invalid-poke-batch"),
        (batch(["bad\n"]), "invalid-intake"),
        (b" " * (1024 * 1024 + 1), "oversize-poke-batch"),
    ],
)
def test_given_an_invalid_poke_batch_when_parsed_then_it_is_refused(raw, reason):
    with pytest.raises(ValueError, match=f"^{reason}$"):
        parse_poke_batch(raw)


def test_given_a_poke_batch_file_when_collected_then_it_is_acknowledged_after_every_row(
    tmp_path,
):
    path = tmp_path / "group.poke-batch"
    path.write_bytes(batch(["1 poke s1 a 1\n", "1 poke s2 b 1\n"]))
    source = IntakeSource(tmp_path)
    source.open()
    try:
        first, second = source.catch_up(None)
        (claimed,) = tmp_path.glob(".claimed-*")
        source.commit([first])
        assert claimed.exists()
        source.commit([second])
        assert not claimed.exists()
    finally:
        source.close()


def test_given_an_invalid_poke_batch_file_when_collected_then_it_is_rejected(tmp_path):
    path = tmp_path / "group.poke-batch"
    path.write_bytes(batch(["1 stop s1 a 1\n"]))
    source = IntakeSource(tmp_path)
    source.open()
    try:
        assert source.catch_up(None) == []
        assert (tmp_path / "rejected" / "group.poke-batch").exists()
        assert source.status == "degraded:invalid-intake"
    finally:
        source.close()


def test_given_dot_files_and_the_rejected_directory_when_collected_then_they_are_skipped(
    tmp_path,
):
    (tmp_path / ".pending-1").write_bytes(b"1 poke s1 a 1\n")
    (tmp_path / "rejected").mkdir()
    source = IntakeSource(tmp_path)
    source.open()
    try:
        assert source.catch_up(None) == []
        assert (tmp_path / ".pending-1").exists()
        assert source.status == "ok"
    finally:
        source.close()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need a privilege on Windows")
def test_given_a_symlink_record_when_collected_then_it_is_rejected_and_its_target_kept(
    tmp_path,
):
    outside = tmp_path / "outside"
    outside.write_bytes(b"1 poke s1 a 1\n")
    intake = tmp_path / "intake"
    intake.mkdir()
    (intake / "link.event").symlink_to(outside)
    source = IntakeSource(intake)
    source.open()
    try:
        assert source.catch_up(None) == []
        assert (intake / "rejected" / "link.event").is_symlink()
        assert outside.read_bytes() == b"1 poke s1 a 1\n"
    finally:
        source.close()


def test_given_an_incomplete_record_left_unchanged_when_its_grace_ends_then_it_is_quarantined(
    tmp_path,
):
    now = [1000.0]
    intake = tmp_path / "intake"
    deadlines = PersistentDeadlineSet(tmp_path / "deadlines")
    source = IntakeSource(intake)
    source.open()
    try:
        source.bind_deadlines(deadlines, lambda: now[0])
        (intake / "stuck.event").write_bytes(b"1 poke sid a")
        assert source.catch_up(None) == []
        assert source.status == "degraded:incomplete-intake"
        assert not source.recovery_complete
        assert deadlines.next_due() == 1000.0 + ABANDONED_INTAKE_S

        now[0] += ABANDONED_INTAKE_S
        ((key, check),) = deadlines.pop_due(now[0])
        assert check.source == ABANDON_CHECK
        assert source.expire(check) is True

        assert (intake / "rejected" / "stuck.event").read_bytes() == b"1 poke sid a"
        assert source.status == "degraded:abandoned-intake"
        assert source.recovery_complete
        assert source.expire(check) is True
        assert source.expire(parse_record(b"1 poke sid a 1\n")) is False
    finally:
        source.close()


def test_given_a_rebound_deadline_set_when_bound_then_stale_abandon_checks_are_dropped(
    tmp_path,
):
    deadlines = PersistentDeadlineSet(tmp_path / "deadlines")
    source = IntakeSource(tmp_path / "intake")
    source.open()
    try:
        source.bind_deadlines(deadlines, lambda: 0.0)
        (tmp_path / "intake" / "stuck.event").write_bytes(b"1 poke")
        source.catch_up(None)
        assert deadlines.next_due() is not None

        source.bind_deadlines(
            PersistentDeadlineSet(tmp_path / "deadlines"), lambda: 0.0
        )

        assert PersistentDeadlineSet(tmp_path / "deadlines").next_due() is None
    finally:
        source.close()


@pytest.mark.parametrize(
    "kind", sorted(LIFECYCLE_INPUT_KINDS)[:3] + ["poke", "message"]
)
def test_recovery_holds_only_lifecycle_events(tmp_path, kind):
    source = IntakeSource(tmp_path)
    event = parse_record(f"1 {kind} sid a 1\n".encode())

    assert source.recovery_blocks(event) is (kind in LIFECYCLE_INPUT_KINDS)


def test_given_a_wake_signal_when_notified_then_its_reader_is_readable_until_consumed():
    signal = WakeSignal()
    try:
        assert wait_readable((signal.reader,), 0) == []
        signal.notify()
        signal.notify()
        assert wait_readable((signal.reader,), 5) == [signal.reader]
        signal.consume()
        assert wait_readable((signal.reader,), 0) == []
    finally:
        signal.close()
