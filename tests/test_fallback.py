"""Drive the fallback CLI with fake ports and, where needed, a fake clock."""

import ast
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_wake import fallback, service
from agent_wake.cli import main
from agent_wake.clients import ClientInfo, PaneSurface, Readiness
from agent_wake.clients import codex
from agent_wake.events import write_record
from agent_wake.fallback import ChannelRead
from agent_wake.journal import Journal


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


class Provider:
    name = "mail"

    def __init__(self, state="ok"):
        self.calls = []
        self.state = state

    def pending(self, slug, cursor):
        self.calls.append((slug, cursor))
        if self.state == "raise":
            raise OSError
        items = [
            dict(
                schema="agent-wake/item/1",
                source=self.name,
                item_id="a",
                created_at=None,
                observed_at=stamp(100),
                deadline=stamp(900),
            )
        ]
        return ChannelRead(items if cursor is None else [], "cursor-a", self.state)


class Driver:
    def __init__(self, ready=True):
        self.accept = ready
        self.calls = []

    def ready(self, session):
        self.calls.append(("ready", session.slug))
        return Readiness(self.accept, "busy")

    def send(self, session, text):
        self.calls.append(("send", session.slug, text))
        return True


class Adapter:
    name = "example"

    def __init__(self, *surfaces):
        self.ordered = surfaces

    def detect(self, session):
        return ClientInfo()

    def surfaces(self, info):
        return self.ordered


@pytest.fixture
def host(tmp_path, monkeypatch):
    root = tmp_path / "state"
    config = tmp_path / "wake.toml"
    clock = SimpleNamespace(now=100)
    ports = {}
    monkeypatch.setattr(fallback, "_clock", lambda: clock.now)
    entry_points = service.entry_points
    monkeypatch.setattr(
        service,
        "entry_points",
        lambda *, group: [
            *entry_points(group=group),
            *[
                SimpleNamespace(
                    name=name,
                    group=group,
                    load=lambda port=port: port,
                    dist=SimpleNamespace(name=dist),
                )
                for name, port, dist in ports.get(group, [])
            ],
        ],
    )

    def register(group, name, port, dist="example-plugin"):
        ports.setdefault(f"agent_wake.{group}", []).append((name, port, dist))

    def configure(client="example", providers=("mail",), extra=""):
        config.write_text(
            f"[fallback]\nproviders = {json.dumps(providers)}\nqueued_max_s = 10\n"
            f'[fallback.sessions.demo]\nclient = "{client}"\nthread_id = "thread-a"\n'
            + extra,
            encoding="utf-8",
        )

    def health(state):
        write_record(
            root / "sessions/demo/health.json",
            {"schema": "agent-wake/health/1", "event_path": {"state": state}},
        )

    def cli(action="run", *, once=True):
        args = ["fallback", action, "--config", str(config), "--root", str(root)]
        if action == "run" and once:
            args.append("--once")
        return main(args)

    provider = Provider()
    register("channel_providers", "mail", lambda table, root: provider)
    configure()
    return SimpleNamespace(
        root=root,
        clock=clock,
        register=register,
        configure=configure,
        health=health,
        cli=cli,
        provider=provider,
        journal=Journal(root, "demo"),
    )


@pytest.mark.parametrize("health", ["unknown", "degraded", "faulted"])
def test_unhealthy_delivery_uses_first_non_refusing_surface(host, health):
    busy, ready = Driver(False), Driver()
    first, second = PaneSurface(busy, name="busy"), PaneSurface(ready)
    host.register("clients", "example", lambda table, root: Adapter(first, second))
    if health != "unknown":
        host.health(health)

    assert host.cli() == 0

    assert busy.calls == [("ready", "demo")]
    assert [call[0] for call in ready.calls] == ["ready", "send"]
    rows = host.journal.read()
    assert any(row["event"] == "item-observed" for row in rows)
    assert any(
        row["event"] == "rung-failed"
        and row["detail"]["cause"] == "pane-not-ready: busy"
        for row in rows
    )
    assert rows[-1]["event"] == "delivered"
    assert rows[-1]["detail"]["surface"] == "pane"


