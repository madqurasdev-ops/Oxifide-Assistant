"""Time, date and weekday from the OS local clock and timezone."""
from __future__ import annotations

import random
import re
from datetime import datetime

from . import phrases as P
from .base import SkillReply
from .ru_numbers import count_words, day_ordinal, int_to_words

MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября",
              "октября", "ноября", "декабря"]
WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]

# Polite wrappers stripped before an exact match on the core question.
_STRIP_PHRASES = re.compile(
    r"\b(?:ты не знаешь|не знаешь|ты знаешь|не подскажешь|не скажешь|можешь сказать|можешь подсказать|"
    r"будь добр|будь другом|у нас|у тебя|на часах|по твоим часам|ка)\b")
_STRIP_WORDS = {"сегодня", "сейчас", "щас", "же", "а", "ну", "там", "пожалуйста", "скажи", "подскажи",
                "мне", "вообще", "точное", "текущее", "текущая", "текущую", "слушай", "так", "и", "то",
                "сегодняшнее", "сегодняшняя", "сегодняшний"}

TIME_CORES = {"который час", "сколько времени", "сколько время", "какое время", "время", "час который",
              "времени сколько", "сколько на часах"}
DATE_CORES = {"какое число", "число какое", "какая дата", "дата", "какое число какого месяца",
              "какое число месяц", "какое число день недели", "какое число какой день недели",
              "какая дата день недели"}
WEEKDAY_CORES = {"какой день", "какой день недели", "день недели", "что за день", "день какой",
                 "какой день недели будет", "какой день недели какое число", "день недели какой"}


def _core(norm: str) -> str:
    s = _STRIP_PHRASES.sub(" ", norm)
    return " ".join(w for w in s.split() if w not in _STRIP_WORDS)


def detect(norm: str) -> str | None:
    """'time' | 'date' | 'weekday' | None for a normalized utterance (exact match, conservative)."""
    core = _core(norm)
    if core in TIME_CORES:
        return "time"
    if core in DATE_CORES:
        return "date"
    if core in WEEKDAY_CORES:
        return "weekday"
    return None


def time_words(now: datetime) -> str:
    """14:32 -> "четырнадцать часов тридцать две минуты"; 9:00 -> "девять часов ровно"."""
    h = count_words(now.hour, ("час", "часа", "часов"))
    if now.minute == 0:
        return f"{h} ровно"
    return f"{h} {count_words(now.minute, ('минута', 'минуты', 'минут'), 'f')}"


def _part_of_day(hour: int) -> str:
    if hour < 5 or hour >= 23:
        return "night"
    if hour < 12:
        return "morning"
    if hour < 18:
        return "day"
    return "evening"


def date_words(now: datetime) -> str:
    return f"{day_ordinal(now.day)} {MONTHS_GEN[now.month - 1]}"


def answer(intent: str, now: datetime | None = None, rng: random.Random | None = None) -> SkillReply:
    now = now or datetime.now().astimezone()  # OS local timezone
    weekday = WEEKDAYS[now.weekday()]
    if intent == "time":
        t = time_words(now)
        flavor = P.pick(P.TIME_FLAVOR[_part_of_day(now.hour)], rng)
        tpl = P.pick(P.TIME, rng)
        text = tpl.format(t=t, T=P.cap(t), flavor=flavor).strip()
        disp_t = f"{now:%H:%M}"
        display = tpl.format(t=disp_t, T=disp_t, flavor=flavor).strip()
        return SkillReply("time", text, display)
    if intent == "date":
        d = date_words(now)
        tpl = P.pick(P.DATE, rng)
        text = tpl.format(date=d, Date=P.cap(d), weekday=weekday)
        disp_d = f"{now.day} {MONTHS_GEN[now.month - 1]} {now.year}"
        display = tpl.format(date=disp_d, Date=disp_d, weekday=weekday)
        return SkillReply("date", text, display)
    if intent == "weekday":
        d = date_words(now)
        tpl = P.pick(P.WEEKDAY, rng)
        kw = dict(weekday=weekday, Weekday=P.cap(weekday), date_tail=P.WEEKDAY_TAIL[weekday])
        text = tpl.format(date=d, **kw)
        display = tpl.format(date=f"{now.day} {MONTHS_GEN[now.month - 1]}", **kw)
        return SkillReply("weekday", text, display)
    raise ValueError(intent)


__all__ = ["answer", "detect", "int_to_words", "time_words", "date_words"]
