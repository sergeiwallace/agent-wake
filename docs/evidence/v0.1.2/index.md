# agent-wake 0.1.2: `agent-wake service` in a real terminal

The release was installed into a fresh empty directory with
`uv tool install 'agent-wake @ git+https://github.com/sergeiwallace/agent-wake@v0.1.2'`,
with `UV_TOOL_DIR` and `UV_TOOL_BIN_DIR` both inside that directory. Each state below was then
run with that install's `agent-wake` in one tmux pane on Linux, with a minimal environment, the
prompt `PS1='$ '` and a scratch config file named by `AGENT_WAKE_CONFIG`. No provider or session
watcher entry point was registered. The config never named a unit installed on the machine,
so `ensure` started nothing.

Each `.txt` file is the pane as `tmux capture-pane -e -p` printed it, colour escapes included.
Each `.png` is that transcript drawn by [`render.py`](render.py)
(`uv run --no-project --with pillow python render.py <png> <txt>`).

| State | Command | Exit | Transcript | Image |
|---|---|---|---|---|
| Installed version | `agent-wake --version` | 0 | [version.txt](version.txt) | ![version](version.png) |
| `show`, enabled machine config | `agent-wake service show --json --host demo-host` | 0 | [show-enabled.txt](show-enabled.txt) | ![show-enabled](show-enabled.png) |
| `ensure`, enabled, custom unit not installed | `agent-wake service ensure --json` | 0 | [ensure-unit-not-installed.txt](ensure-unit-not-installed.txt) | ![ensure-unit-not-installed](ensure-unit-not-installed.png) |
| `show`, disabled config | `agent-wake service show --json --host demo-host` | 0 | [show-disabled.txt](show-disabled.txt) | ![show-disabled](show-disabled.png) |
| `ensure`, disabled config | `agent-wake service ensure --json` | 0 | [ensure-disabled.txt](ensure-disabled.txt) | ![ensure-disabled](ensure-disabled.png) |
| `show`, refused config (unknown key) | `agent-wake service show --json --host demo-host` | 0 | [show-refused-unknown-key.txt](show-refused-unknown-key.txt) | ![show-refused-unknown-key](show-refused-unknown-key.png) |
| `ensure`, refused config (unknown key) | `agent-wake service ensure --json` | 0 | [ensure-refused-unknown-key.txt](ensure-refused-unknown-key.txt) | ![ensure-refused-unknown-key](ensure-refused-unknown-key.png) |
| `watch`, machine mode | `agent-wake service watch --session session-a` | 0 | [watch-machine-mode.txt](watch-machine-mode.txt) | ![watch-machine-mode](watch-machine-mode.png) |
| `watch`, session mode, no session watcher | `agent-wake service watch --session session-a` | 2 | [watch-no-session-watcher.txt](watch-no-session-watcher.txt) | ![watch-no-session-watcher](watch-no-session-watcher.png) |
| `watch`, invalid slug | `agent-wake service watch --session ../escape` | 2 | [watch-invalid-slug.txt](watch-invalid-slug.txt) | ![watch-invalid-slug](watch-invalid-slug.png) |
| `watch`, refused config (unknown key) | `agent-wake service watch --session session-a` | 2 | [watch-refused-unknown-key.txt](watch-refused-unknown-key.txt) | ![watch-refused-unknown-key](watch-refused-unknown-key.png) |
| Usage error (`show` without `--json`) | `agent-wake service show` | 2 | [usage-error.txt](usage-error.txt) | ![usage-error](usage-error.png) |

States not shown here need a unit manager in a given state: `already-active`, `unit-started`
and `unit-manager-refused` would start or touch a real unit, and `unsupported-platform` needs a
machine with no systemd or launchd. The golden contract cases under
[`tests/contract/service_port/`](../../../tests/contract/service_port/manifest.json) cover them
on Linux, macOS and Windows CI.

## Reviewer verdict

Reviewer: the coordinator session for this release, which did not build or run the stage; Claude Opus 5.5, 2026-12-11. I read every image. Each shows only the neutral prompt, relative config names and a placeholder host. Each output and exit code matches the frozen command table: show 0, ensure 0 for unit-not-installed, disabled and unknown-key, watch 0 in machine mode and 2 with no session watcher, an invalid slug or a refused table, and a usage error 2. No real unit was started. The states that need a live unit in a given condition (already-active, unit-started, unit-manager-refused, unsupported-platform) are covered by the contract golden cases in CI, not by images. Verdict: PASS for P1.19.
