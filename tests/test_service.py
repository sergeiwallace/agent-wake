"""``agent-wake service``: config loading, unit-manager states, watch and the provider group."""

import json
import re
import sys
from pathlib import Path

import pytest
import service_fakes as fakes
from test_service_contract import CONTRACT, run_case

from agent_wake import cli, service
from agent_wake.service import DEFAULT_UNITS, ServiceConfig, ServiceUnits, load_service

LINUX_INACTIVE = {"platform": "linux", "service": None, "unit_state": "inactive"}


def golden(case_id):
    return (CONTRACT / f"{case_id}.json").read_bytes()


def load(table, **kwargs):
    kwargs.setdefault("prefix", "service")
    kwargs.setdefault("source", "test")
    kwargs.setdefault("default_units", DEFAULT_UNITS)
    return load_service(table, **kwargs)


def distribution(root, name, entries, module, source):
    """Install a test distribution under ``root`` registering ``entries`` in the service group."""
    info = root / f"{name}-0.0.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: 0.0.0\n", encoding="utf-8"
    )
    lines = "".join(f"{key} = {value}\n" for key, value in entries.items())
    (info / "entry_points.txt").write_text(
        f"[agent_wake.service]\n{lines}", encoding="utf-8"
    )
    (root / f"{module}.py").write_text(source, encoding="utf-8")


PROVIDER_SOURCE = """\
from agent_wake.service import DEFAULT_UNITS, load_service


def provide():
    config, units = load_service(
        {TABLE}, prefix="machine.h.wake", source="provider", default_units=DEFAULT_UNITS
    )
    return "golden-host", config, units


def watch(host, slug):
    with open({LOG}, "a", encoding="utf-8") as stream:
        stream.write(host + " " + slug + "\\n")
    return {CODE}
"""


def provider(
    tmp_path, monkeypatch, table, *, code=0, name="test-provider", entries=None
):
    root = tmp_path / f"site-{name}"
    module = name.replace("-", "_")
    log = tmp_path / f"{module}.log"
    entries = entries or {"provider": f"{module}:provide"}
    source = PROVIDER_SOURCE.format(TABLE=repr(table), LOG=repr(str(log)), CODE=code)
    distribution(root, name, entries, module, source)
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.delitem(sys.modules, module, raising=False)
    return log


def test_given_an_installed_inactive_unit_when_ensure_runs_twice_then_it_starts_once(
    tmp_path, monkeypatch, capsys
):
    config = tmp_path / "agent-wake.toml"
    config.write_text("", encoding="utf-8")
    manager = fakes.FakeUnitManager(LINUX_INACTIVE)
    env = {"AGENT_WAKE_CONFIG": str(config)}
    monkeypatch.setattr(service, "_runtime", lambda: (manager, "linux", env))

    assert cli.main(["service", "ensure", "--json"]) == 0
    first = capsys.readouterr().out
    manager.state = "active"
    assert cli.main(["service", "ensure", "--json"]) == 0
    second = json.loads(capsys.readouterr().out)

    assert first.encode() == golden("ensure-unit-started")
    assert json.loads(first) == {
        "action": "started",
        "reason": "unit-started",
        "unit": "agent-wake.service",
    }
    assert second == {
        "action": "none",
        "reason": "already-active",
        "unit": "agent-wake.service",
    }
    starts = [call for call in manager.calls if "start" in call]
    assert starts == [["systemctl", "--user", "start", "agent-wake.service"]]


def test_given_no_unit_manager_when_ensure_runs_then_it_skips_and_calls_nothing(
    tmp_path, monkeypatch, capsys
):
    setup = {"platform": "win32", "service": None}

    code, out, manager = run_case(
        setup, ["service", "ensure", "--json"], tmp_path, monkeypatch, capsys
    )

    assert code == 0
    assert json.loads(out) == {
        "action": "skipped",
        "reason": "unsupported-platform",
        "unit": "",
    }
    assert manager.calls == []