def test_external_delivery_deduplicates_by_source_and_id(host):
    driver = Driver()
    host.register(
        "clients", "example", lambda table, root: Adapter(PaneSurface(driver))
    )
    host.journal.append("delivered", {"source": "mail", "item_id": "a"}, at=stamp(99))

    assert host.cli() == 0
    assert host.provider.calls == [("demo", None)]
    assert driver.calls == []
    assert [row["event"] for row in host.journal.read()].count("delivered") == 1


def test_healthy_loop_blocks_without_delivery_or_channel_reads(host, monkeypatch):
    host.health("healthy")
    driver = Driver()
    host.register(
        "clients", "example", lambda table, root: Adapter(PaneSurface(driver))
    )
    rounds = []

    def fake_wait(handles, deadline):
        assert handles and deadline is None
        rounds.append(host.clock.now)
        host.clock.now += 100
        if len(rounds) == 100:
            raise KeyboardInterrupt
        return [handles[0]]

    monkeypatch.setattr(fallback, "wait_readable", fake_wait)
    assert host.cli(once=False) == 0
    assert len(rounds) == 100
    assert host.provider.calls == driver.calls == []
    assert host.journal.read() == []


def test_fallback_transitions_on_fault_and_off_on_health(host):
    assert host.cli() == 0
    host.health("healthy")
    assert host.cli() == 0
    assert [
        row["event"]
        for row in host.journal.read()
        if row["event"].startswith("fallback-")
    ] == ["fallback-on", "fallback-off"]


def test_codex_queue_expiry_survives_restarts(host, tmp_path):
    calls = tmp_path / "queue-calls"
    argv = [
        sys.executable,
        "-c",
        "import pathlib,sys; p=pathlib.Path(sys.argv[1]); "
        "f=p.open('a'); f.write(sys.argv[2]+' '+sys.stdin.read()); "
        "f.close(); print('accepted-a')",
        str(calls),
    ]
    host.configure(
        client="codex",
        extra="[fallback.clients.codex]\n"
        f"queue_command = {json.dumps(argv)}\nnext_adapter = 'example'\n",
    )
    driver = Driver()
    host.register(
        "clients", "example", lambda table, root: Adapter(PaneSurface(driver))
    )

    assert host.cli() == 0
    host.clock.now = 109
    assert host.cli() == 0
    assert driver.calls == []
    queued = [row for row in host.journal.read() if row["event"] == "queued"]
    assert len(queued) == 1 and queued[0]["detail"]["ref"] == "accepted-a"

    host.clock.now = 110
    assert host.cli() == 0
    assert host.cli() == 0
    assert [call[0] for call in driver.calls] == ["ready", "send"]
    assert calls.read_text().count("thread-a") == 1
    assert host.provider.calls == [
        ("demo", None),
        ("demo", "cursor-a"),
        ("demo", "cursor-a"),
        ("demo", "cursor-a"),
    ]
    rows = host.journal.read()
    assert [row["event"] for row in rows].count("queue-expired") == 1
    assert rows[-1]["event"] == "delivered"


@pytest.mark.parametrize(
    ("client", "cause"),
    [
        ("codex", "no-codex-channel"),
        ("missing", "no-adapter"),
        ("no_surface", "no-surface"),
        ("example", "no-surface"),
    ],
)
def test_uncovered_status_explains_no_surface(host, capsys, client, cause):
    host.register("clients", "example", lambda table, root: Adapter())
    host.configure(client)
    assert host.cli() == 0
    capsys.readouterr()

    assert host.cli("status") == 0
    rows = host.journal.read()
    assert rows[-1]["event"] == "item-observed"
    assert rows[-1]["detail"]["result"] == "no-surface"
    assert rows[-1]["detail"]["cause"] == cause
    status = json.loads(capsys.readouterr().out)["sessions"][0]
    assert status["coverage"] == "uncovered"
    assert status["cause"] == cause
    assert host.provider.calls == [("demo", None)]


