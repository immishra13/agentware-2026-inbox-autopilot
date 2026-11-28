"""The brain: classify emails, parse meeting times, draft replies.

Two modes, one interface:

* **LLM mode** — when an OpenAI-compatible key is configured, the brain
  asks the LLM (strict-JSON prompts) for the classification and the
  draft, and falls back to the rules below if the call fails or the
  reply is unusable.
* **Local-brain mode (default)** — deterministic rules: keyword scoring
  for classification, a day/time parser for meeting requests, and
  template drafts. This is what the demo run uses, so the repo works
  with zero keys and zero cost.

The trace records which brain produced every decision (``"brain":
"local"`` or ``"brain": "llm"``).

Categories: MEETING (asks for a meeting/call with a day and time),
REPLY (asks a question or requests something), FYI (informational, no
action needed), ARCHIVE (newsletter / promo). QUARANTINE is decided by
the safety scan in the agent, never here.
"""

from __future__ import annotations

import json
import re
from datetime import date, time, timedelta

from .llm import ChatClient, LLMError

_WEEKDAY_NUM = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}
_TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.IGNORECASE)
_DAY_RE = re.compile(
    r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.IGNORECASE)


def parse_meeting_request(text: str, today: date) -> dict | None:
    """Pull a meeting request (date + start + length) out of free text.

    Returns ``{"date", "start", "duration_min"}`` or ``None`` when no
    usable day/time is present. "next week" pushes the weekday into the
    following week; otherwise the next occurrence of that weekday is
    used (today itself when it matches). A rehearsal, workshop or
    explicit hour takes 60 minutes; anything else takes 30.
    """
    text = text or ""
    day_match = _DAY_RE.search(text)
    time_match = _TIME_RE.search(text)
    if not day_match or not time_match:
        return None
    weekday = _WEEKDAY_NUM[day_match.group(1).lower()]
    hour = int(time_match.group(1))
    minute = int(time_match.group(2) or 0)
    meridiem = time_match.group(3).lower()
    if meridiem == "pm" and hour != 12:
        hour += 12
    if meridiem == "am" and hour == 12:
        hour = 0
    days_ahead = (weekday - today.weekday()) % 7
    if "next week" in text.lower():
        days_ahead += 7
    length = 60 if re.search(
        r"\b(60|one hour|an hour|rehears\w*|workshop)\b", text, re.I) else 30
    return {
        "date": today + timedelta(days=days_ahead),
        "start": time(hour, minute),
        "duration_min": length,
    }


# Keyword groups. A category's score is how many of its words appear.
_NEWSLETTER_WORDS = ("newsletter", "unsubscribe", "weekly digest",
                     "you are receiving this", "read the full issue")
_MEETING_WORDS = ("meet", "meeting", "call", "discuss", "catch up",
                  "free on", "available on", "schedule a", "book a slot")
_NOTICE_WORDS = ("no action needed", "receipt", "payment received",
                 "has been published", "for your information", "fyi",
                 "schedule has been")
_REQUEST_WORDS = ("please", "could you", "can you", "quote", "price",
                  "cost", "send me", "let me know", "?", "when", "how much")


def _hits(text: str, words: tuple[str, ...]) -> int:
    return sum(1 for word in words if word in text)