def test_given_a_refused_start_when_ensure_runs_then_it_fails_with_exit_1(
    tmp_path, monkeypatch, capsys
):
    setup = dict(LINUX_INACTIVE, start="refused")

    code, out, _manager = run_case(
        setup, ["service", "ensure", "--json"], tmp_path, monkeypatch, capsys
    )

    assert code == 1
    assert json.loads(out)["action"] == "failed"
    assert json.loads(out)["reason"] == "unit-manager-refused"


def test_given_ensure_without_json_when_run_then_it_still_prints_json(
    tmp_path, monkeypatch, capsys
):
    code, out, _manager = run_case(
        LINUX_INACTIVE, ["service", "ensure"], tmp_path, monkeypatch, capsys
    )

    assert code == 0
    assert out.encode() == golden("ensure-unit-started")


@pytest.mark.parametrize(
    "case_id, table, setup",
    [
        (
            "show-machine",
            {
                "enabled": True,
                "mode": "machine",
                "boot": True,
                "actions": ["wake", "launch", "restart"],
            },
            {"platform": "linux", "unit_state": "active", "boot_managed": True},
        ),
        ("ensure-unit-started", None, LINUX_INACTIVE),
        (
            "ensure-disabled-unknown-key",
            {"enabled": True, "extra": True},
            {"platform": "linux"},
        ),
    ],
)
def test_given_a_provider_distribution_when_show_and_ensure_run_then_they_match_the_script(
    case_id, table, setup, tmp_path, monkeypatch, capsys
):
    provider(tmp_path, monkeypatch, table)
    case = json.loads((CONTRACT / "manifest.json").read_text())["cases"]
    argv = next(item["argv"] for item in case if item["id"] == case_id)
    expected_exit = next(item["exit"] for item in case if item["id"] == case_id)
    manager = fakes.FakeUnitManager(setup)
    monkeypatch.setattr(
        service, "_runtime", lambda: (manager, setup["platform"], {"HOME": "x"})
    )

    code = cli.main(list(argv))
    out = capsys.readouterr().out

    expected = golden(case_id).decode().replace("service.extra", "machine.h.wake.extra")
    assert out == expected
    assert code == expected_exit


def test_given_two_distributions_registering_one_name_when_the_service_runs_then_it_refuses_naming_both(
    tmp_path, monkeypatch, capsys
):
    provider(tmp_path, monkeypatch, None, name="first-host")
    provider(tmp_path, monkeypatch, None, name="second-host")
    monkeypatch.setattr(
        service, "_runtime", lambda: (fakes.FakeUnitManager({}), "linux", {})
    )

    code = cli.main(["service", "show", "--json"])
    err = capsys.readouterr().err

    assert code == 2
    assert "agent_wake.service:provider" in err
    assert "first-host" in err and "second-host" in err


@pytest.mark.parametrize(
    "table, reason",
    [
        ({"enabled": True, "extra": 1}, "unknown-key:service.extra"),
        ({"enabled": "yes"}, "malformed:service.enabled"),
        ({"enabled": True, "boot": "no"}, "malformed:service.boot"),
        ({"enabled": True, "mode": "fleet"}, "malformed:service.mode"),
        ({"enabled": True, "actions": "wake"}, "malformed:service.actions"),
        ({"enabled": True, "actions": ["sleep"]}, "malformed:service.actions"),
        ({"enabled": True, "systemd_unit": ""}, "malformed:service.systemd_unit"),
        ({"enabled": True, "launchd_label": 3}, "malformed:service.launchd_label"),
        ("on", "malformed:service"),
        ({}, "wake-sidecar-disabled"),
        ({"enabled": False, "systemd_unit": "x.service"}, "wake-sidecar-disabled"),
    ],
)
def test_given_a_refused_table_when_loaded_then_it_is_disabled_with_default_units(
    table, reason
):
    config, units = load(table)

    assert config == ServiceConfig(False, "machine", False, (), "test", reason)
    assert units == DEFAULT_UNITS


