#!/usr/bin/env python3
"""Inbox Autopilot — CLI entry point (Agentware 2026, Track: Inbox & Calendar).

Usage:
    python3 run.py                      # run the demo goal on the sample data
    python3 run.py --goal "Clear my inbox..." --out out/my-run
    python3 run.py --dry-run            # plan only, write nothing
    python3 run.py --max-actions 3      # stop after 3 actions (budget kill switch)
    python3 run.py --today 2026-11-23  # reference date for day/time parsing

One-command judge run (from the repo root, Python 3.11+, no installs):
    python3 run.py

Outputs land in out/ (or --out): drafts/, inbox_state.json,
calendar_state.json, trace.jsonl, trace.md, live.json, result.json.

To stop a run safely: create out/STOP mid-run, press Ctrl-C, or set
INBOX_AUTOPILOT_STOP=1 — the agent halts and records the stop.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.agent import Autopilot  # noqa: E402


def main() -> int:
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="Inbox Autopilot — autonomous Inbox & Calendar agent")
    parser.add_argument("--goal", default=None,
                        help="goal text (default: data/goal.txt)")
    parser.add_argument("--inbox", default=str(here / "data" / "inbox.json"))
    parser.add_argument("--calendar", default=str(here / "data" / "calendar.json"))
    parser.add_argument("--out", default=str(here / "out"),
                        help="run output directory (default: out/)")
    parser.add_argument("--today", default=None,
                        help="reference date YYYY-MM-DD for day/time parsing")
    parser.add_argument("--max-actions", type=int, default=50)
    parser.add_argument("--dry-run", action="store_true",
                        help="plan and classify only; write no drafts/bookings")
    args = parser.parse_args()

    goal = args.goal
    if goal is None:
        goal = (here / "data" / "goal.txt").read_text(encoding="utf-8").strip()

    agent = Autopilot(inbox_path=args.inbox, calendar_path=args.calendar,
                      out_dir=args.out, goal=goal,
                      max_actions=args.max_actions, dry_run=args.dry_run,
                      today=args.today)
    result = agent.run()
    if result["status"] == "stopped":
        print(f"STOPPED: {result['stop_reason']}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
