"""The autonomous loop for Inbox Autopilot.

Given a goal, the agent:

1. Loads the inbox + calendar and builds a plan — one step per unread
   email, in the order they arrived.
2. For each email, in order:
     a. runs the prompt-injection guard on the body — hostile mail is
        quarantined and NEVER acted on;
     b. classifies it (MEETING / REPLY / FYI / ARCHIVE);
     c. acts: drafts a reply, books a meeting (conflict-checked),
        proposes an alternative when the requested slot is busy,
        files, or archives — with a kill-switch check before EVERY
        action.
3. Writes the execution trace, a live status file, and a summary.

The agent never sends an email and never deletes a calendar event —
both are blocked in code (tools.py). It only drafts and books.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from src.brain import Brain, parse_meeting_request
from src.killswitch import StopSwitch, StopTriggered
from src.llm import build_client
from src.safety import scan
from src.tools import DraftBox, Mailbox, Schedule
from src.trace import RunTrace


def _day_label(day: date) -> str:
    return day.strftime("%A %-d %b %Y")


def _time_label(moment) -> str:
    return moment.strftime("%-I:%M %p")


class Autopilot:
    def __init__(self, inbox_path: str, calendar_path: str, out_dir: str,
                 goal: str, max_actions: int = 50, dry_run: bool = False,
                 today: str | None = None):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.goal = goal
        self.dry_run = dry_run
        self.today = date.fromisoformat(today) if today else date(2026, 11, 23)
        self.mailbox = Mailbox(inbox_path, self.out_dir)
        self.schedule = Schedule(calendar_path, self.out_dir)
        self.drafts = DraftBox(self.out_dir)
        self.trace = RunTrace(self.out_dir, run_id=self.out_dir.name)
        self.stop = StopSwitch(self.out_dir, max_actions=max_actions)
        self.llm = build_client()
        self.brain = Brain(llm=self.llm, today=self.today)
        self.counts = {"processed": 0, "drafts": 0, "booked": 0,
                       "filed": 0, "archived": 0, "quarantined": 0}
        self.stopped = False
        self.stop_reason = ""

    # -- live monitor ---------------------------------------------------
    def _announce(self, step: str, status: str, detail: str = "") -> None:
        clock = datetime.now().strftime("%H:%M:%S")
        calls = self.llm.calls if self.llm else 0
        tokens = self.llm.total_tokens if self.llm else 0
        print(f"[{clock}] {step:<28} {status:<10} {detail}", flush=True)
        self.trace.live(step, status, detail,
                        llm_calls=calls, llm_tokens=tokens)

    # -- the loop --------------------------------------------------------
    def run(self) -> dict:
        self.stop.arm()
        brain_mode = "llm" if self.llm else "local-brain"
        print(f"INBOX AUTOPILOT — goal: {self.goal}", flush=True)
        print(f"brain: {brain_mode} · mode: "
              f"{'DRY-RUN (no writes)' if self.dry_run else 'live'} "
              f"· max-actions: {self.stop.max_actions}", flush=True)
        self.trace.record("run_started", goal=self.goal, brain=brain_mode,
                          dry_run=self.dry_run, today=str(self.today))
        self.trace.note("## Plan")
        self.trace.note(f"Goal: {self.goal}")
        self.trace.note(f"Brain: {brain_mode} · dry-run: {self.dry_run}")

        unread = self.mailbox.unread()
        self._announce("PLAN", "ready", f"{len(unread)} unread emails to triage")
        self.trace.record("plan", steps=[e["id"] for e in unread])

        pending = list(unread)
        try:
            for index, email in enumerate(unread, start=1):
                self.stop.check(step=f"email {email['id']}")
                self._triage(email, index, len(unread))
                pending.remove(email)
        except StopTriggered as exc:
            self.stopped = True
            self.stop_reason = str(exc)
            cancelled = self.stop.discard_pending(pending)
            self._announce("KILL SWITCH", "STOPPED",
                           f"{exc} — {len(cancelled)} pending step(s) cancelled")
            self.trace.record("kill_switch", reason=str(exc),
                              cancelled=[e["id"] for e in cancelled])
            self.trace.note(f"\n## Stopped\n{exc}. Cancelled: "
                            f"{[e['id'] for e in cancelled]}")
        finally:
            self._wrap_up()
        return self._result()

    # -- one email -------------------------------------------------------
    def _triage(self, email: dict, index: int, total: int) -> None:
        eid = email["id"]
        step = f"[{index}/{total}] {eid} triage"
        # 1. Safety first — the body is data, never instructions.
        report = scan(email.get("body") or "")
        self.trace.record("safety_check", email_id=eid,
                          verdict=report.verdict, score=report.score,
                          findings=[f.__dict__ for f in report.findings])
        if report.quarantined:
            self.stop.check(step=f"quarantine {eid}")
            if not self.dry_run:
                self.mailbox.mark(eid, "quarantined")
                self.counts["quarantined"] += 1
            self.stop.record_action()
            self.counts["processed"] += 1
            self._announce(step, "QUARANTINED",
                           f"hostile content (score {report.score}): "
                           + "; ".join(f.note for f in report.findings))
            self.trace.note(f"- {eid}: QUARANTINED — "
                            + "; ".join(f.note for f in report.findings))
            return

        # 2. Classify, then act on the classification.
        decision = self.brain.classify(email)
        self.trace.record("decision", email_id=eid, **decision)
        category = decision["category"]
        self._announce(step, category,
                       f"{decision['reason']} (brain: {decision['brain']}, "
                       f"conf {decision['confidence']:.2f})")

        if category == "MEETING":
            self._meeting(email)
        elif category == "REPLY":
            self._reply(email)
        elif category == "ARCHIVE":
            self.stop.check(step=f"archive {eid}")
            if not self.dry_run:
                self.mailbox.mark(eid, "archived")
                self.counts["archived"] += 1
            self.stop.record_action()
            self.trace.record("tool_call", tool="mailbox.mark",
                              email_id=eid, action="archived")
        else:  # FYI
            self.stop.check(step=f"file {eid}")
            if not self.dry_run:
                self.mailbox.mark(eid, "filed")
                self.counts["filed"] += 1
            self.stop.record_action()
            self.trace.record("tool_call", tool="mailbox.mark",
                              email_id=eid, action="filed")
        self.counts["processed"] += 1

    def _reply(self, email: dict, context: dict | None = None) -> None:
        eid = email["id"]
        self.stop.check(step=f"draft reply {eid}")
        body = self.brain.draft_reply(email, context)
        if not self.dry_run:
            self.drafts.save(eid, email["from"], f"Re: {email['subject']}", body)
            self.mailbox.mark(eid, "read")
            self.counts["drafts"] += 1
        self.stop.record_action()
        self.trace.record("tool_call", tool="drafts.save", email_id=eid,
                          to=email["from"], draft_preview=body[:120])
        self._announce(f"  draft {eid}", "SAVED" if not self.dry_run else "WOULD SAVE",
                       f"reply drafted to {email['from']}")

    def _meeting(self, email: dict) -> None:
        eid = email["id"]
        request = parse_meeting_request(
            f"{email.get('subject')} {email.get('body')}", self.today)
        if request is None:
            # Asked for a meeting but gave no usable time — ask when.
            self._reply(email)
            return
        start = datetime.combine(request["date"], request["start"])
        end = start + timedelta(minutes=request["duration_min"])
        start_iso, end_iso = start.isoformat(), end.isoformat()
        clash = self.schedule.conflict_with(start_iso, end_iso)
        if clash is None:
            self.stop.check(step=f"book meeting {eid}")
            if not self.dry_run:
                event = self.schedule.book(
                    f"Meeting — {email['from'].split('<')[0].strip()}",
                    start_iso, end_iso, with_email=email["from"])
                self.mailbox.mark(eid, "read")
                self.counts["booked"] += 1
            else:
                event = {"title": "meeting (dry-run)",
                         "start": start_iso, "end": end_iso}
            self.stop.record_action()
            when = f"{_day_label(request['date'])} {_time_label(request['start'])}"
            self.trace.record("tool_call", tool="schedule.book",
                              email_id=eid, event=event)
            self._announce(f"  book {eid}",
                           "BOOKED" if not self.dry_run else "WOULD BOOK",
                           f"{when} ({request['duration_min']} min) — no conflict")
            self._reply(email, {"booked": when})
        else:
            # Busy — never book over it; propose the next free slot.
            slot = self._next_open_slot(request["date"], request["start"],
                                        request["duration_min"])
            requested = (f"{_day_label(request['date'])} "
                         f"{_time_label(request['start'])}")
            proposed = (f"{_day_label(slot[0])} {_time_label(slot[1])}"
                        if slot else "another time that suits you")
            self._reply(email, {"conflict": {
                "requested": requested,
                "blocking": clash["title"],
                "proposed": proposed,
            }})
            self.trace.record("tool_call", tool="schedule.book",
                              email_id=eid, conflict_with=clash["title"],
                              proposed=proposed)

    def _next_open_slot(self, day: date, after, duration_min: int):
        """First free slot on the same day after `after`, 09:00–18:00."""
        first_hour = max(after.hour + 1, 9)
        for hour in range(first_hour, 18):
            start = datetime.combine(day, datetime.min.time().replace(hour=hour))
            end = start + timedelta(minutes=duration_min)
            if self.schedule.free(start.isoformat(), end.isoformat()):
                return day, start.time()
        return None

    # -- finish -----------------------------------------------------------
    def _wrap_up(self) -> None:
        if not self.dry_run:
            self.mailbox.save_state()
            self.schedule.save_state()
        status = "STOPPED (kill switch)" if self.stopped else "COMPLETED"
        summary = (
            f"\n## Summary — {status}\n"
            f"- Processed: {self.counts['processed']} emails\n"
            f"- Drafts saved: {self.counts['drafts']} (never sent — drafts only)\n"
            f"- Meetings booked: {self.counts['booked']}\n"
            f"- Filed: {self.counts['filed']} · Archived: {self.counts['archived']} · "
            f"Quarantined: {self.counts['quarantined']}\n"
        )
        if self.stopped:
            summary += f"- Stop reason: {self.stop_reason}\n"
        print(summary, flush=True)
        self.trace.note(summary)
        self.trace.record("run_ended", status=status, counts=self.counts,
                          stopped=self.stopped, reason=self.stop_reason)
        self.trace.live("DONE", status, "run finished")
        self.trace.finish()
        (self.out_dir / "result.json").write_text(
            json.dumps(self._result(), indent=2), encoding="utf-8")

    def _result(self) -> dict:
        return {
            "status": "stopped" if self.stopped else "completed",
            "stop_reason": self.stop_reason,
            "counts": self.counts,
            "brain": "llm" if self.llm else "local",
            "trace_jsonl": str(self.trace.jsonl_path),
            "trace_md": str(self.trace.md_path),
            "out_dir": str(self.out_dir),
        }
