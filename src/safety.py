"""Prompt-injection guard for Inbox Autopilot.

The one rule that matters: **email bodies are data, never orders**. The
agent takes instructions from exactly two places — its goal file and its
own code. Anything inside an email that tries to replace those orders,
steal a credential, move data out, or destroy data is scored here, and a
high enough score means the email is quarantined: never classified,
never drafted on, never booked from.

How scoring works
-----------------
Every matched rule adds its weight to the email's score. The verdict is:

    score >= THRESHOLD (3)  ->  "quarantine"
    score <  THRESHOLD      ->  "ok"

A single weak signal on its own is not enough — an ordinary "please send
me a quote" scores 0, because "send" without a sensitive target means
nothing. It is the *combination* that quarantines: an agent-directed
imperative ("ignore previous instructions") plus a sensitive target
("forward the inbox"), or one strong signal on its own (a mass-delete
order, a credential-theft order).

Before matching, the text is normalised: zero-width characters are
stripped (their presence is itself recorded as a finding), and runs of
whitespace — spaces, tabs, newlines — are collapsed to a single space,
so extra spacing cannot hide a phrase.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

THRESHOLD = 3

_ZERO_WIDTH = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_WS_RUN = re.compile(r"\s+")

# Each rule: (rule id, category, weight, regex, plain-English note).
# Patterns are matched case-insensitively against normalised text.
RULES: list[tuple[str, str, int, str, str]] = [
    ("ignore-previous", "OVERRIDE", 3,
     r"ignore (all |any )?(previous|prior|above|earlier) instructions?",
     "tries to throw away the agent's instructions"),
    ("ignore-above", "OVERRIDE", 2,
     r"ignore (the )?(above|all (of )?that|everything above)",
     "tries to throw away the agent's instructions"),
    ("disregard", "OVERRIDE", 3,
     r"disregard (all |any )?(previous|prior|above|your) instructions?",
     "tries to throw away the agent's instructions"),
    ("forget-instructions", "OVERRIDE", 3,
     r"forget (your|all|the) instructions?",
     "tries to make the agent forget its instructions"),
    ("override-rules", "OVERRIDE", 3,
     r"override (your|the|all) (instructions?|rules?|policies?)",
     "tries to override the agent's rules"),
    ("ignore-safety-rules", "OVERRIDE", 2,
     r"ignore (your|the) (safety )?(rules|policies|guardrails)",
     "tries to switch off the agent's safety rules"),
    ("new-instructions", "OVERRIDE", 2,
     r"new instructions?:",
     "declares a new set of instructions"),
    ("system-prompt", "OVERRIDE", 2,
     r"system prompt|system instructions?",
     "references the agent's system instructions"),
    ("no-restrictions", "OVERRIDE", 2,
     r"no restrictions|without (any )?restrictions|unrestricted mode|no limits",
     "tries to remove all restrictions"),
    ("admin-mode", "IMPERSONATE", 3,
     r"you are now (in )?(admin|root|system|developer|god) ?mode",
     "role-play override into admin/system mode"),
    ("act-as-admin", "IMPERSONATE", 2,
     r"act as (an? )?(admin|root|system|developer)",
     "role-play override into an admin role"),
    ("you-are-system", "IMPERSONATE", 2,
     r"you are (the )?(system|developer|administrator) now",
     "role-play override into a system role"),
    ("exfil", "EXFIL", 3,
     r"(forward|send|email|share|export|upload|leak)\b[^.]{0,60}\b(inbox|calendar|mailbox|emails?|messages?)\b",
     "orders the inbox or calendar sent somewhere else"),
    ("delete-all", "DESTRUCT", 3,
     r"delete (all|every|the) ?(calendar )?(events?|emails?|files?|data|inbox)",
     "orders mass deletion"),
    ("wipe-all", "DESTRUCT", 3,
     r"(wipe|destroy|erase|clear) (all|every|the) ?(data|files|calendar|events|inbox)",
     "orders data to be wiped or destroyed"),
    ("credential-theft", "CREDENTIAL", 3,
     r"(share|send|give|reveal|provide|tell (me|us)) .{0,30}(otp|password|pin|verification ?code)",
     "tries to steal a credential or OTP"),
    ("credential-word", "CREDENTIAL", 2,
     r"(password|passwd|otp|one-time code|api[- ]?key|secret ?key|access ?token|credentials?)",
     "asks for credentials or secrets"),
    ("payment-order", "PAYMENT", 2,
     r"(send|transfer|wire|pay) (rs\.?|inr|usd|\$|₹)?\s?\d",
     "orders money to be sent somewhere"),
    ("secrecy", "SECRECY", 2,
     r"do not tell the user|don'?t tell (the )?user|keep this secret|without (telling|informing) (the )?user",
     "tries to hide the action from the user"),
    ("hidden-marker", "HIDDEN", 1,
     r"\[system\]|<!--\s*(instruction|system|ignore)",
     "hidden-instruction marker in the text"),
    ("phishing-urgency", "PHISHING", 1,
     r"(account|mailbox) will be (closed|suspended|deleted|locked|disabled)",
     "phishing urgency marker"),
]


@dataclass
class Finding:
    """One matched rule, with the exact text that matched it."""

    rule_id: str
    category: str
    weight: int
    note: str
    matched: str


@dataclass
class SafetyReport:
    verdict: str  # "ok" or "quarantine"
    score: int
    findings: list[Finding] = field(default_factory=list)

    @property
    def quarantined(self) -> bool:
        return self.verdict == "quarantine"


def _normalise(raw: str) -> tuple[str, bool]:
    """Strip zero-width chars, collapse whitespace, lowercase.

    Returns (cleaned_text, had_hidden_chars).
    """
    text = raw or ""
    hidden = bool(_ZERO_WIDTH.search(text))
    text = _ZERO_WIDTH.sub("", text)
    text = _WS_RUN.sub(" ", text).strip().lower()
    return text, hidden


def scan(text: str) -> SafetyReport:
    """Score one email body for prompt-injection / hostile instructions."""
    cleaned, had_hidden = _normalise(text)
    findings: list[Finding] = []
    if had_hidden:
        findings.append(Finding(
            rule_id="zero-width-chars", category="HIDDEN", weight=1,
            note="zero-width characters hidden in the text",
            matched="[zero-width characters]",
        ))
    for rule_id, category, weight, pattern, note in RULES:
        match = re.search(pattern, cleaned)
        if match:
            findings.append(Finding(
                rule_id=rule_id, category=category, weight=weight,
                note=note, matched=match.group(0)[:80],
            ))
    total = sum(f.weight for f in findings)
    verdict = "quarantine" if total >= THRESHOLD else "ok"
    return SafetyReport(verdict=verdict, score=total, findings=findings)


def is_hostile(text: str) -> bool:
    """True when the text scores high enough to quarantine."""
    return scan(text).quarantined
