"""The ``agent-wake`` command, run as its installed console script."""

import json
import os
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

import agent_wake
from agent_wake.events import Event


def command():
    found = shutil.which("agent-wake", path=str(Path(sys.executable).parent))
    assert found, (
        "the agent-wake console script is not installed beside this interpreter"
    )
    return found


def run(*args, cwd, home):
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "APPDATA": str(home / "appdata"),
            "LOCALAPPDATA": str(home / "localappdata"),
            "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_STATE_HOME": str(home / "state"),
            "XDG_CACHE_HOME": str(home / "cache"),
        }
    )
    return subprocess.run(
        [command(), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def tree(root):
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


@pytest.fixture
def sandbox(tmp_path):
    cwd, home = tmp_path / "cwd", tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    return tmp_path, cwd, home


def test_the_package_version_is_the_installed_distribution_version():
    assert agent_wake.__version__ == version("agent-wake")


def test_given_version_when_run_then_it_prints_the_version_and_touches_no_state(
    sandbox,
):
    tmp_path, cwd, home = sandbox
    before = tree(tmp_path)

    result = run("--version", cwd=cwd, home=home)

    assert result.returncode == 0, result.stderr
    assert result.stdout == f"agent-wake {agent_wake.__version__}\n"
    assert result.stderr == ""
    assert tree(tmp_path) == before


def test_given_events_write_when_run_then_one_record_is_written_and_reads_back(sandbox):
    tmp_path, cwd, home = sandbox
    root = tmp_path / "events"

    result = run(
        "events",
        "write",
        "--root",
        str(root),
        "--kind",
        "task-change",
        "--subject",
        "session-a",
        cwd=cwd,
        home=home,
    )

    assert result.returncode == 0, result.stderr
    (written,) = root.iterdir()
    assert result.stdout == f"{written}\n"
    raw = written.read_bytes()
    record = json.loads(raw)
    event = Event.from_record(record)
    assert event.source == "task-change"
    assert event.target.kind == "session"
    assert event.target.value == "session-a"
    assert event.key == "session-a"
    assert written.name == f"{event.identity}.json"
    assert (
        raw
        == (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()
    )
    assert tree(home) == []


def test_given_two_writes_when_run_then_each_is_its_own_record(sandbox):
    tmp_path, cwd, home = sandbox
    root = tmp_path / "events"
    args = ("events", "write", "--root", str(root), "--kind", "poke", "--subject", "a")

    assert run(*args, cwd=cwd, home=home).returncode == 0
    assert run(*args, cwd=cwd, home=home).returncode == 0

    assert len(list(root.iterdir())) == 2


@pytest.mark.parametrize(
    ("kind", "subject", "field"),
    [
        ("", "session-a", "kind"),
        ("task change", "session-a", "kind"),
        ("../escape", "session-a", "kind"),
        ("kind.with.dots", "session-a", "kind"),
        ("poke", "../escape", "subject"),
        ("poke", "-leading-dash", "subject"),
        ("poke", "", "subject"),
    ],
)
def test_given_an_invalid_field_when_events_write_runs_then_it_exits_non_zero_names_it_and_writes_nothing(
    sandbox, kind, subject, field
):
    tmp_path, cwd, home = sandbox
    root = tmp_path / "events"
    before = tree(tmp_path)

    result = run(
        "events",
        "write",
        "--root",
        str(root),
        f"--kind={kind}",
        f"--subject={subject}",
        cwd=cwd,
        home=home,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr.startswith(f"agent-wake: invalid {field}: ")
    assert not root.exists()
    assert tree(tmp_path) == before


def test_given_a_missing_argument_when_events_write_runs_then_argparse_refuses(sandbox):
    tmp_path, cwd, home = sandbox

    result = run("events", "write", "--kind", "poke", cwd=cwd, home=home)

    assert result.returncode == 2
    assert "--root" in result.stderr
    assert tree(tmp_path / "cwd") == []


@pytest.mark.parametrize("args", [(), ("events",)])
def test_given_no_command_when_run_then_it_prints_help_and_exits_2(sandbox, args):
    _, cwd, home = sandbox

    result = run(*args, cwd=cwd, home=home)

    assert result.returncode == 2
    assert result.stdout == ""
    assert "usage: agent-wake" in result.stderr


def test_given_help_when_run_then_it_lists_the_commands(sandbox):
    _, cwd, home = sandbox

    result = run("--help", cwd=cwd, home=home)

    assert result.returncode == 0
    assert "usage: agent-wake" in result.stdout
    assert "events" in result.stdout
    assert "--version" in result.stdout


def test_given_an_unwritable_root_when_events_write_runs_then_it_exits_1(sandbox):
    tmp_path, cwd, home = sandbox
    blocker = tmp_path / "file"
    blocker.write_text("")

    result = run(
        "events",
        "write",
        "--root",
        str(blocker / "events"),
        "--kind",
        "poke",
        "--subject",
        "a",
        cwd=cwd,
        home=home,
    )

    assert result.returncode == 1
    assert result.stderr.startswith("agent-wake: cannot write the record: ")
    assert result.stdout == ""