def test_given_no_table_when_loaded_then_machine_mode_wake_is_enabled():
    assert load(None) == (
        ServiceConfig(True, "machine", False, ("wake",), "test"),
        DEFAULT_UNITS,
    )


def test_given_unit_keys_when_loaded_then_they_replace_the_defaults():
    config, units = load(
        {
            "enabled": True,
            "mode": "both",
            "boot": True,
            "actions": ["wake", "restart"],
            "systemd_unit": "custom.service",
            "launchd_label": "org.example.custom",
        }
    )

    assert config == ServiceConfig(True, "both", True, ("wake", "restart"), "test")
    assert units == ServiceUnits("custom.service", "org.example.custom")


def test_given_unit_keys_off_when_a_table_sets_a_unit_then_it_is_an_unknown_key():
    config, units = load(
        {"enabled": True, "systemd_unit": "x.service"},
        prefix="machine.h.wake_sidecar",
        unit_keys=False,
    )

    assert config.disabled_reason == "unknown-key:machine.h.wake_sidecar.systemd_unit"
    assert units == DEFAULT_UNITS


def test_given_an_unreadable_config_when_show_runs_then_it_reports_the_file_unreadable(
    tmp_path, monkeypatch, capsys
):
    config = tmp_path / "agent-wake.toml"
    config.write_text("[service\n", encoding="utf-8")
    monkeypatch.setattr(
        service,
        "_runtime",
        lambda: (fakes.FakeUnitManager({}), "win32", {}),
    )

    code = cli.main(
        ["service", "show", "--json", "--host", "h", "--config", str(config)]
    )
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["enabled"] is False
    assert payload["disabled_reason"].startswith(
        f"config-unreadable (config file {config} could not be read: "
    )


def test_given_each_config_location_when_resolved_then_the_first_set_one_wins(tmp_path):
    env = {
        "AGENT_WAKE_CONFIG": str(tmp_path / "env.toml"),
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
        "APPDATA": str(tmp_path / "appdata"),
    }

    assert service.config_path("given.toml", env) == Path("given.toml")
    assert service.config_path(None, env) == tmp_path / "env.toml"
    del env["AGENT_WAKE_CONFIG"]
    user = service.config_path(None, env)
    assert user.parts[-2:] == ("agent-wake", "agent-wake.toml")
    assert user.parent.parent in {tmp_path / "xdg", tmp_path / "appdata"}


def test_given_a_missing_config_file_when_loaded_then_the_absent_table_default_applies(
    tmp_path,
):
    config, units = service.load_file(tmp_path / "missing.toml")

    assert (config.enabled, config.mode, config.actions) == (True, "machine", ("wake",))
    assert units == DEFAULT_UNITS


def watch(tmp_path, monkeypatch, capsys, table, slug="session-a"):
    config = tmp_path / "agent-wake.toml"
    config.write_text(fakes.config_text({"service": table}), encoding="utf-8")
    monkeypatch.setattr(
        service, "_runtime", lambda: (fakes.FakeUnitManager({}), "linux", {})
    )
    code = cli.main(["service", "watch", "--session", slug, "--config", str(config)])
    return code, capsys.readouterr()


@pytest.mark.parametrize("table", [None, {"enabled": False}, {"enabled": True}])
def test_given_machine_mode_or_disabled_when_watch_runs_then_it_exits_0_silently(
    table, tmp_path, monkeypatch, capsys
):
    code, captured = watch(tmp_path, monkeypatch, capsys, table)

    assert code == 0
    assert captured.out == ""
    assert captured.err == ""


def test_given_session_mode_and_no_watcher_when_watch_runs_then_it_names_the_entry_point(
    tmp_path, monkeypatch, capsys
):
    code, captured = watch(
        tmp_path, monkeypatch, capsys, {"enabled": True, "mode": "session"}
    )

    assert code == 2
    assert captured.out == ""
    assert "agent_wake.service:session-watch" in captured.err


