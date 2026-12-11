"""The per-host wake service: read its config, report its unit and start it.

``agent-wake service show|ensure|watch`` is the command a launcher runs before it starts a
session. ``ensure`` starts an installed systemd user unit or LaunchAgent and never installs,
renders or removes one. A host replaces the file config by registering entry points in the
``agent_wake.service`` group: ``provider`` returns ``(host, ServiceConfig, ServiceUnits)`` and
``session-watch`` runs the foreground per-session watcher as ``(host, slug) -> int``.
"""

import argparse
import json
import os
import platform as platform_module
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

from .config import overlay_path

KNOWN_ACTIONS = frozenset({"wake", "launch", "restart"})
KNOWN_MODES = frozenset({"machine", "session", "both"})
_KEYS = frozenset({"enabled", "mode", "boot", "actions"})
_UNIT_KEYS = ("systemd_unit", "launchd_label")
GROUP = "agent_wake.service"
PROVIDER = "provider"
SESSION_WATCH = "session-watch"
CONFIG_NAME = "agent-wake/agent-wake.toml"
ENVIRONMENT_VARIABLE = "AGENT_WAKE_CONFIG"
TABLE = "service"
SLUG_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
DISABLED = "wake-sidecar-disabled"
Runner = Callable[..., Any]


@dataclass(frozen=True)
class ServiceConfig:
    enabled: bool
    mode: str
    boot: bool
    actions: tuple[str, ...]
    source: str
    disabled_reason: str | None = None


@dataclass(frozen=True)
class ServiceUnits:
    systemd_unit: str
    launchd_label: str


DEFAULT_UNITS = ServiceUnits("agent-wake.service", "agent-wake")


def _disabled(reason, source, default_units):
    config = ServiceConfig(False, "machine", False, (), source, reason)
    return config, default_units


def load_service(  # noqa: C901 - one refusal per named key
    table: Mapping[str, Any] | None,
    *,
    prefix: str,
    source: str,
    default_units: ServiceUnits,
    unit_keys: bool = True,
) -> tuple[ServiceConfig, ServiceUnits]:
    """Load one service table, refusing the whole table on its first invalid key."""
    if table is None:
        return ServiceConfig(True, "machine", False, ("wake",), source), default_units
    if not isinstance(table, Mapping):
        return _disabled(f"malformed:{prefix}", source, default_units)

    known = _KEYS | frozenset(_UNIT_KEYS) if unit_keys else _KEYS
    for key in sorted(table):
        if key not in known:
            return _disabled(f"unknown-key:{prefix}.{key}", source, default_units)
    for key in ("enabled", "boot"):
        if key in table and not isinstance(table[key], bool):
            return _disabled(f"malformed:{prefix}.{key}", source, default_units)

    mode = table.get("mode", "machine")
    if mode not in KNOWN_MODES:
        return _disabled(f"malformed:{prefix}.mode", source, default_units)
    actions = table.get("actions", ["wake"])
    if (
        not isinstance(actions, list)
        or not all(isinstance(action, str) for action in actions)
        or not set(actions) <= KNOWN_ACTIONS
        or len(set(actions)) != len(actions)
    ):
        return _disabled(f"malformed:{prefix}.actions", source, default_units)
    for key in _UNIT_KEYS:
        if key in table and not (isinstance(table[key], str) and table[key]):
            return _disabled(f"malformed:{prefix}.{key}", source, default_units)

    if not table.get("enabled", False):
        return _disabled(DISABLED, source, default_units)
    units = ServiceUnits(
        table.get("systemd_unit", default_units.systemd_unit),
        table.get("launchd_label", default_units.launchd_label),
    )
    config = ServiceConfig(True, mode, table.get("boot", False), tuple(actions), source)
    return config, units


def _run(runner, argv):
    return runner(argv, capture_output=True, text=True, check=False)


def _platform(value):
    if value.startswith("linux"):
        return "systemd"
    if value == "darwin":
        return "launchd"
    return "none"


