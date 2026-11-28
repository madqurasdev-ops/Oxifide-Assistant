"""Personality logic, independent of MCP: persona overrides and prompt composition (persona.compose, §7.2).

Memory is NOT stored or imported here (§4.1): the host calls memory.search / memory.get_profile / memory.get_session
and passes the results into compose(). The persona itself (texts, character) is the Main coder's area.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from .config import Persona, PersonalityConfig

PERSONA_FIELDS = ("name", "style", "system_prompt", "language", "temperature", "max_tokens")


class PersonalityService:
    def __init__(self, cfg: PersonalityConfig):
        self.cfg = cfg
        self.persona = self._load_persona()

    # --- persona ---
    def _load_persona(self) -> Persona:
        p = self.cfg.persona_override_path
        if p.exists():
            return self.cfg.persona.patched(json.loads(p.read_text(encoding="utf-8")))
        return self.cfg.persona

    def persona_dict(self) -> dict[str, Any]:
        return asdict(self.persona)

    def update_persona(self, patch: dict[str, Any]) -> Persona:
        self.persona = self.persona.patched(patch)
        p = self.cfg.persona_override_path
        p.parent.mkdir(parents=True, exist_ok=True)
        base = asdict(self.cfg.persona)
        diff = {k: v for k, v in asdict(self.persona).items() if base.get(k) != v}
        p.write_text(json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.persona

    def reset_persona(self) -> Persona:
        self.cfg.persona_override_path.unlink(missing_ok=True)
        self.persona = self.cfg.persona
        return self.persona

    # --- prompt composition ---
    def compose(self, user_text: str, profile: dict[str, Any] | None = None,
                memories: list[dict[str, Any]] | None = None, locale: str | None = None,
                summary: str | None = None, history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """System prompt + ready-to-send messages for brain.complete. `locale` is reserved (language comes from the persona)."""
        history = [{"role": h["role"], "content": h["content"]} for h in history or []]
        facts = [f for f in (profile or {}).get("facts", []) if f.get("text")]
        fact_ids = {str(f.get("id")) for f in facts}
        recent_text = {h["content"] for h in history}
        used = []
        for m in memories or []:
            if str(m.get("id")) in fact_ids:
                continue  # already in the profile block
            if m.get("kind") == "summary" and summary and m.get("text") == summary:
                continue
            # Episode memories that are already verbatim in the recent window add nothing.
            if m.get("kind") == "episode" and any(t in m.get("text", "") for t in recent_text):
                continue
            used.append(m)

        system = [self.persona.render()]
        if facts:
            system.append("Что ты знаешь о пользователе:\n" + "\n".join(f"- {f['text']}" for f in facts))
        if summary:
            system.append("Краткое содержание предыдущего разговора:\n" + summary)
        if used:
            system.append("Что ты помнишь (может быть полезно):\n" + "\n".join(f"- {m['text']}" for m in used))
        system_text = "\n\n".join(system)

        messages = [{"role": "system", "content": system_text}, *history, {"role": "user", "content": user_text}]
        return {
            "system": system_text,
            "style_hints": self.persona.style,
            "safety_prefix": "",
            "messages": messages,
            "chat_options": {"temperature": self.persona.temperature, "max_tokens": self.persona.max_tokens},
            "memories_used": [{"id": str(m.get("id")), "kind": m.get("kind"), "score": m.get("score", 0.0)} for m in used],
        }
