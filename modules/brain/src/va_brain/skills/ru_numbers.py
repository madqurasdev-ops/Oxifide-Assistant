"""Russian numerals: numbers -> words (for TTS) and spoken number words -> digits (Whisper output)."""
from __future__ import annotations

_UNITS_M = ["ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_UNITS_F = ["ноль", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_UNITS_N = ["ноль", "одно", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять"]
_TEENS = ["десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
          "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать"]
_TENS = ["", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят",
         "восемьдесят", "девяносто"]
_HUNDREDS = ["", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот",
             "восемьсот", "девятьсот"]
# (forms, gender) for 10^3, 10^6, 10^9, 10^12
_SCALES = [
    (("тысяча", "тысячи", "тысяч"), "f"),
    (("миллион", "миллиона", "миллионов"), "m"),
    (("миллиард", "миллиарда", "миллиардов"), "m"),
    (("триллион", "триллиона", "триллионов"), "m"),
]


def plural(n: int, forms: tuple[str, str, str]) -> str:
    """forms = (1, 2-4, 5+): plural(21, ("минута", "минуты", "минут")) -> "минута"."""
    n = abs(n) % 100
    if 11 <= n <= 19:
        return forms[2]
    n %= 10
    if n == 1:
        return forms[0]
    if 2 <= n <= 4:
        return forms[1]
    return forms[2]


def _triad(n: int, gender: str) -> list[str]:
    units = {"m": _UNITS_M, "f": _UNITS_F, "n": _UNITS_N}[gender]
    words = []
    h, rest = divmod(n, 100)
    if h:
        words.append(_HUNDREDS[h])
    if 10 <= rest <= 19:
        words.append(_TEENS[rest - 10])
    else:
        t, u = divmod(rest, 10)
        if t:
            words.append(_TENS[t])
        if u:
            words.append(units[u])
    return words


def int_to_words(n: int, gender: str = "m") -> str:
    """int_to_words(2, "f") -> "две"; gender of the counted noun: m / f / n."""
    if n == 0:
        return "ноль"
    if n < 0:
        return "минус " + int_to_words(-n, gender)
    if n >= 10 ** 15:
        return str(n)
    words: list[str] = []
    triads = []
    while n:
        n, r = divmod(n, 1000)
        triads.append(r)
    for i in range(len(triads) - 1, -1, -1):
        t = triads[i]
        if not t:
            continue
        if i == 0:
            words += _triad(t, gender)
        else:
            forms, g = _SCALES[i - 1]
            if not (i == 1 and t == 1):  # "тысяча", not "одна тысяча"
                words += _triad(t, g)
            words.append(plural(t, forms))
    return " ".join(words)


def count_words(n: int, forms: tuple[str, str, str], gender: str = "m") -> str:
    """count_words(5, ("минута", "минуты", "минут"), "f") -> "пять минут"."""
    return f"{int_to_words(n, gender)} {plural(n, forms)}"


_ORD_DAY = {
    1: "первое", 2: "второе", 3: "третье", 4: "четвёртое", 5: "пятое", 6: "шестое", 7: "седьмое",
    8: "восьмое", 9: "девятое", 10: "десятое", 11: "одиннадцатое", 12: "двенадцатое",
    13: "тринадцатое", 14: "четырнадцатое", 15: "пятнадцатое", 16: "шестнадцатое",
    17: "семнадцатое", 18: "восемнадцатое", 19: "девятнадцатое", 20: "двадцатое", 30: "тридцатое",
}


def day_ordinal(day: int) -> str:
    """Day of month as neuter ordinal: 27 -> "двадцать седьмое"."""
    if day in _ORD_DAY:
        return _ORD_DAY[day]
    t, u = divmod(day, 10)
    return f"{_TENS[t]} {_ORD_DAY[u]}"


_FRACTIONS = [("десятая", "десятых", "десятых"), ("сотая", "сотых", "сотых"), ("тысячная", "тысячных", "тысячных")]


