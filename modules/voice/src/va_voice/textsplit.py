"""Sentence splitting for streaming TTS: play sentence N while N+1 is being synthesized."""
from __future__ import annotations

import re

# Russian abbreviations that end with a dot but do not end a sentence.
_ABBREV = {"т.е", "т.к", "т.д", "т.п", "т.н", "др", "пр", "см", "напр", "г", "гг", "ул", "д", "им", "стр",
           "рис", "тыс", "млн", "млрд", "руб", "коп", "мин", "сек", "ст", "св", "проф", "акад", "mr", "mrs", "dr",
           "etc", "e.g", "i.e", "vs"}
# How abbreviations from the Metro world should sound (TTS reads unknown caps letter by letter badly).
PRONUNCIATIONS = {"ВДНХ": "Вэ-Дэ-Эн-Ха", "ВДНХа": "Вэ-Дэ-Эн-Ха", "ВДНХ-шник": "вэдээнховец", "ГП": "Гэ-Пэ",
                  "КПК": "Ка-Пэ-Ка", "АК": "А-Ка", "ДШ": "Дэ-Ша"}


def apply_pronunciations(text: str, extra: dict[str, str] | None = None) -> str:
    """Whole-word replacements (built-in Metro abbreviations + tts.pronunciations from voice.toml)."""
    table = {**PRONUNCIATIONS, **(extra or {})}
    for word in sorted(table, key=len, reverse=True):
        text = re.sub(rf"(?<![\wЁё]){re.escape(word)}(?![\wЁё])", table[word], text)
    return text


_END = re.compile(r"([.!?…]+[»\"')\]]*)(\s+)")
_SOFT = re.compile(r"([,;:—–]\s+)")


def split_sentences(text: str, max_chars: int = 180, min_chars: int = 12) -> list[str]:
    """Split into sentences, break ones longer than max_chars at , ; : — then at spaces,
    and glue fragments shorter than min_chars to the next one (keeps prosody natural)."""
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return []
    raw: list[str] = []
    start = 0
    for m in _END.finditer(text):
        end = m.end(1)
        candidate = text[start:end]
        last_word = re.split(r"[\s(«\"]", text[start:m.start(1)].strip())[-1].lower().rstrip(".")
        nxt = text[m.end():m.end() + 1]
        if m.group(1).startswith(".") and len(m.group(1)) == 1 and (
                last_word in _ABBREV or re.fullmatch(r"[A-ZА-ЯЁ]", last_word.upper()) and len(last_word) == 1
                or (nxt and nxt.islower())):
            continue  # abbreviation / initial / lowercase continuation
        raw.append(candidate.strip())
        start = m.end()
    if start < len(text):
        raw.append(text[start:].strip())

    pieces: list[str] = []
    for s in raw:
        pieces += _break_long(s, max_chars)

    out: list[str] = []
    carry = ""
    for p in pieces:
        p = f"{carry} {p}".strip() if carry else p
        if len(p) < min_chars and len(p) < max_chars:
            carry = p
            continue
        carry = ""
        out.append(p)
    if carry:
        if out and len(out[-1]) + 1 + len(carry) <= max_chars:
            out[-1] = f"{out[-1]} {carry}"
        else:
            out.append(carry)
    return out


def _break_long(s: str, max_chars: int) -> list[str]:
    if len(s) <= max_chars:
        return [s]
    parts: list[str] = []
    cur = ""
    for tok in _SOFT.split(s):
        if not tok:
            continue
        if len(cur) + len(tok) <= max_chars:
            cur += tok
            continue
        if cur.strip():
            parts.append(cur.strip())
        cur = tok
        while len(cur) > max_chars:  # no soft punctuation: cut at the last space
            cut = cur.rfind(" ", 0, max_chars)
            cut = cut if cut > 0 else max_chars
            parts.append(cur[:cut].strip())
            cur = cur[cut:]
    if cur.strip():
        parts.append(cur.strip())
    return parts
