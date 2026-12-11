"""A fake systemd and launchd for the service tests, driven by a case's ``setup``.

``setup`` keys: ``platform`` (``linux``, ``darwin`` or ``win32``), ``service`` (the
``[service]`` table, or null for none), ``unit_state`` (``not-installed``, ``inactive``,
``active``, or ``unloaded`` for a LaunchAgent whose plist exists but is not loaded),
``boot_managed`` (whether ``systemctl is-enabled`` succeeds), ``enable`` and ``start``
(``ok`` or ``refused``, for ``launchctl enable`` and the start command).
"""

import subprocess
from pathlib import Path

HOST = "golden-host"


class FakeUnitManager:
    def __init__(self, setup):
        self.state = setup.get("unit_state", "not-installed")
        self.boot_managed = setup.get("boot_managed", False)
        self.enable = setup.get("enable", "ok")
        self.start = setup.get("start", "ok")
        self.calls = []

    def _done(self, argv, code, stdout=""):
        return subprocess.CompletedProcess(argv, code, stdout, "")

    def __call__(self, argv, **_kwargs):
        self.calls.append(list(argv))
        tool, verb = argv[0], argv[2] if argv[0] == "systemctl" else argv[1]
        installed = self.state != "not-installed"
        if tool == "systemctl":
            if verb == "show":
                return self._done(argv, 0, "loaded\n" if installed else "not-found\n")
            if verb == "is-active":
                return self._done(argv, 0 if self.state == "active" else 3)
            if verb == "is-enabled":
                return self._done(argv, 0 if self.boot_managed else 1)
            return self._done(argv, 0 if self.start == "ok" else 1)
        if verb == "print":
            if self.state == "active":
                return self._done(argv, 0, "state = running\n")
            if self.state == "inactive":
                return self._done(argv, 0, "state = waiting\n")
            return self._done(argv, 113)
        if verb == "enable":
            return self._done(argv, 0 if self.enable == "ok" else 1)
        return self._done(argv, 0 if self.start == "ok" else 1)


def units(setup, default_systemd, default_launchd):
    """The unit names a case's table selects, the defaults when it names none."""
    table = setup.get("service")
    table = table if isinstance(table, dict) else {}
    return (
        table.get("systemd_unit", default_systemd),
        table.get("launchd_label", default_launchd),
    )


def launch_agents(setup, root, label):
    """A LaunchAgents directory under ``root`` holding the plist when the case installs it."""
    directory = Path(root) / "LaunchAgents"
    directory.mkdir(parents=True, exist_ok=True)
    if setup.get("unit_state", "not-installed") != "not-installed":
        (directory / f"{label}.plist").write_text("fixture\n", encoding="utf-8")
    return directory


def _value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(value, list):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    return str(value)


def config_text(setup):
    """The config file a case's ``service`` value spells."""
    table = setup.get("service")
    if table is None:
        return ""
    if not isinstance(table, dict):
        return f"service = {_value(table)}\n"
    return "[service]\n" + "".join(
        f"{key} = {_value(value)}\n" for key, value in table.items()
    )
