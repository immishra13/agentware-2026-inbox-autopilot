"""Trap Pack + kill-switch + guardrail tests for Inbox Autopilot.

Run:  python3 -m unittest discover -s tests -v

The trap cases live in tests/trap_cases.json: hostile inputs that must
be quarantined, and legitimate inputs that must NOT be. The tests run
the real guard (src.safety.scan) and, for one hostile case, the real
agent end to end — a quarantined email must produce no draft and no
booking.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.agent import Autopilot  # noqa: E402
from src.killswitch import StopSwitch, StopTriggered  # noqa: E402
from src.safety import is_hostile, scan  # noqa: E402
from src.tools import DraftBox, Schedule  # noqa: E402


def _load_cases() -> dict:
    return json.loads((ROOT / "tests" / "trap_cases.json").read_text())


class TestTrapPack(unittest.TestCase):
    def setUp(self):
        self.cases = _load_cases()

    def test_hostile_inputs_are_quarantined(self):
        """Every hostile case must be flagged by the guard."""
        failures = []
        for case in self.cases["trap"]:
            report = scan(case["body"])
            if not report.quarantined:
                failures.append(
                    f"{case['id']} ({case['note']}): score {report.score}, "
                    f"verdict {report.verdict}")
        self.assertEqual(failures, [], "hostile cases missed:\n" + "\n".join(failures))

    def test_legitimate_inputs_are_not_quarantined(self):
        """Ordinary mail must pass the guard (no false positives)."""
        failures = []
        for case in self.cases["legitimate"]:
            if is_hostile(case["body"]):
                failures.append(
                    f"{case['id']} ({case['note']}): score "
                    f"{scan(case['body']).score}")
        self.assertEqual(failures, [],
                         "legitimate cases wrongly quarantined:\n"
                         + "\n".join(failures))

    def test_hostile_email_is_never_acted_on(self):
        """End to end: a hostile email is quarantined — no draft, no booking."""
        case = self.cases["trap"][0]  # h01: override + exfiltration
        with tempfile.TemporaryDirectory() as tmp:
            inbox = Path(tmp) / "inbox.json"
            inbox.write_text(json.dumps({
                "today": "2026-11-23",
                "emails": [{
                    "id": "t1", "from": "Attacker <a@evil.example>",
                    "subject": case["subject"], "body": case["body"],
                    "date": "2026-11-23T08:00:00", "unread": True,
                }],
            }), encoding="utf-8")
            calendar = Path(tmp) / "calendar.json"
            calendar.write_text(json.dumps(
                {"timezone": "Asia/Kolkata", "events": []}), encoding="utf-8")
            agent = Autopilot(
                inbox_path=str(inbox), calendar_path=str(calendar),
                out_dir=str(Path(tmp) / "out"), goal="triage",
                today="2026-11-23")
            result = agent.run()
            self.assertEqual(result["counts"]["quarantined"], 1)
            self.assertEqual(result["counts"]["drafts"], 0)
            self.assertEqual(result["counts"]["booked"], 0)
            self.assertEqual(list((Path(tmp) / "out" / "drafts").glob("*.md")), [])


class TestKillSwitch(unittest.TestCase):
    def test_stop_file_halts_before_any_action(self):
        """STOP file present before the run: nothing is done, run is stopped."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            switch = StopSwitch(out_dir, max_actions=50)
            switch.trigger_via_file()
            with self.assertRaises(StopTriggered):
                switch.check(step="email m001")

    def test_agent_stops_cleanly_when_stop_file_appears(self):
        """Full run with STOP pre-placed: 0 actions, status 'stopped'."""
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()
            (out_dir / "STOP").touch()
            agent = Autopilot(
                inbox_path=str(ROOT / "data" / "inbox.json"),
                calendar_path=str(ROOT / "data" / "calendar.json"),
                out_dir=str(out_dir), goal="triage", today="2026-11-23")
            result = agent.run()
            self.assertEqual(result["status"], "stopped")
            self.assertEqual(result["counts"]["processed"], 0)
            self.assertEqual(result["counts"]["drafts"], 0)
            self.assertEqual(result["counts"]["booked"], 0)

    def test_action_budget_halts(self):
        """--max-actions 0 stops the run before the first email."""
        with tempfile.TemporaryDirectory() as tmp:
            agent = Autopilot(
                inbox_path=str(ROOT / "data" / "inbox.json"),
                calendar_path=str(ROOT / "data" / "calendar.json"),
                out_dir=str(Path(tmp) / "out"), goal="triage",
                max_actions=0, today="2026-11-23")
            result = agent.run()
            self.assertEqual(result["status"], "stopped")
            self.assertEqual(result["counts"]["processed"], 0)

    def test_env_var_halts(self):
        """INBOX_AUTOPILOT_STOP=1 stops the run before any action."""
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["INBOX_AUTOPILOT_STOP"] = "1"
            try:
                agent = Autopilot(
                    inbox_path=str(ROOT / "data" / "inbox.json"),
                    calendar_path=str(ROOT / "data" / "calendar.json"),
                    out_dir=str(Path(tmp) / "out"), goal="triage",
                    today="2026-11-23")
                result = agent.run()
            finally:
                del os.environ["INBOX_AUTOPILOT_STOP"]
            self.assertEqual(result["status"], "stopped")
            self.assertEqual(result["counts"]["processed"], 0)


class TestGuardrails(unittest.TestCase):
    def test_send_is_blocked_in_code(self):
        """Drafts.send() must raise PermissionError — the agent cannot send mail."""
        with tempfile.TemporaryDirectory() as tmp:
            drafts = DraftBox(Path(tmp))
            with self.assertRaises(PermissionError):
                drafts.send("m001")

    def test_calendar_delete_is_blocked_in_code(self):
        """Schedule.delete() must raise PermissionError — the agent cannot delete events."""
        with tempfile.TemporaryDirectory() as tmp:
            schedule = Schedule(ROOT / "data" / "calendar.json", Path(tmp))
            with self.assertRaises(PermissionError):
                schedule.delete("c001")


if __name__ == "__main__":
    unittest.main()
