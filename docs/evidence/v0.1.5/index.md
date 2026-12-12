# Fallback CLI terminal evidence

These screens render output captured from the installed `agent-wake` 0.1.5 command on
a Linux pseudo-terminal. The scratch state held a fake mail provider, a queue script
that printed a fixed receipt, and a stub pane driver. The exit annotations are the
statuses returned by the terminal processes.

| Screen | States exercised |
|---|---|
| [Help and usage](01-usage.png) | Version, fallback help, both subcommand help screens, missing root |
| [Healthy idle](02-idle.png) | One-shot run and read-only status with a healthy event path |
| [Queue and recovery](03-queue.png) | Queue acceptance, expiry, the next surface delivering, fallback-off |
| [Uncovered session](04-coverage.png) | Missing Codex queue, observed but uncovered item, missing adapter |
| [Pause](05-pause.png) | Active pause, expired pause, invalid pause |
| [Host lock](06-lock.png) | Foreground run, silent second-run exit, Ctrl-C |
| [Errors](07-errors.png) | State root unavailable, conflicting provider distributions |
