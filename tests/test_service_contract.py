"""The service-port contract: every golden case, run through ``agent-wake``, prints its file.

The golden files were written by the host's pre-move service script for the same config and
unit-manager state. A consumer tests against a fake ``agent-wake`` that prints these files, so
this suite and the consumer's fail together if either side drifts.
"""

import json
import re
import sys
from pathlib import Path

import pytest
import service_fakes as fakes

from agent_wake import cli, service

CONTRACT = Path(__file__).resolve().parent / "contract" / "service_port"
MANIFEST = json.loads((CONTRACT / "manifest.json").read_text(encoding="utf-8"))
CASES = MANIFEST["cases"]
ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
ENSURE_REASONS = {
    "wake-sidecar-disabled",
    "unknown-key",
    "malformed",
    "unsupported-platform",
    "unit-not-installed",
    "already-active",
    "unit-started",
    "unit-manager-refused",
}
SHOW_STATES = {
    "show-machine",
    "show-session",
    "show-both",
    "show-disabled-wake-sidecar",
    "show-unsupported-platform",
    "show-launchd",
}
CUSTOM_UNITS = {
    "show-custom-systemd-unit",
    "show-custom-launchd-label",
    "ensure-custom-systemd-unit",
}
CONSUMER_IDS = {
    "ensure-disabled-wake-sidecar",
    "ensure-disabled-unknown-key",
    "ensure-unsupported-platform",
    "ensure-unit-not-installed",
    "ensure-already-active",
    "ensure-unit-started",
    "ensure-unit-manager-refused",
    "show-machine",
    "show-session",
    "show-both",
    "show-disabled-wake-sidecar",
    "show-custom-systemd-unit",
}


def needs_uid(setup):
    return setup["platform"] == "darwin" and setup.get("unit_state") != "not-installed"


def run_case(setup, argv, tmp_path, monkeypatch, capsys):
    """Run ``agent-wake`` with ``argv`` against the case's config and fake unit manager."""
    config = tmp_path / "agent-wake.toml"
    config.write_text(fakes.config_text(setup), encoding="utf-8")
    _systemd, label = fakes.units(setup, "agent-wake.service", "agent-wake")
    env = {
        "AGENT_WAKE_CONFIG": str(config),
        "HOME": str(tmp_path),
        "LAUNCH_AGENTS_DIR": str(fakes.launch_agents(setup, tmp_path, label)),
    }
    manager = fakes.FakeUnitManager(setup)
    monkeypatch.setattr(service, "_runtime", lambda: (manager, setup["platform"], env))
    code = cli.main(list(argv))
    return code, capsys.readouterr().out, manager


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_given_each_golden_case_when_agent_wake_runs_it_then_stdout_and_exit_match(
    case, tmp_path, monkeypatch, capsys
):
    if sys.platform == "win32" and needs_uid(case["setup"]):
        pytest.skip(
            "a loaded LaunchAgent case reads os.getuid, which Windows does not have; "
            "launchd cannot arise on Windows"
        )
    code, out, _manager = run_case(
        case["setup"], case["argv"], tmp_path, monkeypatch, capsys
    )

    assert out.encode("utf-8") == (CONTRACT / case["stdout"]).read_bytes()
    assert code == case["exit"]


def test_given_the_manifest_when_read_then_it_covers_every_reason_state_and_custom_unit():
    ids = [case["id"] for case in CASES]
    assert MANIFEST["schema"] == 1
    assert len(ids) == len(set(ids))
    for case in CASES:
        assert ID.fullmatch(case["id"]), case["id"]
        assert case["id"].startswith(("show-", "ensure-")), case["id"]
        assert case["stdout"] == f"{case['id']}.json"
        assert set(case) == {"id", "argv", "stdout", "exit", "setup"}
    reasons = set()
    for case in CASES:
        if case["argv"][1] == "ensure":
            reason = json.loads((CONTRACT / case["stdout"]).read_text())["reason"]
            reasons.add(reason.split(":", 1)[0])
    assert reasons == ENSURE_REASONS
    assert SHOW_STATES | CUSTOM_UNITS | CONSUMER_IDS <= set(ids)
    files = {path.name for path in CONTRACT.glob("*.json")} - {"manifest.json"}
    assert files == {case["stdout"] for case in CASES}


def test_given_a_custom_unit_when_ensure_starts_it_then_the_unit_manager_gets_that_name(
    tmp_path, monkeypatch, capsys
):
    case = next(case for case in CASES if case["id"] == "ensure-custom-systemd-unit")

    _code, _out, manager = run_case(
        case["setup"], case["argv"], tmp_path, monkeypatch, capsys
    )

    assert ["systemctl", "--user", "start", "custom-wake.service"] in manager.calls
    assert all("agent-wake.service" not in call for call in manager.calls)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="launchctl argv carries os.getuid, which Windows does not have",
)
def test_given_a_custom_label_when_ensure_starts_it_then_launchctl_gets_that_label(
    tmp_path, monkeypatch, capsys
):
    case = next(case for case in CASES if case["id"] == "ensure-custom-launchd-label")

    _code, _out, manager = run_case(
        case["setup"], case["argv"], tmp_path, monkeypatch, capsys
    )

    target = f"gui/{service.os.getuid()}/org.example.custom-wake"
    assert ["launchctl", "kickstart", target] in manager.calls
