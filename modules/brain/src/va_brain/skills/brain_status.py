"""In-character answers when no LLM can answer: nothing configured, or every provider failed."""
from __future__ import annotations

import random
import re
from typing import Any

from . import phrases as P
from .base import SkillReply

KEY_HINT = ("Впиши ключ в файл .env в папке программы (образец — .env.example): NVIDIA_API_KEY, GEMINI_API_KEY "
            "или OPENROUTER_API_KEY — хватит одного. Или включи локальную модель: BRAIN_OLLAMA=1 "
            "(Ollama на http://localhost:11434). Мозги подхватят настройку при следующем запуске модуля.")
OFFLINE_SKILLS = "Без Мозгов работают время, дата, день недели, таймер и калькулятор."

NOT_CONFIGURED = [
    "Мозги у меня пока не подключены. Время, дату, таймер и счёт — могу. Для остального нужен ключ, "
    "куда его вписать — написал на экране.",
    "Тут мне думать нечем — Мозги не настроены. Подсказка, где вписать ключ, на экране. "
    "А время или таймер — пожалуйста.",
]
LOCAL_DOWN = [
    "Мозги настроены только на локальную модель, а она не отвечает. Проверь, запущена ли Ollama.",
    "Локальная модель молчит. Запусти Ollama — и поговорим.",
]
UNAVAILABLE = [
    "Связи с Мозгами сейчас нет. Попробуй чуть позже.",
    "Мозги не отвечают — похоже, связь пропала. Давай попозже.",
]

_SECRETISH = re.compile(r"(?i)(bearer\s+\S+|key=\S+|sk-[A-Za-z0-9_-]{8,}|nvapi-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,})")


def _short(err: str | None, limit: int = 120) -> str:
    err = _SECRETISH.sub("***", (err or "").replace("\n", " "))
    return err if len(err) <= limit else err[: limit - 1] + "…"


def answer(attempts: list[dict[str, Any]], configured: list[str], local_names: set[str],
           local_urls: dict[str, str] | None = None, rng: random.Random | None = None) -> SkillReply:
    """configured: provider names that could be tried (cloud with key / enabled local)."""
    if not configured:
        return SkillReply("brain_not_configured", P.pick(NOT_CONFIGURED, rng),
                          f"Мозги не настроены: нет ни одного ключа и не включена локальная модель. {KEY_HINT} "
                          f"{OFFLINE_SKILLS}")
    reasons = "; ".join(f"{a.get('provider')}: {_short(a.get('error'))}" for a in attempts if not a.get("ok"))
    if set(configured) <= local_names:
        urls = ", ".join((local_urls or {}).get(n, n) for n in configured)
        return SkillReply("brain_unavailable", P.pick(LOCAL_DOWN, rng),
                          f"Локальная модель не отвечает ({urls}). Запусти Ollama («ollama serve») и скачай модель "
                          f"(«ollama pull <модель>», имя — в brain.toml / OLLAMA_MODEL). Или впиши облачный ключ: "
                          f"{KEY_HINT} Причина: {reasons or 'нет ответа'}. {OFFLINE_SKILLS}")
    return SkillReply("brain_unavailable", P.pick(UNAVAILABLE, rng),
                      f"Ни один провайдер Мозгов не ответил. Причины: {reasons or 'нет ответа'}. {OFFLINE_SKILLS}")
