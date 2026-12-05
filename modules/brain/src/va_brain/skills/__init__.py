"""Local skills: answers that need no LLM and no cloud keys (time, date, weekday, timer, calculator).

Intent matching is deliberately conservative (exact cores / anchored regexes): anything that does
not clearly look like one of these requests goes to the LLM as before.
"""
from __future__ import annotations

import logging
import random
from datetime import datetime

from . import calc, clock, timer
from .base import SkillReply
from .text import normalize

log = logging.getLogger("va_brain.skills")

MAX_UTTERANCE_CHARS = 160  # long utterances are conversation, not commands

__all__ = ["SkillReply", "normalize", "try_answer"]


def try_answer(text: str, *, now: datetime | None = None, rng: random.Random | None = None) -> SkillReply | None:
    """Return a local answer for `text` (raw recognized speech) or None to fall through to the LLM."""
    if not text or len(text) > MAX_UTTERANCE_CHARS:
        return None
    norm = normalize(text)
    if not norm:
        return None
    try:
        if (t := timer.detect(norm)) is not None:
            return timer.answer(t, rng)
        if (c := clock.detect(norm)) is not None:
            return clock.answer(c, now, rng)
        if (e := calc.detect(norm)) is not None:
            return calc.answer(e, rng)
    except Exception:  # a skill bug must never break chat: fall through to the LLM
        log.exception("local skill failed for %r", norm)
    return None