def _systemd_state(runner, unit):
    loaded = _run(
        runner,
        ["systemctl", "--user", "show", unit, "--property=LoadState", "--value"],
    )
    installed = loaded.returncode == 0 and loaded.stdout.strip() == "loaded"
    if not installed:
        return False, False, False
    active = _run(runner, ["systemctl", "--user", "is-active", "--quiet", unit])
    enabled = _run(runner, ["systemctl", "--user", "is-enabled", "--quiet", unit])
    return True, active.returncode == 0, enabled.returncode == 0


def _launchd_state(runner, env, label):
    home = Path(env.get("HOME") or Path.home())
    plist = (
        Path(env.get("LAUNCH_AGENTS_DIR") or home / "Library/LaunchAgents")
        / f"{label}.plist"
    )
    if not plist.is_file():
        return False, False, False, str(plist)
    state = _run(runner, ["launchctl", "print", f"gui/{os.getuid()}/{label}"])
    active = state.returncode == 0 and "state = running" in state.stdout
    return True, active, True, str(plist)


def show(
    host: str,
    config: ServiceConfig,
    units: ServiceUnits,
    *,
    runner: Runner = subprocess.run,
    platform: str = sys.platform,
    env: Mapping[str, str] = os.environ,
) -> dict[str, Any]:
    """The service's config and its unit's state, as ``show --json`` prints them."""
    manager = _platform(platform)
    unit = ""
    active = None
    boot_managed = None
    if manager == "systemd":
        unit = units.systemd_unit
        _installed, active, boot_managed = _systemd_state(runner, unit)
    elif manager == "launchd":
        unit = units.launchd_label
        _installed, active, boot_managed, _plist = _launchd_state(runner, env, unit)
    return {
        "host": host,
        "enabled": config.enabled,
        "mode": config.mode,
        "boot": config.boot,
        "actions": list(config.actions),
        "disabled_reason": config.disabled_reason,
        "unit": unit,
        "platform": manager,
        "active": active,
        "boot_managed": boot_managed,
    }


def _launchd_start(runner, unit, plist):
    target = f"gui/{os.getuid()}/{unit}"
    if _run(runner, ["launchctl", "enable", target]).returncode != 0:
        return None
    printed = _run(runner, ["launchctl", "print", target])
    argv = (
        ["launchctl", "kickstart", target]
        if printed.returncode == 0
        else ["launchctl", "bootstrap", f"gui/{os.getuid()}", plist]
    )
    return _run(runner, argv)


def ensure(
    config: ServiceConfig,
    units: ServiceUnits,
    *,
    runner: Runner = subprocess.run,
    platform: str = sys.platform,
    env: Mapping[str, str] = os.environ,
) -> tuple[dict[str, str], int]:
    """Start the installed unit when it is not running; return the result and exit code."""
    manager = _platform(platform)
    unit = {"systemd": units.systemd_unit, "launchd": units.launchd_label}.get(
        manager, ""
    )
    if not config.enabled:
        reason = config.disabled_reason or "disabled"
        return {"action": "skipped", "reason": reason, "unit": unit}, 0
    if manager == "none":
        return {"action": "skipped", "reason": "unsupported-platform", "unit": unit}, 0
    if manager == "systemd":
        installed, active, _boot_managed = _systemd_state(runner, unit)
    else:
        installed, active, _boot_managed, plist = _launchd_state(runner, env, unit)
    if not installed:
        return {"action": "skipped", "reason": "unit-not-installed", "unit": unit}, 0
    if active:
        return {"action": "none", "reason": "already-active", "unit": unit}, 0
    if manager == "systemd":
        started = _run(runner, ["systemctl", "--user", "start", unit])
    else:
        started = _launchd_start(runner, unit, plist)
    if started is not None and started.returncode == 0:
        return {"action": "started", "reason": "unit-started", "unit": unit}, 0
    return {"action": "failed", "reason": "unit-manager-refused", "unit": unit}, 1


class RegistrationConflict(Exception):
    """Two distributions register one entry-point name in the service group."""


def registered(group=GROUP):
    """The service group's entry points by name, refusing a name two distributions claim."""
    found = {}
    for point in entry_points(group=group):
        if point.name in found:
            first = found[point.name]
            names = sorted(_distribution(item) for item in (first, point))
            raise RegistrationConflict(
                f"{group}:{point.name} is registered by both {names[0]} and {names[1]}"
            )
        found[point.name] = point
    return found


