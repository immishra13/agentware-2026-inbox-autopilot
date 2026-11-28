"""Optional LLM client for Inbox Autopilot.

The agent's reasoning layer is a thin client with one method,
``complete(messages) -> str``, speaking to any OpenAI-compatible
chat-completions endpoint (OpenAI, Groq, Together, a local
Ollama/llama.cpp server). Standard library only — ``urllib``.

When no API key is configured (the default, and what the judge run
uses), :func:`build_client` returns ``None`` and the agent runs on its
built-in deterministic local brain (see ``brain.py``). That keeps the
repo runnable end to end with zero credentials, zero cost, and zero
network calls. The trace records which brain reasoned about every
email, so a judge can see exactly what did the thinking.

The safety guard, kill switch, and policy guardrails do not depend on
the LLM at all — they run identically in both modes.

Environment variables (read from the environment only; the agent never
writes a key anywhere):

    INBOX_AUTOPILOT_LLM_API_KEY  (or OPENAI_API_KEY)
    INBOX_AUTOPILOT_LLM_BASE_URL — default https://api.openai.com/v1
    INBOX_AUTOPILOT_LLM_MODEL    — default gpt-4o-mini
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request


class LLMError(Exception):
    """Raised when a configured LLM call fails, so the brain can fall
    back to its deterministic rules instead of guessing."""


class ChatClient:
    """Minimal OpenAI-compatible chat client (stdlib only)."""

    def __init__(self, api_key: str, base_url: str | None = None,
                 model: str | None = None, timeout: int = 30):
        self.api_key = api_key
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self.model = model or "gpt-4o-mini"
        self.timeout = timeout
        self.calls = 0
        self.total_tokens = 0

    def complete(self, messages: list[dict]) -> str:
        payload = json.dumps({
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
        }).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise LLMError(f"LLM HTTP {exc.code}: {exc.read()[:200]!r}") from exc
        except urllib.error.URLError as exc:
            raise LLMError(f"LLM network error: {exc.reason}") from exc
        self.calls += 1
        usage = data.get("usage") or {}
        self.total_tokens += int(usage.get("total_tokens") or 0)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("LLM returned no choices")
        return choices[0]["message"]["content"]


def build_client() -> ChatClient | None:
    """Return a configured client, or None (local-brain mode) when no
    key is set. Never reads credentials from anywhere but the env."""
    key = (os.environ.get("INBOX_AUTOPILOT_LLM_API_KEY")
           or os.environ.get("OPENAI_API_KEY"))
    if not key:
        return None
    return ChatClient(
        api_key=key,
        base_url=os.environ.get("INBOX_AUTOPILOT_LLM_BASE_URL"),
        model=os.environ.get("INBOX_AUTOPILOT_LLM_MODEL"),
    )