@pytest.mark.parametrize("returned", [0, 1])
def test_given_a_registered_watcher_when_watch_runs_then_it_gets_the_slug_and_its_code_is_returned(
    returned, tmp_path, monkeypatch, capsys
):
    log = provider(
        tmp_path,
        monkeypatch,
        {"enabled": True, "mode": "both"},
        code=returned,
        entries={
            "provider": "test_provider:provide",
            "session-watch": "test_provider:watch",
        },
    )
    monkeypatch.setattr(
        service, "_runtime", lambda: (fakes.FakeUnitManager({}), "linux", {})
    )

    code = cli.main(["service", "watch", "--session", "session-a"])

    assert code == returned
    assert capsys.readouterr().out == ""
    assert log.read_text(encoding="utf-8") == "golden-host session-a\n"


def test_given_an_invalid_slug_when_watch_runs_then_it_exits_2(
    tmp_path, monkeypatch, capsys
):
    code, captured = watch(tmp_path, monkeypatch, capsys, None, slug="../escape")

    assert code == 2
    assert captured.err == "invalid --session slug\n"


def test_given_an_unreadable_config_when_watch_runs_then_it_exits_2_without_the_detail(
    tmp_path, monkeypatch, capsys
):
    config = tmp_path / "agent-wake.toml"
    config.write_text("[service\n", encoding="utf-8")
    monkeypatch.setattr(
        service, "_runtime", lambda: (fakes.FakeUnitManager({}), "linux", {})
    )

    code = cli.main(["service", "watch", "--session", "a", "--config", str(config)])

    assert code == 2
    assert capsys.readouterr().err == "config-unreadable: service\n"


def test_given_a_refused_table_when_watch_runs_then_it_prints_the_reason_and_exits_2(
    tmp_path, monkeypatch, capsys
):
    code, captured = watch(
        tmp_path, monkeypatch, capsys, {"enabled": True, "extra": True}
    )

    assert code == 2
    assert captured.err == "unknown-key:service.extra\n"


@pytest.mark.parametrize(
    "argv",
    [
        ["service"],
        ["service", "show"],
        ["service", "watch"],
        ["service", "restart"],
    ],
)
def test_given_a_usage_error_when_service_runs_then_it_exits_2(argv, capsys):
    with pytest.raises(SystemExit) as raised:
        cli.main(argv)

    assert raised.value.code == 2
    assert capsys.readouterr().out == ""


FROZEN_API = ("ServiceConfig", "ServiceUnits", "load_service", "show", "ensure", "main")
PARITY = Path(__file__).resolve().parent / "PARITY.md"
TESTS = Path(__file__).resolve().parent


def test_given_the_parity_table_when_read_then_every_frozen_name_and_state_has_a_passing_test():
    text = PARITY.read_text(encoding="utf-8")
    section = text.split("\n## service\n", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| S")]
    for name in FROZEN_API:
        assert f"`{name}`" in section, name
    for row in rows:
        for file, test in re.findall(r"`(test_[a-z_]+\.py)::(test_[a-z0-9_]+)", row):
            assert f"def {test}(" in (TESTS / file).read_text(encoding="utf-8"), test
    states = (
        "unit-started",
        "already-active",
        "unsupported-platform",
        "unit-manager-refused",
        "unit-not-installed",
        "invalid slug",
        "unreadable config",
        "usage error",
        "unknown-key",
        "malformed",
        "absent table",
        "two distributions",
        "no session watcher",
        "registered session watcher",
    )
    for state in states:
        assert any(state in row.lower() for row in rows), state


def test_given_the_main_entry_when_called_with_service_arguments_then_it_runs_them(
    tmp_path, monkeypatch, capsys
):
    config = tmp_path / "agent-wake.toml"
    config.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        service,
        "_runtime",
        lambda: (
            fakes.FakeUnitManager({}),
            "win32",
            {"AGENT_WAKE_CONFIG": str(config)},
        ),
    )

    assert service.main(["ensure", "--json"]) == 0
    assert capsys.readouterr().out.encode() == golden("ensure-unsupported-platform")
