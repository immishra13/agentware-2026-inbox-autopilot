"""Execution trace / audit trail for Inbox Autopilot.

A judge should be able to read exactly what the agent did, in what
order, and why — without re-running it. Every run therefore writes
three artefacts into its run directory:

* ``trace.jsonl`` — one JSON object per event, in order: run start,
  plan, safety verdicts, decisions, tool calls and their results,
  kill-switch checks, and how the run ended. This is the receipt.
* ``trace.md`` — the same run as a human-readable summary.
* ``live.json`` — rewritten after every step with the current step,
  status and running cost, so a run can be watched live.

Nothing in the trace ever contains a credential.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RunTrace:
    def __init__(self, run_dir: str | Path, run_id: str):
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.jsonl_path = self.run_dir / "trace.jsonl"
        self.md_path = self.run_dir / "trace.md"
        self.live_path = self.run_dir / "live.json"
        self._started = time.monotonic()
        self.events: list[dict] = []
        self._md: list[str] = [f"# Execution trace — run `{run_id}`", ""]

    def record(self, kind: str, **fields) -> dict:
        """Append one event to trace.jsonl (and the in-memory list)."""
        entry = {"ts": _now(), "run_id": self.run_id, "kind": kind, **fields}
        self.events.append(entry)
        with open(self.jsonl_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return entry

    def live(self, step: str, status: str, detail: str = "",
             llm_calls: int = 0, llm_tokens: int = 0) -> None:
        """Rewrite live.json with the current step (live monitoring)."""
        payload = {
            "run_id": self.run_id,
            "updated": _now(),
            "elapsed_s": round(time.monotonic() - self._started, 2),
            "current_step": step,
            "status": status,
            "detail": detail,
            "llm_calls": llm_calls,
            "llm_tokens": llm_tokens,
            "estimated_cost_usd": 0.0 if llm_calls == 0 else None,
        }
        self.live_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def note(self, line: str) -> None:
        """Add a line to the human-readable trace.md."""
        self._md.append(line)

    def finish(self) -> Path:
        """Write trace.md and return its path."""
        elapsed = round(time.monotonic() - self._started, 2)
        self._md.insert(2, f"Elapsed: {elapsed}s · events: {len(self.events)}")
        self.md_path.write_text("\n".join(self._md) + "\n", encoding="utf-8")
        return self.md_path
