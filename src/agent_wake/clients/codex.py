"""Codex delivery via a host-configured non-turn queue command."""

import subprocess

from . import ClientInfo, Delivery, _text


class CodexQueueSurface:
    name = "codex-queue"
    needs_turn = False
    needs_pane = False
    at_most_once = True

    def __init__(self, argv):
        if (
            not isinstance(argv, list)
            or not argv
            or not all(isinstance(arg, str) and arg and "\0" not in arg for arg in argv)
        ):
            raise ValueError("invalid Codex queue_command")
        self.argv = tuple(argv)

    def deliver(self, session, items):
        if not session.session_id:
            return Delivery("refused", cause="no-thread-id")
        try:
            completed = subprocess.run(
                [*self.argv, session.session_id],
                input=_text(items),
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
        except OSError:
            return Delivery("refused", cause="queue-command-unavailable")
        except subprocess.TimeoutExpired:
            return Delivery("unknown", cause="queue-command-timeout")
        if completed.returncode:
            return Delivery("refused", cause="queue-command-refused")
        return Delivery("queued", ref=completed.stdout.strip() or None)


class CodexAdapter:
    name = "codex"

    def __init__(self, config, _root=None):
        argv = config.get("queue_command")
        self.queue = CodexQueueSurface(argv) if argv is not None else None
        self.version = config.get("version")

    def detect(self, session):
        cause = None
        if self.queue is None:
            cause = "no-codex-channel"
        elif not session.session_id:
            cause = "no-thread-id"
        return ClientInfo(
            self.version, frozenset({"queue"}) if cause is None else frozenset(), cause
        )

    def surfaces(self, info):
        return (
            (self.queue,)
            if self.queue is not None and "queue" in info.capabilities
            else ()
        )