@pytest.mark.parametrize("state", ["raise", "unreadable", "skewed"])
def test_failed_provider_does_not_block_others(host, state):
    bad, driver = Provider(state), Driver()
    host.register("channel_providers", "broken", lambda table, root: bad)
    host.register(
        "clients", "example", lambda table, root: Adapter(PaneSurface(driver))
    )
    host.configure(providers=("broken", "mail"))

    assert host.cli() == 0
    assert len(bad.calls) == len(host.provider.calls) == 1
    failed = [
        row["detail"] for row in host.journal.read() if row["event"] == "source-state"
    ]
    assert failed[0]["provider"] == "broken"
    assert failed[0]["state"] == ("unreadable" if state == "raise" else state)
    assert host.journal.read()[-1]["event"] == "delivered"


def test_pause_expires_on_armed_deadline(host, monkeypatch):
    host.configure(
        extra="[fallback.pause]\nowner='operator'\nreason='maintenance'\n"
        f"until='{stamp(110)}'\n"
    )
    waits = []

    def advance(handles, timeout):
        waits.append(timeout)
        if len(waits) == 1:
            assert host.provider.calls == []
            host.clock.now += timeout
            return []
        raise KeyboardInterrupt

    monkeypatch.setattr(fallback, "wait_readable", advance)
    assert host.cli(once=False) == 0
    assert waits == [10, None]
    assert host.provider.calls == [("demo", None)]
    assert host.journal.read()[0]["event"] == "fallback-on"


@pytest.mark.parametrize(
    "body",
    [
        "reason='maintenance'\nuntil='2030-01-01T00:00:00Z'",
        "owner='operator'\nreason='maintenance'",
    ],
)
def test_incomplete_pause_is_refused(host, capsys, body):
    host.configure(extra=f"[fallback.pause]\n{body}\n")
    assert host.cli() == 2
    assert "invalid fallback.pause" in capsys.readouterr().err
    assert host.provider.calls == []


@pytest.mark.parametrize("group", ["clients", "channel_providers", "health_readers"])
def test_duplicate_registration_refuses_to_start(host, capsys, group):
    host.register(group, "duplicate", None, "plugin-a")
    host.register(group, "duplicate", None, "plugin-b")
    assert host.cli() == 2
    error = capsys.readouterr().err
    assert (
        f"agent_wake.{group}:duplicate" in error
        and "plugin-a" in error
        and "plugin-b" in error
    )
    assert host.provider.calls == []


def test_second_run_exits_before_reading_provider(host, monkeypatch):
    def while_locked(handles, timeout):
        assert host.cli() == 0
        assert len(host.provider.calls) == 1
        raise KeyboardInterrupt

    monkeypatch.setattr(fallback, "wait_readable", while_locked)
    assert host.cli(once=False) == 0
    assert len(host.provider.calls) == 1


def test_queue_intent_survives_interrupted_submission(host, monkeypatch):
    host.configure(
        client="codex",
        extra="[fallback.clients.codex]\n"
        "queue_command = ['queue-command']\nnext_adapter = 'example'\n",
    )
    driver, submissions = Driver(), []
    host.register(
        "clients", "example", lambda table, root: Adapter(PaneSurface(driver))
    )

    def interrupted(argv, **kwargs):
        submissions.append(argv[-1])
        raise KeyboardInterrupt

    monkeypatch.setattr(codex.subprocess, "run", interrupted)
    assert host.cli() == 0
    assert host.journal.read()[-1]["event"] == "rung-started"
    host.clock.now = 109
    assert host.cli() == 0
    assert submissions == ["thread-a"] and driver.calls == []
    host.clock.now = 110
    assert host.cli() == 0
    assert submissions == ["thread-a"]
    assert host.journal.read()[-1]["detail"]["surface"] == "pane"


def test_queue_receipt_from_event_path_cancels_expiry(host, monkeypatch):
    host.configure(
        client="codex",
        extra="[fallback.clients.codex]\n"
        "queue_command = ['queue-command']\nnext_adapter = 'example'\n",
    )
    driver, submissions = Driver(), []
    host.register(
        "clients", "example", lambda table, root: Adapter(PaneSurface(driver))
    )

    def accept(argv, **kwargs):
        submissions.append(argv[-1])
        return SimpleNamespace(returncode=0, stdout="ref")

    monkeypatch.setattr(codex.subprocess, "run", accept)
    assert host.cli() == 0
    host.journal.append("delivered", {"source": "mail", "item_id": "a"}, at=stamp(105))
    host.clock.now = 110
    assert host.cli() == 0
    assert submissions == ["thread-a"] and driver.calls == []
    assert "queue-expired" not in {row["event"] for row in host.journal.read()}