class Brain:
    def __init__(self, llm: ChatClient | None = None,
                 today: date | None = None, sender_name: str = "Ankur"):
        self.llm = llm
        self.today = today or date(2026, 11, 23)
        self.sender_name = sender_name
        self.mode = "llm" if llm else "local"

    # -- classification -------------------------------------------------
    def classify(self, email: dict) -> dict:
        """Return {"category", "confidence", "reason", "brain"}."""
        if self.llm is not None:
            try:
                return self._classify_llm(email)
            except LLMError:
                pass  # fall through to the deterministic rules
        return self._classify_local(email)

    def _classify_local(self, email: dict) -> dict:
        text = f"{email.get('subject') or ''} {email.get('body') or ''}".lower()
        if _hits(text, _NEWSLETTER_WORDS):
            return {"category": "ARCHIVE", "confidence": 0.92,
                    "reason": "newsletter/promo — nothing to do", "brain": "local"}
        if (parse_meeting_request(text, self.today)
                and _hits(text, _MEETING_WORDS)):
            return {"category": "MEETING", "confidence": 0.88,
                    "reason": "asks for a meeting/call with a day and time",
                    "brain": "local"}
        if _hits(text, _NOTICE_WORDS):
            return {"category": "FYI", "confidence": 0.90,
                    "reason": "informational — receipt/notice, no action needed",
                    "brain": "local"}
        if _hits(text, _REQUEST_WORDS):
            return {"category": "REPLY", "confidence": 0.85,
                    "reason": "asks a question / requests something",
                    "brain": "local"}
        return {"category": "FYI", "confidence": 0.60,
                "reason": "no clear action requested — file it", "brain": "local"}

    def _classify_llm(self, email: dict) -> dict:
        prompt = (
            "Classify this email into exactly one of MEETING, REPLY, FYI, ARCHIVE. "
            "MEETING = asks for a meeting/call with a day and time. "
            "REPLY = asks the user a question or requests something. "
            "FYI = informational, no action needed. "
            "ARCHIVE = newsletter/promo. "
            "Reply with JSON only: "
            '{"category": ..., "confidence": 0.0-1.0, "reason": ...}\n\n'
            f"Subject: {email.get('subject')}\nBody: {email.get('body')}"
        )
        raw = self.llm.complete([
            {"role": "system", "content": "You classify emails. Reply JSON only."},
            {"role": "user", "content": prompt},
        ])
        data = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
        data["brain"] = "llm"
        return data

    # -- drafting --------------------------------------------------------
    _PRICES = {"1bhk": 2499, "2bhk": 3499, "3bhk": 4499}

    def draft_reply(self, email: dict, context: dict | None = None) -> str:
        """Draft a reply. Drafts only — sending is blocked in tools.py."""
        context = context or {}
        if self.llm is not None:
            try:
                return self._draft_llm(email, context)
            except LLMError:
                pass
        return self._draft_local(email, context)

    def _draft_local(self, email: dict, context: dict) -> str:
        sender = (email.get("from") or "").split("<")[0].strip()
        first = sender.split()[0] if sender else "there"
        body = (email.get("body") or "").lower()
        subject = (email.get("subject") or "").lower()
        if "quote" in subject or "quote" in body:
            compact = body.replace(" ", "")
            size = next((s for s in ("1bhk", "2bhk", "3bhk") if s in compact),
                        "2bhk")
            price = self._PRICES[size]
            return (
                f"Hi {first},\n\nThanks for getting in touch with FixMateHub. "
                f"A deep clean for a {size.upper()} is Rs. {price:,}. "
                "We do have slots this weekend — Saturday or Sunday, whichever "
                "suits you. Tell me a preferred time and I will lock it in.\n\n"
                f"Best,\n{self.sender_name}\nFixMateHub"
            )
        if context.get("booked"):
            return (
                f"Hi {first},\n\nThanks for writing. {context['booked']} works "
                "for me — I have put it in my calendar. Please let me know if "
                "anything changes.\n\n"
                f"Best,\n{self.sender_name}"
            )
        if context.get("conflict"):
            clash = context["conflict"]
            return (
                f"Hi {first},\n\nThanks for writing. {clash['requested']} does "
                f"not work for me — I already have '{clash['blocking']}' at that "
                f"time. Would {clash['proposed']} work instead? If yes, I will "
                "book it straight away.\n\n"
                f"Best,\n{self.sender_name}"
            )
        return (
            f"Hi {first},\n\nThanks for your email. I have noted this and will "
            "get back to you shortly.\n\n"
            f"Best,\n{self.sender_name}"
        )

    def _draft_llm(self, email: dict, context: dict) -> str:
        prompt = (
            "Draft a short, professional reply to this email. Keep it under "
            "120 words, simple English, no greeting flourishes. "
            "Sign off as Ankur. Context for the reply: "
            + json.dumps(context) + "\n\n"
            f"From: {email.get('from')}\nSubject: {email.get('subject')}\n"
            f"Body: {email.get('body')}"
        )
        return self.llm.complete([
            {"role": "system",
             "content": "You draft short professional email replies."},
            {"role": "user", "content": prompt},
        ]).strip()
