"""Only an event can arm a persisted one-shot deadline."""

from agent_wake.deadlines import PersistentDeadlineSet
from agent_wake.events import Event
from agent_wake.targets import SessionTarget

FIRST_DUE = 110.0
UPDATED_DUE = 20.0
ROW_DUE = 200.0


def event(key="one"):
    return Event("poke", key, "1", SessionTarget("session-a"))


def test_restore_cancel_and_emit_once(tmp_path):
    deadlines = PersistentDeadlineSet(tmp_path, clock=lambda: 100.0)
    deadlines.arm("first", 110.0, event())
    deadlines.arm("cancelled", 105.0, event("two"))
    deadlines = PersistentDeadlineSet(tmp_path, clock=lambda: 100.0)
    deadlines.cancel("cancelled")
    assert deadlines.next_due() == FIRST_DUE
    assert deadlines.pop_due(109.9) == []
    assert deadlines.pop_due(110.0) == [("first", event())]
    # Expiry is retained until durable receiving handoff, including across a crash.
    assert PersistentDeadlineSet(tmp_path).pop_due(111.0) == [("first", event())]
    deadlines.cancel("first")
    assert PersistentDeadlineSet(tmp_path).next_due() is None


def test_rearm_replaces_and_bad_records_degrade(tmp_path):
    deadlines = PersistentDeadlineSet(tmp_path)
    deadlines.arm("same", 10.0, event())
    deadlines.arm("same", 20.0, event("updated"))
    assert deadlines.pop_due(19.0) == []
    assert deadlines.pop_due(20.0) == [("same", event("updated"))]
    (tmp_path / "broken.json").write_text("not json")
    restored = PersistentDeadlineSet(tmp_path)
    assert restored.status["broken.json"].startswith("degraded:")
    assert restored.next_due() == UPDATED_DUE


def test_recovery_gate_keeps_held_timer_durable_without_blocking_ready_timer(tmp_path):
    held, ready = event("held"), event("ready")
    deadlines = PersistentDeadlineSet(tmp_path)
    deadlines.arm("held", 10.0, held)
    deadlines.arm("ready", 20.0, ready)
    restored = PersistentDeadlineSet(tmp_path)
    restored.eligible = lambda candidate: candidate != held
    assert restored.next_due() == UPDATED_DUE
    assert restored.pop_due(30.0) == [("ready", ready)]
    restored.acknowledge("ready")
    assert restored.next_due() is None
    assert restored.pop_due(30.0) == []
    # Holding a timer never removes it from disk. Explicit recovery can release it.
    recovered = PersistentDeadlineSet(tmp_path)
    assert recovered.pop_due(30.0) == [("held", held)]


def test_given_retained_deadlines_when_each_step_asks_next_due_then_each_event_is_decoded_once(
    tmp_path, monkeypatch
):
    deadlines = PersistentDeadlineSet(tmp_path)
    for index in range(20):
        deadlines.arm(f"row-{index}", 200.0 + index, event(f"row-{index}"))
    decodes = []
    decode = Event.from_record.__func__

    def counted(cls, record):
        decodes.append(record["key"])
        return decode(cls, record)

    monkeypatch.setattr(Event, "from_record", classmethod(counted))
    for _ in range(10):
        assert deadlines.next_due() == ROW_DUE
        assert deadlines.pop_due(150.0) == []
    assert len(decodes) == len(deadlines.entries), f"{len(decodes)} decodes"
    deadlines.arm("row-0", 100.0, event("rearmed"))
    assert deadlines.pop_due(100.0) == [("row-0", event("rearmed"))]