def number_to_words(x: float | int, max_decimals: int = 3) -> str:
    """Speakable number: 4 -> "четыре", 3.5 -> "три целых пять десятых", -0.25 -> "минус ноль целых двадцать пять сотых"."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 10 ** 15:
        x = int(x)
    if isinstance(x, int):
        return int_to_words(x)
    sign = "минус " if x < 0 else ""
    s = f"{abs(x):.{max_decimals}f}".rstrip("0").rstrip(".")
    if "." not in s:
        return sign + int_to_words(int(s))
    whole, frac = s.split(".")
    w = int(whole)
    f = int(frac)
    return (f"{sign}{int_to_words(w, 'f')} {plural(w, ('целая', 'целых', 'целых'))} "
            f"{int_to_words(f, 'f')} {plural(f, _FRACTIONS[len(frac) - 1])}")


def format_number(x: float | int, max_decimals: int = 3) -> str:
    """Digits for display: 3.5 -> "3,5", 1000000 -> "1 000 000"."""
    if isinstance(x, float) and x.is_integer() and abs(x) < 10 ** 15:
        x = int(x)
    if isinstance(x, int):
        return f"{x:,}".replace(",", " ")
    s = f"{x:,.{max_decimals}f}".rstrip("0").rstrip(".")
    return s.replace(",", " ").replace(".", ",")


# ---- spoken words -> digits -------------------------------------------------------------------

_WORD_VALUES: dict[str, tuple[float, str]] = {}  # word -> (value, kind) kind: unit|teen|ten|hundred|scale


def _reg(kind: str, value: float, *words: str) -> None:
    for w in words:
        _WORD_VALUES[w] = (value, kind)


_reg("unit", 0, "ноль", "нуль")
_reg("unit", 1, "один", "одна", "одно", "одну", "одного", "одной")
_reg("unit", 2, "два", "две", "двух")
_reg("unit", 3, "три", "трех")
_reg("unit", 4, "четыре", "четырех")
_reg("unit", 5, "пять", "пяти")
_reg("unit", 6, "шесть", "шести")
_reg("unit", 7, "семь", "семи")
_reg("unit", 8, "восемь", "восьми")
_reg("unit", 9, "девять", "девяти")
for _i, _w in enumerate(_TEENS):
    _reg("teen", 10 + _i, _w)
_reg("teen", 10, "десяти")
for _i, _w in enumerate(_TENS):
    if _w:
        _reg("ten", _i * 10, _w)
_reg("ten", 40, "сорока")
for _i, _w in enumerate(_HUNDREDS):
    if _w:
        _reg("hundred", _i * 100, _w)
_reg("hundred", 100, "сотня", "ста")
_reg("scale", 1000, "тысяча", "тысячи", "тысяч", "тысячу")
_reg("scale", 10 ** 6, "миллион", "миллиона", "миллионов")
_reg("scale", 10 ** 9, "миллиард", "миллиарда", "миллиардов")
_reg("half", 1.5, "полтора", "полторы")

_ORDER = {"hundred": 3, "ten": 2, "teen": 1, "unit": 1}


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(v)


def words_to_digits(text: str) -> str:
    """Replace runs of Russian number words with digits: "двадцать пять плюс три" -> "25 плюс 3".

    Expects lowercase text with "ё" already folded to "е". Adjacent numbers that cannot form
    one numeral ("два три") stay separate ("2 3").
    """
    out: list[str] = []
    total = 0.0
    cur = 0.0
    last_order = 99  # order of the last small component in the current triad
    active = False

    def flush() -> None:
        nonlocal total, cur, last_order, active
        if active:
            out.append(_fmt(total + cur))
        total, cur, last_order, active = 0.0, 0.0, 99, False

    for tok in text.split():
        info = _WORD_VALUES.get(tok)
        if info is None:
            flush()
            out.append(tok)
            continue
        value, kind = info
        if kind == "half":
            flush()
            out.append(_fmt(value))
            continue
        if kind == "scale":
            if active and total and total < value:  # "тысяча миллионов" etc.: keep simple
                pass
            total += (cur or 1) * value
            cur, last_order, active = 0.0, 99, True
            continue
        order = _ORDER[kind]
        # units after "ten" are fine (20 + 5); anything not strictly decreasing starts a new number;
        # teen/unit after a ten is invalid (20 + 15), zero only stands alone.
        bad = (order >= last_order) or (kind == "teen" and last_order == 2) or (value == 0 and active)
        if bad:
            flush()
        cur += value
        last_order = order
        active = True
        if value == 0:
            flush()
    flush()
    return " ".join(out)