def test_running_fallback_arms_queue_expiry(host, monkeypatch):
    host.configure(
        client="codex",
        extra="[fallback.clients.codex]\n"
        "queue_command = ['queue-command']\nnext_adapter = 'example'\n",
    )
    driver, waits = Driver(), []
    host.register(
        "clients", "example", lambda table, root: Adapter(PaneSurface(driver))
    )
    monkeypatch.setattr(
        codex.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout="a"),
    )

    def advance(handles, timeout):
        waits.append(timeout)
        if len(waits) == 1:
            assert driver.calls == []
            host.clock.now += timeout
            return []
        raise KeyboardInterrupt

    monkeypatch.setattr(fallback, "wait_readable", advance)
    assert host.cli(once=False) == 0
    assert waits == [10, None]
    assert [call[0] for call in driver.calls] == ["ready", "send"]
    assert host.journal.read()[-1]["event"] == "delivered"


def test_native_health_change_wakes_continuous_run(host, monkeypatch):
    host.health("healthy")
    calls = []
    real_wait = fallback.wait_readable

    def signal_then_wait(handles, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            host.health("degraded")
            # The actual selector must see the filesystem notification as readable.
            ready = real_wait(handles, 5)
            assert ready
            return ready
        raise KeyboardInterrupt

    monkeypatch.setattr(fallback, "wait_readable", signal_then_wait)
    assert host.cli(once=False) == 0
    assert calls == [None, None]
    assert host.provider.calls == [("demo", None)]
    assert host.journal.read()[0]["event"] == "fallback-on"


def test_repeated_cursor_keeps_the_artifact_identity(host):
    assert host.cli() == 0
    cursor = host.journal.path.with_name("fallback-cursors.json")
    before = cursor.stat()
    assert host.cli() == 0
    after = cursor.stat()
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)

    # Negative control: an unconditional rewrite of the same data is visible.
    staged = cursor.with_suffix(".staged")
    staged.write_bytes(cursor.read_bytes())
    os.replace(staged, cursor)
    replaced = cursor.stat()
    assert (after.st_ino, after.st_mtime_ns) != (replaced.st_ino, replaced.st_mtime_ns)


def test_registered_health_reader_controls_provider_access(host):
    seen = []

    class Reader:
        def state(self, slug):
            seen.append(slug)
            return "healthy"

    host.register("health_readers", "remote", lambda table, root: Reader())
    host.configure(extra="[fallback.clients.example]\n")
    config = host.root.parent / "wake.toml"
    config.write_text(
        config.read_text().replace("providers", 'health_reader = "remote"\nproviders')
    )
    assert host.cli() == 0
    assert seen == ["demo", "demo"]
    assert host.provider.calls == []


def test_fallback_and_clients_import_only_standard_library():
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys\n"
            "before = set(sys.modules)\n"
            "import agent_wake.fallback, agent_wake.clients, agent_wake.clients.codex\n"
            "unexpected = sorted(name for name in set(sys.modules) - before "
            "if name.split('.')[0] not in sys.stdlib_module_names "
            "and name.split('.')[0] != 'agent_wake' "
            "and sys.modules[name] is not sys.modules['__main__'])\n"
            "assert not unexpected, unexpected",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


def test_parity_lists_each_fallback_acceptance_criterion():
    path = Path(__file__)
    section = (
        path.with_name("PARITY.md")
        .read_text(encoding="utf-8")
        .split("## Fallback and client adapters\n")[1]
        .split("\n## ", 1)[0]
    )
    rows = re.findall(r"^\| (\d+) \| [^|]+ \| (.*?) \|$", section, re.M)
    assert {int(number) for number, _ in rows} == set(range(1, 15))
    for _, refs in rows:
        names = re.findall(r"`([^`]+)`", refs)
        assert names
        for name in names:
            file_name, sep, test_name = name.partition("::")
            target = path.with_name(file_name) if sep else path
            tree = ast.parse(target.read_text(encoding="utf-8"))
            assert any(
                isinstance(node, ast.FunctionDef)
                and node.name == (test_name if sep else name)
                for node in tree.body
            )
