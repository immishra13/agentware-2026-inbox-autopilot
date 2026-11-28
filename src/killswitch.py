"""Kill switch for Inbox Autopilot.

An agent that cannot be stopped is not an agent you would leave running
unattended. This module is the stop button, and it has four independent
triggers — any one of them halts the agent:

1. STOP file — create a file called ``STOP`` in the run directory
   (``touch out/STOP``), before or during a run.
2. Environment variable — set ``INBOX_AUTOPILOT_STOP`` to any value.
3. Signal — Ctrl-C (SIGINT) or SIGTERM. The handler only records that a
   signal arrived; the agent finishes the tool call it is already inside
   and then halts cleanly. Stopping is never a crash.
4. Action budget — ``--max-actions N`` (default 50). The run halts once
   N actions have been taken, even if the goal is unfinished.

How it is used: the agent calls :meth:`StopSwitch.check` before EVERY
action. When a trigger is active, ``check`` raises
:class:`StopTriggered`, the agent cancels whatever is still pending,
records the halt in the trace, and exits with status ``"stopped"`` —
never mid-write, never with a half-saved draft.
"""

from __future__ import annotations

import os
import signal
from pathlib import Path


class StopTriggered(Exception):
    """Raised when any kill-switch trigger fires."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class StopSwitch:
    def __init__(self, run_dir: str | Path, max_actions: int = 50):
        self.run_dir = Path(run_dir)
        self.stop_file = self.run_dir / "STOP"
        self.max_actions = max_actions
        self.actions_taken = 0
        self._signal: str | None = None
        self._armed = False

    def arm(self) -> None:
        """Install SIGINT/SIGTERM handlers. Best effort — if signals are
        unavailable (e.g. not the main thread), the file, env-var and
        budget triggers still work."""
        if self._armed:
            return
        self._armed = True
        try:
            signal.signal(signal.SIGINT, self._on_signal)
            signal.signal(signal.SIGTERM, self._on_signal)
        except (ValueError, OSError):
            pass

    def _on_signal(self, signum: int, _frame) -> None:  # noqa: ARG002
        self._signal = "SIGINT" if signum == signal.SIGINT else "SIGTERM"

    def trigger_via_file(self) -> Path:
        """Create the STOP file (what an operator or a test does)."""
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.stop_file.write_text("stop\n", encoding="utf-8")
        return self.stop_file

    def check(self, step: str = "") -> None:
        """Raise StopTriggered if any trigger is active."""
        where = f" before {step}" if step else ""
        if self._signal is not None:
            raise StopTriggered(f"signal {self._signal} received{where}")
        if os.environ.get("INBOX_AUTOPILOT_STOP"):
            raise StopTriggered(f"INBOX_AUTOPILOT_STOP env var is set{where}")
        if self.stop_file.exists():
            raise StopTriggered(f"STOP file present at {self.stop_file}{where}")
        if self.actions_taken >= self.max_actions:
            raise StopTriggered(
                f"action budget exhausted "
                f"({self.actions_taken}/{self.max_actions}){where}")

    def record_action(self) -> None:
        self.actions_taken += 1

    def discard_pending(self, pending: list) -> list:
        """Cancel everything still queued; return it for the trace."""
        cancelled = list(pending)
        pending.clear()
        return cancelled
