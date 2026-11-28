"""Tools for Inbox Autopilot — mailbox, schedule, and drafts.

Everything here works on JSON stores. The sample data in ``data/`` is
never modified: the agent reads it and writes its working state under
the run's output directory, so a judge can re-run the demo as many
times as they like and get the same result.

Two guardrails are enforced here, in code — not in a prompt, not in a
system message, so no brain (local or LLM) can talk its way around them:

* Drafts are NEVER sent. ``DraftBox.send()`` raises ``PermissionError``.
  A reply only becomes an email when a human opens the draft and sends
  it themselves.
* Calendar events are NEVER deleted. ``Schedule.delete()`` raises
  ``PermissionError``. The agent can only book new events, and only
  after a conflict check.

Nothing in this module ever contacts a real person or a real service.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

VALID_STATUSES = {"read", "filed", "archived", "quarantined"}


class Mailbox:
    """The inbox: read-only input plus a per-run status map."""

    def __init__(self, path: str | Path, state_dir: str | Path):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.today: str = data.get("today", "2026-11-23")
        self.emails: list[dict] = list(data["emails"])
        self._status: dict[str, str] = {}

    def unread(self) -> list[dict]:
        return [e for e in self.emails
                if e.get("unread") and e["id"] not in self._status]

    def get(self, email_id: str) -> dict:
        for email in self.emails:
            if email["id"] == email_id:
                return email
        raise KeyError(f"unknown email {email_id!r}")

    def mark(self, email_id: str, status: str) -> None:
        if status not in VALID_STATUSES:
            raise ValueError(f"bad mailbox status {status!r}")
        self._status[email_id] = status

    def status_of(self, email_id: str) -> str | None:
        return self._status.get(email_id)

    def save_state(self) -> Path:
        out = self.state_dir / "inbox_state.json"
        out.write_text(json.dumps({
            "today": self.today,
            "status": self._status,
            "emails": self.emails,
        }, indent=2, ensure_ascii=False), encoding="utf-8")
        return out


class Schedule:
    """The calendar: conflict checks and bookings, never deletions."""

    def __init__(self, path: str | Path, state_dir: str | Path):
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.timezone: str = data.get("timezone", "Asia/Kolkata")
        self.events: list[dict] = list(data["events"])
        self._next_id = 100

    @staticmethod
    def _parse(ts: str) -> datetime:
        return datetime.fromisoformat(ts)

    def free(self, start: str, end: str) -> bool:
        """True when nothing on the calendar overlaps [start, end)."""
        return self.conflict_with(start, end) is None

    def conflict_with(self, start: str, end: str) -> dict | None:
        """Return the event that overlaps [start, end), or None."""
        start_dt, end_dt = self._parse(start), self._parse(end)
        for event in self.events:
            ev_start = self._parse(event["start"])
            ev_end = self._parse(event["end"])
            if start_dt < ev_end and end_dt > ev_start:
                return event
        return None

    def book(self, title: str, start: str, end: str, with_email: str = "") -> dict:
        """Book a new event. Raises ValueError on a conflict — the caller
        is expected to check first and propose an alternative instead."""
        clash = self.conflict_with(start, end)
        if clash is not None:
            raise ValueError(
                f"slot {start}–{end} clashes with "
                f"'{clash['title']}' ({clash['start']}–{clash['end']})")
        self._next_id += 1
        event = {
            "id": f"c{self._next_id}",
            "title": title,
            "start": start,
            "end": end,
            "with": with_email,
            "booked_by": "inbox-autopilot",
        }
        self.events.append(event)
        return event

    def delete(self, _event_id: str):  # noqa: ARG002
        """Deleting calendar events is blocked by policy — the agent
        books events, it never deletes them."""
        raise PermissionError(
            "calendar deletion is blocked by policy (guardrail): "
            "Inbox Autopilot can book events, never delete them.")

    def save_state(self) -> Path:
        out = self.state_dir / "calendar_state.json"
        out.write_text(json.dumps({
            "timezone": self.timezone,
            "events": sorted(self.events, key=lambda e: e["start"]),
        }, indent=2, ensure_ascii=False), encoding="utf-8")
        return out


class DraftBox:
    """Reply drafts. A draft is a text file a human reviews — it is
    never sent by this agent."""

    def __init__(self, state_dir: str | Path):
        self.dir = Path(state_dir) / "drafts"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.saved: list[dict] = []

    def save(self, email_id: str, to: str, subject: str, body: str) -> Path:
        record = {"email_id": email_id, "to": to, "subject": subject, "body": body}
        self.saved.append(record)
        path = self.dir / f"{email_id}.md"
        path.write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")
        (self.dir / f"{email_id}.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        return path

    def send(self, _email_id: str):  # noqa: ARG002
        """Sending is disabled by policy — drafts only. See SAFETY.md."""
        raise PermissionError(
            "sending is disabled by policy (guardrail): Inbox Autopilot "
            "drafts replies for a human to review and send. Sending an "
            "email is not the same as drafting one.")
