"""Kernel notifications, validation and durable handoff."""

import select
import sys
from pathlib import Path

import pytest

from agent_wake.sources.watch import IntakeSource, native_watch


def test_kernel_event_and_ack_only_after_handoff(tmp_path):
    source = IntakeSource(tmp_path)
    source.open()
    try:
        assert source.catch_up(None) == []
        path = tmp_path / "one.event"
        path.write_text("1 poke session-id session-a 123\n", newline="")
        assert select.select(source.readable_handles(), [], [], 1)[0]
        events = source.drain()
        assert len(events) == 1
        assert events[0].target.value == "session-a"
        (claimed,) = tmp_path.glob(".claimed-*")
        assert claimed.read_bytes() == b"1 poke session-id session-a 123\n"
        source.commit(events)
        assert not path.exists()
        assert not claimed.exists()
        assert source.catch_up(None) == []
    finally:
        source.close()


@pytest.mark.parametrize(
    "body",
    [
        "1 poke id ../other 123\n",
        "1 poke id a 123\nextra\n",
        "1 poke id a 123 $secret\n",
        "2 poke id a 123\n",
        "1 poke id a NaN\n",
        "1 poke id a " + "9" * 490 + "\n",
        "1 poke id a 123 $invalid",
        "2 poke id a 123",
    ],
)
def test_invalid_intake_is_quarantined(tmp_path, body):
    path = tmp_path / "bad.event"
    path.write_text(body)
    source = IntakeSource(tmp_path)
    source.open()
    try:
        assert source.catch_up(None) == []
        assert not path.exists()
        assert (tmp_path / "rejected" / "bad.event").read_text() == body
        assert source.status.startswith("degraded:")
    finally:
        source.close()


def test_missing_native_capability_never_substitutes_clock(tmp_path):
    with pytest.raises(OSError, match="unsupported-platform"):
        native_watch(tmp_path, platform="unavailable")


def test_partial_write_is_not_consumed_before_close(tmp_path):
    if not sys.platform.startswith("linux"):
        pytest.skip("Linux close-write notification contract")
    source = IntakeSource(tmp_path)
    source.open()
    try:
        path = tmp_path / "partial.event"
        with path.open("w") as handle:
            handle.write("1 poke id a")
            handle.flush()
            assert not select.select(source.readable_handles(), [], [], 0)[0]
            handle.write(" 123\n")
        assert select.select(source.readable_handles(), [], [], 1)[0]
        assert len(source.drain()) == 1
    finally:
        source.close()


def test_other_close_write_does_not_quarantine_an_open_partial_file(tmp_path):
    source = IntakeSource(tmp_path)
    source.open()
    try:
        partial = tmp_path / "partial.event"
        with partial.open("w", newline="") as handle:
            handle.write("1 poke id-a session-a")
            handle.flush()
            (tmp_path / "other.event").write_text(
                "1 poke id-b session-b 123\n", newline=""
            )
            assert select.select(source.readable_handles(), [], [], 1)[0]
            events = source.drain()
            assert [event.target.value for event in events] == ["session-b"]
            if sys.platform == "darwin":
                # kqueue reports the directory, not the name, so catch-up claims the
                # open partial record and holds it rather than leaving the public name.
                assert not (tmp_path / "rejected").exists()
                assert not source.recovery_complete
            else:
                assert partial.exists()
            handle.write(" 123\n")
        assert select.select(source.readable_handles(), [], [], 1)[0]
        assert "session-a" in {event.target.value for event in source.drain()}
    finally:
        source.close()


def test_invalid_identity_does_not_disable_valid_sibling_intake(tmp_path):
    (tmp_path / "bad.event").write_text("1 poke id -bad 123\n", newline="")
    (tmp_path / "good.event").write_text("1 poke id-a session-a 123\n", newline="")
    source = IntakeSource(tmp_path)
    source.open()
    try:
        assert [event.target.value for event in source.catch_up(None)] == ["session-a"]
        assert (tmp_path / "rejected/bad.event").exists()
    finally:
        source.close()


def test_ack_never_unlinks_a_producers_successor(tmp_path, monkeypatch):
    path = tmp_path / "one.event"
    path.write_bytes(b"1 digest id a 123\n")
    source = IntakeSource(tmp_path)
    source.open()
    try:
        events = source.catch_up(None)
        original = Path.read_bytes

        def replace_after_read(current):
            raw = original(current)
            staged = tmp_path / ".successor"
            staged.write_bytes(b"1 digest id a 124\n")
            staged.replace(path)
            return raw

        with monkeypatch.context() as patch:
            patch.setattr(Path, "read_bytes", replace_after_read)
            source.commit(events)
        assert path.read_bytes() == b"1 digest id a 124\n"
        assert [event.revision for event in source.catch_up(None)] == ["124"]
    finally:
        source.close()


def test_claimed_predecessor_and_public_successor_survive_restart(tmp_path):
    path = tmp_path / "one.event"
    path.write_bytes(b"1 digest id a 123\n")
    first = IntakeSource(tmp_path)
    first.open()
    try:
        assert [event.revision for event in first.catch_up(None)] == ["123"]
        assert not path.exists()
        path.write_bytes(b"1 digest id a 124\n")
    finally:
        first.close()
    restarted = IntakeSource(tmp_path)
    restarted.open()
    try:
        events = restarted.catch_up(None)
        assert {event.revision for event in events} == {"123", "124"}
        restarted.commit(events)
        assert restarted.catch_up(None) == []
    finally:
        restarted.close()


def test_claim_before_read_survives_crash_and_partial_write(tmp_path):
    path = tmp_path / "one.event"
    source = IntakeSource(tmp_path)
    source.open()
    try:
        with path.open("wb") as handle:
            handle.write(b"1 digest id a")
            handle.flush()
            assert source.catch_up(None) == []
            (retained,) = [entry for entry in tmp_path.iterdir() if entry.is_file()]
            assert retained.read_bytes() == b"1 digest id a"
            handle.write(b" 123\n")
        assert select.select(source.readable_handles(), [], [], 1)[0]
        events = source.drain()
        assert [event.revision for event in events] == ["123"]
        source.commit(events)
        assert source.catch_up(None) == []
    finally:
        source.close()


def test_closed_incomplete_record_retains_recovery_hold_on_linux(tmp_path):
    if not sys.platform.startswith("linux"):
        pytest.skip("Linux close-write notification contract")
    source = IntakeSource(tmp_path)
    source.open()
    try:
        path = tmp_path / "incomplete.event"
        path.write_bytes(b"1 digest id a 123")
        assert select.select(source.readable_handles(), [], [], 1)[0]
        assert source.drain() == []
        (claimed,) = tmp_path.glob(".claimed-*.incomplete.event")
        assert claimed.read_bytes() == b"1 digest id a 123"
        assert not source.recovery_complete
        claimed.write_bytes(b"1 digest id a 123\n")
        assert select.select(source.readable_handles(), [], [], 1)[0]
        assert len(source.drain()) == 1
        assert source.recovery_complete
    finally:
        source.close()


class SourceContract:
    """Future sources supply make_source; idle waits must never call source methods."""

    def check_lifecycle(self, make_source):
        instance = make_source()
        instance.open()
        try:
            assert isinstance(instance.catch_up(None), list)
            assert isinstance(instance.readable_handles(), tuple)
        finally:
            instance.close()


def test_intake_satisfies_reusable_source_contract(tmp_path):
    SourceContract().check_lifecycle(lambda: IntakeSource(tmp_path))
