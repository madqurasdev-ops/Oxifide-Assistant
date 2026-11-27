"""Normalization of recognized speech (Whisper output) before intent matching."""
from __future__ import annotations

import re

from .ru_numbers import words_to_digits

_ADDRESS = re.compile(r"^(?:(?:эй|слушай|ну|а|так)\s+)*(?:артем(?:ка|ушка)?|артемий)\b\s*")
_LEADING_FILLER = re.compile(r"^(?:(?:слушай|ну|а|так|эй|скажи ка|подскажи ка)\s+)+")


def normalize(text: str) -> str:
    """Lowercase, fold ё, unify math symbols, number words -> digits, drop punctuation and the address."""
    s = text.lower().replace("ё", "е")
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", " - ")
    s = s.replace("×", " * ").replace("·", " * ").replace("÷", " / ")
    s = re.sub(r"(?<=\d)\s*[xх]\s*(?=\d)", " * ", s)       # 3x4 / 3 х 4 (latin or cyrillic x)
    s = re.sub(r"(?<=\d)\s*:\s*(?=\d)", " / ", s) if not re.search(r"\b\d{1,2}:\d{2}\b", s) else s
    s = re.sub(r"(?<=\d) (?=\d{3}\b)", "", s)               # "1 000" -> "1000"
    s = re.sub(r"(?<=\d),(?=\d)", ".", s)                   # decimal comma
    s = re.sub(r"[-‐](?=[а-я])", " ", s)                    # скажи-ка -> скажи ка
    s = re.sub(r"[^\w\s+\-*/().^%]", " ", s)                # punctuation except math
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)               # dots that are not decimal points
    s = re.sub(r"\s+", " ", s).strip()
    s = _ADDRESS.sub("", s)
    s = _LEADING_FILLER.sub("", s)
    s = re.sub(r"\s+(?:пожалуйста|плиз)$", "", s)
    s = re.sub(r"^пожалуйста\s+", "", s)
    return words_to_digits(s).strip()
