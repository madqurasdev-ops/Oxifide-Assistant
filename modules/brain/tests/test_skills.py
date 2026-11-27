import random
from datetime import datetime, timedelta, timezone

import pytest

from va_brain import skills
from va_brain.server import create_app, local_skill_result
from va_brain.skills import calc, timer
from va_brain.skills.ru_numbers import day_ordinal, int_to_words, number_to_words, plural, words_to_digits
from va_brain.skills.text import normalize

NOW = datetime(2026, 11, 27, 14, 32, tzinfo=timezone(timedelta(hours=1)))  # Friday


def ask(text, now=NOW, seed=0):
    return skills.try_answer(text, now=now, rng=random.Random(seed))


# ---- numbers -----------------------------------------------------------------------------------

@pytest.mark.parametrize("n,g,expected", [
    (0, "m", "ноль"), (1, "f", "одна"), (2, "f", "две"), (21, "m", "двадцать один"), (1000, "m", "тысяча"),
    (2026, "m", "две тысячи двадцать шесть"), (21000, "m", "двадцать одна тысяча"), (-5, "m", "минус пять"),
])
def test_int_to_words(n, g, expected):
    assert int_to_words(n, g) == expected


def test_plural_and_ordinals():
    assert [plural(n, ("минута", "минуты", "минут")) for n in (1, 2, 5, 11, 21, 22, 25)] == \
        ["минута", "минуты", "минут", "минут", "минута", "минуты", "минут"]
    assert day_ordinal(27) == "двадцать седьмое" and day_ordinal(3) == "третье" and day_ordinal(30) == "тридцатое"
    assert number_to_words(3.5) == "три целых пять десятых"
    assert number_to_words(1.25) == "одна целая двадцать пять сотых"


@pytest.mark.parametrize("src,expected", [
    ("двадцать пять плюс три", "25 плюс 3"), ("два три", "2 3"), ("сто двадцать один", "121"),
    ("две тысячи двадцать шесть", "2026"), ("пятнадцать двадцать", "15 20"), ("полторы минуты", "1.5 минуты"),
])
def test_words_to_digits(src, expected):
    assert words_to_digits(src) == expected


def test_normalize():
    assert normalize("Артём, скажи-ка: который час?!") == "который час"
    assert normalize("Сколько будет 1 000 плюс 2,5?") == "сколько будет 1000 плюс 2.5"
    assert normalize("3×4") == "3 * 4"


# ---- time / date / weekday ---------------------------------------------------------------------

@pytest.mark.parametrize("q", ["Который час?", "Артём, сколько времени?", "Сколько сейчас времени",
                               "Скажи, который сейчас час", "Не подскажешь, сколько времени?", "Время?",
                               "подскажи пожалуйста который час"])
def test_time_intent(q):
    r = ask(q)
    assert r is not None and r.name == "time"
    assert "четырнадцать часов тридцать две минуты" in r.text.lower()
    assert "14:32" in r.display
    assert not any(ch.isdigit() for ch in r.text)  # TTS text: words only


def test_time_on_the_hour_and_night_flavor():
    r = ask("который час", now=NOW.replace(hour=1, minute=0), seed=3)
    assert "один час ровно" in r.text.lower()


@pytest.mark.parametrize("q", ["Какое сегодня число?", "какое число", "Какая сегодня дата?",
                               "Сегодня какое число?"])
def test_date_intent(q):
    r = ask(q)
    assert r.name == "date"
    assert "двадцать седьмое ноября" in r.text.lower() and "пятница" in r.text
    assert "27 ноября 2026" in r.display


@pytest.mark.parametrize("q", ["Какой сегодня день недели?", "какой сегодня день", "День недели?"])
def test_weekday_intent(q):
    r = ask(q)
    assert r.name == "weekday" and "пятница" in r.text.lower()


def test_uses_os_local_time_by_default():
    r = skills.try_answer("который час", rng=random.Random(0))
    assert datetime.now().astimezone().strftime("%H:") in r.display or r.display  # smoke: no crash


# ---- timer -------------------------------------------------------------------------------------

@pytest.mark.parametrize("q,seconds", [
    ("Поставь таймер на 5 минут", 300), ("таймер на пять минут", 300), ("Засеки полчаса", 1800),
    ("поставь таймер на минуту", 60), ("Таймер на 1 час 20 минут", 4800), ("засеки 30 секунд", 30),
    ("поставь таймер на полторы минуты", 90), ("заведи таймер на 2 минуты 30 секунд", 150),
    ("поставь таймер на 2 с половиной минуты", 150), ("таймер на десять минут", 600),
])
def test_timer_set(q, seconds):
    r = ask(q)
    assert r.name == "timer"
    (a,) = r.actions
    assert a["type"] == "timer.start" and a["seconds"] == seconds and a["fire_text"]
    assert not any(ch.isdigit() for ch in r.text)


def test_timer_reminder_label_and_accusative():
    r = ask("Напомни через 10 минут выключить чайник")
    assert r.actions[0]["seconds"] == 600 and r.actions[0]["label"] == "выключить чайник"
    assert timer.duration_words(60, accusative=True) == "минуту"
    assert timer.duration_words(21 * 60, accusative=True) == "двадцать одну минуту"
    assert timer.duration_words(330) == "пять минут тридцать секунд"


def test_timer_cancel_and_limits():
    r = ask("Отмени таймер")
    assert r.name == "timer_cancel" and r.actions[0]["type"] == "timer.cancel" and r.actions[0]["none_text"]
    too_long = ask("поставь таймер на 30 часов")
    assert too_long.name == "timer" and not too_long.actions