def _distribution(point):
    dist = getattr(point, "dist", None)
    return dist.name if dist is not None else point.value


def config_path(explicit=None, env=None):
    """``--config``, else ``AGENT_WAKE_CONFIG``, else the file under the user config directory."""
    env = os.environ if env is None else env
    if explicit:
        return Path(explicit)
    if env.get(ENVIRONMENT_VARIABLE):
        return Path(env[ENVIRONMENT_VARIABLE])
    return overlay_path(env, name=CONFIG_NAME)


def load_file(path):
    """The ``[service]`` table of ``path``, or a disabled config when it cannot be read."""
    source = str(path)
    try:
        document = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        document = {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        reason = f"config-unreadable (config file {path} could not be read: {exc})"
        return _disabled(reason, source, DEFAULT_UNITS)
    return load_service(
        document.get(TABLE),
        prefix=TABLE,
        source=source,
        default_units=DEFAULT_UNITS,
    )


def _watch(host, slug, config, watcher, prefix):
    if not SLUG_PATTERN.fullmatch(slug):
        print("invalid --session slug", file=sys.stderr)
        return 2
    reason = config.disabled_reason
    if reason and reason != DISABLED:
        if reason.startswith("config-unreadable"):
            reason = f"config-unreadable: {prefix}" if prefix else "config-unreadable"
        print(reason, file=sys.stderr)
        return 2
    if not config.enabled or config.mode == "machine":
        return 0
    if watcher is None:
        print(
            f"agent-wake: no session watcher: no {GROUP}:{SESSION_WATCH} entry point "
            "is registered",
            file=sys.stderr,
        )
        return 2
    try:
        return int(watcher(host, slug))
    except KeyboardInterrupt:
        return 0


def _commands(parser):
    commands = parser.add_subparsers(
        dest="service_command", metavar="ACTION", required=True
    )
    show_parser = commands.add_parser("show", help="print the service config and unit")
    show_parser.add_argument("--host")
    show_parser.add_argument("--json", action="store_true", required=True)
    ensure_parser = commands.add_parser("ensure", help="start the installed unit")
    ensure_parser.add_argument("--json", action="store_true")
    watch_parser = commands.add_parser("watch", help="run one session's watcher")
    watch_parser.add_argument("--session", required=True)
    for each in (show_parser, ensure_parser, watch_parser):
        each.add_argument("--config", help=f"config file, else ${ENVIRONMENT_VARIABLE}")
    return parser


def add_parser(commands):
    """Attach ``service`` to the ``agent-wake`` subcommands."""
    return _commands(
        commands.add_parser(
            "service",
            help="show, start or watch the per-host wake service",
            description="Show, start or watch the per-host wake service.",
        )
    )


def _runtime():
    return subprocess.run, sys.platform, os.environ


def run(args) -> int:
    """Run a parsed ``service`` subcommand."""
    runner, platform_value, env = _runtime()
    try:
        points = registered()
    except RegistrationConflict as exc:
        print(f"agent-wake: {exc}", file=sys.stderr)
        return 2
    if PROVIDER in points:
        host, config, units = points[PROVIDER].load()()
        prefix = ""
    else:
        host = platform_module.node()
        config, units = load_file(config_path(args.config, env))
        prefix = TABLE
    if args.service_command == "watch":
        watcher = points[SESSION_WATCH].load() if SESSION_WATCH in points else None
        return _watch(host, args.session, config, watcher, prefix)
    if args.service_command == "show":
        payload = show(
            args.host or host,
            config,
            units,
            runner=runner,
            platform=platform_value,
            env=env,
        )
        code = 0
    else:
        payload, code = ensure(
            config, units, runner=runner, platform=platform_value, env=env
        )
    print(json.dumps(payload, sort_keys=True))
    return code


def main(argv: list[str] | None = None) -> int:
    """``agent-wake service`` on its own: ``argv`` is what follows ``service``."""
    return run(
        _commands(argparse.ArgumentParser(prog="agent-wake service")).parse_args(argv)
    )
