"""
Token budgeting for providers that enforce a tokens-per-minute (TPM) limit.

Why this exists
---------------
Groq's free/on-demand tier allows e.g. 8,000 tokens PER MINUTE for
gpt-oss-120b. Two different rules apply:

  1. A single request is rejected up front (HTTP 413) when
     prompt tokens + the `max_tokens` it reserves exceed the limit.
  2. All requests inside a rolling 60 seconds share the same budget
     (HTTP 429 once it is used up).

So the pipeline must (a) keep every single request small, and (b) pace the
requests. This module provides the numbers for (a) and the limiter for (b).

Set NOTES_TPM_LIMIT to your plan's limit (default 8000). Use 0 to disable the
limiter (for example on a plan with a very high limit). Larger limits
automatically allow larger chunks, up to the quality caps below.
"""

import os
import threading
import time

TPM_LIMIT = int(os.getenv("NOTES_TPM_LIMIT", "8000"))

# Use at most 80% of the limit for any single request and 90% for the
# rolling window; the rest is a safety margin for estimation errors.
_BASE = TPM_LIMIT if TPM_LIMIT > 0 else 1_000_000
REQUEST_CAP = int(_BASE * 0.8)
WINDOW_LIMIT = int(_BASE * 0.9)

# Tokens reserved for the model's answer (reasoning tokens count too).
MAX_OUTPUT = {"digest": 700, "outline": 2500, "section": 3000, "closing": 2000}

# Estimated fixed cost of each prompt (instructions + format hint).
PROMPT_OVERHEAD = {"digest": 600, "outline": 1300, "section": 1600, "closing": 1200}

# Never feed more source text than this, even if the limit would allow it
# (smaller inputs give better notes).
QUALITY_CAP = {"digest": 4000, "outline": 12000, "section": 3000, "closing": 6000}


def estimate_tokens(text: str) -> int:
    """
    Cheap, deliberately conservative token estimate.

    English is roughly 4 characters per token. Devanagari and other non-Latin
    scripts are much worse (about 2), which is exactly what a character-based
    limit gets wrong.
    """
    if not text:
        return 0
    ascii_chars = len(text.encode("ascii", "ignore"))
    other_chars = len(text) - ascii_chars
    return int(ascii_chars / 3.6 + other_chars / 2.0) + 1


def source_budget(role: str) -> int:
    """How many tokens of source text one request of this kind may carry."""
    room = REQUEST_CAP - MAX_OUTPUT[role] - PROMPT_OVERHEAD[role]
    return max(500, min(QUALITY_CAP[role], room))


# A transcript is split into chunks that each fit one section-writing request.
CHUNK_TOKENS = source_budget("section")


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Cut `text` so that its estimated size is at most `max_tokens`."""
    size = estimate_tokens(text)
    if size <= max_tokens:
        return text
    keep = max(40, int(len(text) * (max_tokens / size) * 0.95))
    return text[:keep].rstrip()


class TokenLimiter:
    """
    Thread-safe sliding-window limiter: `acquire(n)` blocks until `n` more
    tokens fit into the last `window` seconds, then records them.
    After the call finishes, `settle()` replaces the reservation with the real
    usage so that unused reserve is given back.
    """

    def __init__(self, limit: int, window: float = 60.0):
        self.limit = limit
        self.window = window
        self._events: list[list] = []          # [timestamp, tokens]
        self._lock = threading.Lock()

    def acquire(self, tokens: int) -> list:
        tokens = max(1, min(tokens, self.limit))
        while True:
            with self._lock:
                now = time.monotonic()
                self._events = [e for e in self._events if now - e[0] < self.window]
                used = sum(e[1] for e in self._events)
                if used + tokens <= self.limit:
                    entry = [now, tokens]
                    self._events.append(entry)
                    return entry
                wait = self._events[0][0] + self.window - now if self._events else 1.0
            time.sleep(min(max(wait, 0.25), 5.0))

    def settle(self, entry: list, actual_tokens: int) -> None:
        with self._lock:
            entry[1] = max(1, actual_tokens)


def make_limiter() -> "TokenLimiter | None":
    return TokenLimiter(WINDOW_LIMIT) if TPM_LIMIT > 0 else None
