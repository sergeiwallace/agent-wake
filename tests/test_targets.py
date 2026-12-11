"""Recipient selectors resolve only positively addressed sessions."""

import pytest

from agent_wake.targets import (
    AssigneeTarget,
    MachineTarget,
    RoleTarget,
    SessionRef,
    SessionTarget,
    safe_identity,
    target_from_record,
)

DIRECTORY = (
    SessionRef("alpha", "sid-1", roles=frozenset({"reviewer"}), machine="host-a"),
    SessionRef("alpha", "sid-2", machine="host-a"),
    SessionRef(
        "beta", "sid-3", assignees=frozenset({"agent@host-b"}), machine="host-b"
    ),
)


@pytest.mark.parametrize("value", ["a", "A0", "a_b-c", "9lives"])
def test_given_a_safe_identity_when_checked_then_it_is_returned(value):
    assert safe_identity(value) == value


@pytest.mark.parametrize(
    "value", ["", "-a", "_a", "a.b", "a b", "../a", "a/b", 7, None]
)
def test_given_an_unsafe_identity_when_checked_then_it_is_refused(value):
    with pytest.raises(ValueError, match="^invalid-identity$"):
        safe_identity(value)


def test_given_an_unsafe_slug_when_a_session_ref_is_built_then_it_is_refused():
    with pytest.raises(ValueError, match="^invalid-identity$"):
        SessionRef("../a")


def test_given_each_selector_when_resolved_then_only_matching_sessions_return():
    assert SessionTarget("alpha").resolve(DIRECTORY) == {DIRECTORY[0], DIRECTORY[1]}
    assert SessionTarget("alpha", "sid-2").resolve(DIRECTORY) == {DIRECTORY[1]}
    assert SessionTarget("gamma").resolve(DIRECTORY) == frozenset()
    assert RoleTarget("reviewer").resolve(DIRECTORY) == {DIRECTORY[0]}
    assert AssigneeTarget("agent@host-b").resolve(DIRECTORY) == {DIRECTORY[2]}
    assert MachineTarget("host-a").resolve(DIRECTORY) == {DIRECTORY[0], DIRECTORY[1]}
    assert MachineTarget("host-c").resolve(DIRECTORY) == frozenset()


def test_given_each_selector_when_recorded_then_the_record_names_its_kind():
    assert SessionTarget("alpha", "sid").as_record() == {
        "kind": "session",
        "value": "alpha",
        "session_id": "sid",
    }
    assert RoleTarget("reviewer").as_record() == {"kind": "role", "value": "reviewer"}
    assert AssigneeTarget("a@b").as_record() == {"kind": "assignee", "value": "a@b"}
    assert MachineTarget("host-a").as_record() == {"kind": "machine", "value": "host-a"}


def test_given_a_session_record_without_an_id_when_read_then_the_id_is_empty():
    assert target_from_record({"kind": "session", "value": "alpha"}) == SessionTarget(
        "alpha", ""
    )


@pytest.mark.parametrize(
    ("record", "error"),
    [
        ({"kind": "session", "value": "../a"}, ValueError),
        ({"kind": "role", "value": "a b"}, ValueError),
        ({"kind": "machine", "value": ""}, ValueError),
        ({"kind": "assignee", "value": "a@b@c"}, ValueError),
        ({"kind": "assignee", "value": "a@../b"}, ValueError),
        ({"kind": "everyone", "value": "a"}, KeyError),
        ({"value": "a"}, KeyError),
    ],
)
def test_given_an_invalid_target_record_when_read_then_it_is_refused(record, error):
    with pytest.raises(error):
        target_from_record(record)
