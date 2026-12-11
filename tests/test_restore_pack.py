"""The restore pack caches ledger rows; any doubt about it means every file is read."""

import json

import pytest

from agent_wake import restore_pack


def test_given_rows_and_cancellations_when_written_then_load_returns_them(tmp_path):
    rows = {"identity-1": [[1, 2, 3], {"state": "pending"}]}
    cancellations = {"stem-1": "key-1"}

    restore_pack.write(tmp_path, rows, cancellations)

    assert restore_pack.load(tmp_path) == (rows, cancellations)
    assert json.loads((tmp_path / restore_pack.NAME).read_bytes()) == {
        "version": restore_pack.VERSION,
        "obligations": rows,
        "cancellations": cancellations,
    }


@pytest.mark.parametrize(
    "body",
    [
        None,
        b"not json",
        b"[]",
        b'{"version": 2, "obligations": {}, "cancellations": {}}',
        b'{"version": 1, "obligations": [], "cancellations": {}}',
        b'{"version": 1, "obligations": {}, "cancellations": []}',
        b'{"version": 1}',
    ],
)
def test_given_a_missing_unreadable_or_older_pack_when_loaded_then_it_is_empty(
    tmp_path, body
):
    if body is not None:
        (tmp_path / restore_pack.NAME).write_bytes(body)

    assert restore_pack.load(tmp_path) == ({}, {})


def test_given_a_packed_row_when_its_key_matches_then_the_record_is_used(tmp_path):
    path = tmp_path / "row.json"
    path.write_text("{}")
    key = restore_pack.file_key(path.stat())

    assert key == [path.stat().st_ino, path.stat().st_mtime_ns, path.stat().st_size]
    assert restore_pack.record([key, {"state": "pending"}], key) == {"state": "pending"}


@pytest.mark.parametrize(
    "row",
    [
        [[9, 9, 9], {"state": "pending"}],
        [[1, 2, 3]],
        [[1, 2, 3], {}, "extra"],
        {"key": [1, 2, 3]},
        None,
    ],
)
def test_given_a_stale_or_malformed_packed_row_when_read_then_none_forces_a_file_read(
    row,
):
    assert restore_pack.record(row, [1, 2, 3]) is None
