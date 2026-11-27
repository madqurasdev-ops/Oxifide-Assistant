"""Timer intents. The module only parses; the timer itself lives in the host (modules get idle-killed)."""
from __future__ import annotations

import random
import re
import uuid

from . import phrases as P
from .base import SkillReply
from .ru_numbers import count_words, int_to_words, plural

MAX_SECONDS = 24 * 3600

_NUM = r"\d+(?:\.\d+)?"
_UNIT = r"(?:час(?:а|ов|ик|ика)?|минут(?:а|ы|у|ку|ки|ок)?|мин|секунд(?:а|ы|у|ок)?|сек)"
_PART = re.compile(rf"(?:(?P<n>{_NUM})(?P<half1>\s+с\s+половиной)?\s*)?(?P<u>{_UNIT})(?P<half>\s+с\s+половиной)?\b")
_SPECIAL = {"полчаса": 1800, "пол часа": 1800, "полминуты": 30, "пол минуты": 30, "полчасика": 1800}

_SET_VERB = r"(?:поставь|поставить|заведи|завести|установи|включи|запусти|сделай|засеки)"
_SET = re.compile(rf"^(?:{_SET_VERB}\s+)?(?:мне\s+)?(?:таймер|таймер\s+на|будильник\s+на)\s+(?:на\s+)?(?P<dur>.+)$")
_SET_ZASEKI = re.compile(r"^засеки\s+(?:мне\s+)?(?P<dur>.+)$")
_REMIND = re.compile(r"^(?:напомни|напомнишь)(?:\s+мне)?\s+через\s+(?P<rest>.+)$")
_CANCEL = re.compile(r"^(?:отмени|отменить|сбрось|сбросить|выключи|останови|убери|отключи|удали|стоп)"
                     r"(?:\s+(?:все|мой|этот|все мои))?\s+таймер(?:ы|а)?$")


def _unit_seconds(u: str) -> int:
    if u.startswith("ч"):
        return 3600
    if u.startswith("м"):
        return 60
    return 1


def parse_duration(s: str, allow_tail: bool = False) -> tuple[int, str] | None:
    """'5 минут 30 секунд' -> (330, ''). With allow_tail, unparsed trailing words are returned as label."""
    s = s.strip()
    for k, v in _SPECIAL.items():
        if s == k or s.startswith(k + " "):
            tail = s[len(k):].strip()
            if tail and not allow_tail:
                return None
            return v, tail
    total = 0.0
    pos = 0
    found = False
    while pos < len(s):
        m = _PART.match(s, pos)
        if not m:
            break
        n = float(m.group("n")) if m.group("n") else 1.0
        if m.group("half") or m.group("half1"):
            n += 0.5
        total += n * _unit_seconds(m.group("u"))
        found = True
        pos = m.end()
        rest = s[pos:]
        sep = re.match(r"\s*(?:и\s+)?", rest)
        pos += sep.end() if sep else 0
    if not found:
        return None
    tail = s[pos:].strip()
    if tail and not allow_tail:
        return None
    return int(round(total)), tail


def duration_words(seconds: int, accusative: bool = False) -> str:
    """330 -> 'пять минут тридцать секунд'; accusative: 60 -> 'одну минуту'."""
    if seconds == 1800:
        return "полчаса"
    if seconds == 5400:
        return "полтора часа"
    if seconds == 90:
        return "полторы минуты"
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    parts = []
    fem_forms = (("минуту", "минуты", "минут"), ("секунду", "секунды", "секунд")) if accusative else \
        (("минута", "минуты", "минут"), ("секунда", "секунды", "секунд"))
    if h:
        parts.append("час" if h == 1 else count_words(h, ("час", "часа", "часов")))
    for n, forms in ((m, fem_forms[0]), (s, fem_forms[1])):
        if n:
            words = int_to_words(n, "f")
            if accusative:
                words = re.sub(r"\bодна$", "одну", words)
            if n == 1:
                parts.append(forms[0])
            else:
                parts.append(f"{words} {plural(n, forms)}")
    return " ".join(parts) or "ноль секунд"


def duration_display(seconds: int) -> str:
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def detect(norm: str) -> dict | None:
    if _CANCEL.match(norm):
        return {"kind": "cancel"}
    for rx in (_SET, _SET_ZASEKI):
        m = rx.match(norm)
        if m:
            r = parse_duration(m.group("dur"))
            if r:
                return {"kind": "set", "seconds": r[0], "label": None}
    m = _REMIND.match(norm)
    if m:
        r = parse_duration(m.group("rest"), allow_tail=True)
        if r:
            label = re.sub(r"^(?:что|чтобы|о том что|про)\s+", "", r[1]).strip() or None
            return {"kind": "set", "seconds": r[0], "label": label}
    return None


def answer(intent: dict, rng: random.Random | None = None) -> SkillReply:
    if intent["kind"] == "cancel":
        return SkillReply("timer_cancel", P.pick(P.TIMER_CANCEL, rng), actions=[
            {"type": "timer.cancel", "none_text": P.pick(P.TIMER_CANCEL_NONE, rng)}])
    seconds = intent["seconds"]
    if seconds <= 0 or seconds > MAX_SECONDS:
        return SkillReply("timer", P.pick(P.TIMER_TOO_LONG, rng))
    d = duration_words(seconds)
    d_acc = duration_words(seconds, accusative=True)
    label = intent.get("label")
    kw = dict(d=d, D=P.cap(d), d_acc=d_acc, label=label or "", Label=P.cap(label or ""))
    if label:
        text = P.pick(P.TIMER_SET_LABEL, rng).format(**kw)
        fire = P.pick(P.TIMER_FIRE_LABEL, rng).format(**kw)
    else:
        text = P.pick(P.TIMER_SET, rng).format(**kw)
        fire = P.pick(P.TIMER_FIRE, rng).format(**kw)
    display = f"{text} (таймер {duration_display(seconds)})"
    action = {"type": "timer.start", "id": uuid.uuid4().hex[:12], "seconds": seconds,
              "label": label, "fire_text": fire}
    return SkillReply("timer", text, display, [action])