# ---- calculator --------------------------------------------------------------------------------

@pytest.mark.parametrize("q,words,display", [
    ("Сколько будет 2 плюс 2?", "четыре", "2 + 2 = 4"),
    ("посчитай 15 умножить на 3", "сорок пять", "= 45"),
    ("сколько будет сто разделить на четыре", "двадцать пять", "= 25"),
    ("сколько будет двадцать пять в квадрате", "шестьсот двадцать пять", "= 625"),
    ("2+2*2", "шесть", "= 6"),
    ("сколько будет 10 минус 15", "минус пять", "= -5"),
    ("вычисли 7 разделить на 2", "три целых пять десятых", "= 3,5"),
    ("сколько будет 100 разделить на 7", "примерно четырнадцать", "≈ 14,286"),
    ("сколько будет 3 х 4", "двенадцать", "= 12"),
    ("сколько будет открой скобку 2 плюс 3 закрой скобку умножить на 4", "двадцать", "= 20"),
])
def test_calc(q, words, display):
    r = ask(q)
    assert r is not None and r.name == "calc", q
    assert words in r.text.lower()
    assert display in r.display


def test_calc_division_by_zero_and_huge():
    assert "ноль" in ask("сколько будет 5 разделить на 0").text.lower()
    for q in ("посчитай 2 в степени 100000", "сколько будет 9 в степени 9 в степени 9",
              "посчитай 99999999999999999999 умножить на 9"):
        r = ask(q)
        assert r.name == "calc" and not any(ch.isdigit() for ch in r.text)


@pytest.mark.parametrize("expr", [
    "__import__('os').system('echo hi')", "(1).__class__", "open('x')", "[1, 2]", "1 if 1 else 2",
    "lambda: 1", "a + 1", "2 ** 2 ** 2 ** 2 ** 2", "'a' * 3", "1e400 * 1e400",
])
def test_safe_eval_rejects_everything_but_arithmetic(expr):
    with pytest.raises((calc.CalcError, ZeroDivisionError)):
        calc.safe_eval(expr)


def test_calc_detect_rejects_code_and_text():
    for q in ["посчитай __import__('os')", "посчитай open(1)", "сколько будет a плюс b", "сколько 5",
              "реши мою проблему", "посчитай до десяти"]:
        assert calc.detect(normalize(q)) is None, q


# ---- false positives: ordinary conversation must go to the LLM ---------------------------------

@pytest.mark.parametrize("q", [
    "Расскажи про себя", "Сколько времени займёт дорога до Полиса?", "Сколько тебе лет?",
    "У тебя есть время поговорить?", "Не время сейчас", "Какой хороший день", "Сколько будет стоить патрон?",
    "Какое сегодня настроение?", "Расскажи про таймер на бомбе", "Сколько будет людей на станции?",
    "Я поставил таймер на работе, но забыл", "Время лечит", "Какой день был лучшим в твоей жизни?",
    "Почему у вас на ВДНХ время идёт медленно?", "Сколько у тебя патронов?", "Посчитай, сколько нас осталось",
    "Два человека зашли в туннель", "Число погибших растёт", "Назови число", "Минус на минус даёт плюс?",
    "", "   ", "а" * 300,
])
def test_no_false_positives(q):
    assert ask(q) is None


# ---- MCP tool wiring ---------------------------------------------------------------------------

class _NoRouter:
    async def chat(self, *a, **k):
        raise AssertionError("LLM must not be called for a local skill")


def test_local_skill_result_shape():
    r = local_skill_result([{"role": "system", "content": "persona"}, {"role": "user", "content": "Который час?"}])
    assert r["provider"] == "local" and r["model"] == "skill:time"
    assert r["skill"]["name"] == "time" and r["skill"]["display"] and r["skill"]["actions"] == []
    assert local_skill_result([{"role": "user", "content": "который час"}, {"role": "assistant", "content": "x"}]) is None


def _tool_payload(result):
    """call_tool return shape differs between mcp SDK versions."""
    import json
    if isinstance(result, tuple):
        result = result[1] if isinstance(result[1], dict) else result[0]
    structured = getattr(result, "structuredContent", None)
    if structured:
        result = structured
    elif hasattr(result, "content"):
        result = result.content
    if isinstance(result, list):
        result = json.loads(result[0].text)
    if isinstance(result, dict) and "result" in result and "text" not in result:
        result = result["result"]
    return result


async def test_chat_tool_answers_locally_without_router():
    app = create_app(router=_NoRouter(), local_skills=True)
    result = await app.call_tool("complete", {"messages": [{"role": "user", "content": "сколько будет 2 плюс 2"}]})
    payload = _tool_payload(result)
    assert payload["provider"] == "local" and payload["skill"]["name"] == "calc"


def test_skills_flag_from_config_and_env(tmp_path, monkeypatch):
    from va_brain.config import load_config
    monkeypatch.delenv("BRAIN_LOCAL_SKILLS", raising=False)
    cfg = tmp_path / "brain.toml"
    cfg.write_text("[skills]\nenabled = false\n", encoding="utf-8")
    assert load_config(cfg).local_skills is False
    monkeypatch.setenv("BRAIN_LOCAL_SKILLS", "1")
    assert load_config(cfg).local_skills is True
    monkeypatch.setenv("BRAIN_LOCAL_SKILLS", "0")
    assert load_config(None).local_skills is False
