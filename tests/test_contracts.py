"""The extension contracts stay abstract, and events stay immutable."""

import dataclasses
import inspect

import pytest

from agent_wake import deadlines, events, route, source, targets


@pytest.mark.parametrize(
    "base",
    [
        targets.TargetSelector,
        source.EventSource,
        route.DoorbellHandler,
        route.Route,
        deadlines.DeadlineSet,
    ],
)
def test_framework_contracts_are_abstract(base):
    assert inspect.isabstract(base), base.__name__


def test_events_are_frozen():
    assert events.Event.__dataclass_params__.frozen
    event = events.Event("poke", "k", "1", targets.SessionTarget("a"))
    with pytest.raises(dataclasses.FrozenInstanceError):
        event.key = "other"


def test_a_receipt_defaults_to_ok():
    assert route.Receipt(True) == route.Receipt(True, "ok")


def test_a_source_commits_nothing_and_holds_recovery_by_default():
    class Minimal(source.EventSource):
        def open(self):
            pass

        def readable_handles(self):
            return ()

        def drain(self):
            return []

        def catch_up(self, cursor):
            return []

        def close(self):
            pass

    instance = Minimal()
    assert instance.commit([]) is None
    assert instance.recovery_blocks(None) is True


def test_a_deadline_set_acknowledges_by_cancelling_and_admits_every_event():
    cancelled = []

    class Minimal(deadlines.DeadlineSet):
        def arm(self, key, at, event):
            pass

        def cancel(self, key):
            cancelled.append(key)

        def next_due(self):
            return None

        def pop_due(self, now):
            return []

    instance = Minimal()
    instance.acknowledge("k")
    assert cancelled == ["k"]
    assert instance.eligible(object()) is True
