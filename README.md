# agent-wake

Route events to Claude Code, Codex and agy sessions and wake them, on Linux, macOS and Windows.

agent-wake turns a fact (a message arrived, a task changed, a timer fell due, a hook fired)
into an event addressed to one session, a role, an assignee or a machine. Every wait is a
native kernel wait: inotify on Linux, kqueue on macOS and `ReadDirectoryChangesW` on
Windows. Nothing samples on a timer, and a platform with no native backend raises
`WatchUnavailable` instead of returning a watch that never fires.

Release 0.1.0 ships the leaf engine: event records and their atomic writer, recipient
selectors, persisted deadlines, the intake directory source, the native wait primitives, the
pid liveness probe and the layered dispatch config. The dispatcher, delivery channels, the
fallback monitor and the per-host service follow in later releases.

## Install

agent-wake needs Python 3.11 or newer and is installed with [uv](https://docs.astral.sh/uv/).
Each `vX.Y.Z` tag has a GitHub Release carrying the wheel and the sdist.

As a tool on your PATH, from a tag:

```sh
uv tool install "agent-wake @ git+https://github.com/sergeiwallace/agent-wake@v0.1.0"
agent-wake --version
```

As a library in your project:

```sh
uv add "agent-wake @ git+https://github.com/sergeiwallace/agent-wake@v0.1.0"
```

From a checkout:

```sh
uv sync
uv run agent-wake --version
```

The only runtime dependency is `pywin32`, and only on Windows.

## Commands

| Command | What it does |
|---|---|
| `agent-wake --version` | Print `agent-wake X.Y.Z` and exit 0. Reads and writes no state. |
| `agent-wake events write --root DIR --kind KIND --subject SLUG` | Write one event record for session `SLUG` under `DIR` and print its path. |

`events write` lets a shell script raise an event without importing Python. It writes the
record atomically (a staged file, `fsync`, then a rename into place) as
`DIR/<identity>.json`, where the identity is the SHA-256 of the event's source, key,
revision and target. The record is the sorted, compact JSON of `agent_wake.events.Event`,
with the kind as its `source`, the slug as its `key` and session target, and the current
time as its revision and `observed_at`. Read it back with
`Event.from_record(json.loads(path.read_bytes()))`.

`KIND` must match `[A-Za-z0-9_-]+` and `SLUG` must match `[A-Za-z0-9][A-Za-z0-9_-]*`. Any
other value exits 2 with `agent-wake: invalid kind: ...` or `agent-wake: invalid subject: ...`
on stderr and writes nothing. A record that cannot be written exits 1. A usage error exits 2.

```sh
$ agent-wake events write --root events --kind task-change --subject session-a
events/<identity>.json
```

## The intake record contract, `agent-wake/intake/1`

Hooks raise lifecycle events by dropping one small file into an intake directory, which
`agent_wake.sources.watch.IntakeSource` watches. The format is version 1 and stays byte for
byte stable.

A record is one line of at most 512 bytes, ending in a single newline:

```text
1 <kind> <session_id> <slug> <epoch>[ <args>]
```

| Field | Pattern | Meaning |
|---|---|---|
| `1` | literal | The format version. |
| `kind` | `[A-Za-z0-9_-]+` | The event kind, such as `stop`, `user-prompt` or `poke`. |
| `session_id` | `[A-Za-z0-9_-]+` | The client's own session id. |
| `slug` | `[A-Za-z0-9][A-Za-z0-9_-]*` | The session the event is for. |
| `epoch` | `[0-9]+` | Seconds since the epoch when the fact happened. |
| `args` | `[A-Za-z0-9_=,:-]+` | Optional comma-separated metadata: `turn=N`, `seq=N` (up to 18 digits each) and `trigger=auto` or `trigger=manual`. |

The source reads a record into an `Event` with `source` = kind, `revision` = epoch,
`observed_at` = epoch, a session target of slug and session id, `requires_action` true only
for `poke`, `turn_generation` from `turn=`, `lifecycle_sequence` from `seq=` and
`disposition_hint` from `trigger=`. Its key is the digest of the session id, kind, epoch and
args, so a repeated record is the same event.

A producer writes a record in one of two ways: it closes a complete file in the directory,
or it renames a completed staging file into it. Names that start with `.` are ignored. A
file whose name ends in `.poke-batch` instead holds JSON, `{"schema": 1, "rows": [...]}`, of
at most 1 MiB, where every row is a `poke` record line for a different session.

The source claims a record by renaming it to `.claimed-<uuid>.<name>` before reading it, and
deletes it only after the event has been handed off durably. A producer may write a new
record under the same public name at any time. An invalid record moves to `rejected/`, and a
record left incomplete and unchanged for 60 seconds is quarantined there too.

## Python API

| Module | What it holds |
|---|---|
| `agent_wake.events` | `Event`, `write_record`, `digest`, `sync_directory` and the lifecycle kind sets. |
| `agent_wake.targets` | `SessionRef` and the `SessionTarget`, `RoleTarget`, `AssigneeTarget` and `MachineTarget` selectors. |
| `agent_wake.deadlines` | `DeadlineSet` and `PersistentDeadlineSet`, one-shot deadlines armed only by an event. |
| `agent_wake.sources.watch` | `IntakeSource`, `native_watch` and `WatchUnavailable`. |
| `agent_wake.source`, `agent_wake.route` | The `EventSource`, `DoorbellHandler` and `Route` extension contracts. |
| `agent_wake.waiting` | `wait_readable`, `wait_handles`, `ReadableWaiter`, `WakeSignal` and `WatchFd`. |
| `agent_wake.liveness` | `pid_state` and `pid_alive`, which never signal the pid on any OS. |
| `agent_wake.config` | `resolve` and the threshold readers for the layered dispatch config. |
| `agent_wake.restore_pack` | The packed cache of ledger rows a restart reads first. |

### Dispatch config

`agent_wake.config.resolve(profile)` reads a tracked TOML profile, then a per-user overlay,
then the file an environment variable names, each layer over the last. The overlay is
`agent-wake/wake-dispatch.toml` under the user config directory (`XDG_CONFIG_HOME`, else
`~/.config`; `%APPDATA%` on Windows), and the variable is `AGENT_WAKE_DISPATCH_CONFIG`. A host
that embeds agent-wake passes its own with `overlay_name=` and `environment_variable=`. The
overlay may set only `[dispatch]`, `[producers]`, `[cutover]` and `[event_wake]` keys from a
fixed list, and a bad overlay raises `ValueError("invalid-wake-overlay")` without echoing its
contents. [`examples/agent-wake.toml`](examples/agent-wake.toml) is a template profile holding
every default.

## Releasing

Bump `version` in `pyproject.toml`, merge it, then push a tag `v` plus that version. The
release workflow checks that the tag matches the version, runs the whole ci workflow on the
tagged commit, builds the wheel and sdist with `uv build`, checks their names, and attaches
both to a GitHub Release. Nothing signs the tag or the release.

The same workflow publishes those files to PyPI through trusted publishing once the
repository variable `PYPI_PUBLISH` is `true`. Until the `agent-wake` project and its trusted
publisher are registered on PyPI, leave the variable unset and that job is skipped.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
