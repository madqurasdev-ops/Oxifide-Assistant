from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SkillReply:
    """A local (no-LLM) answer. `text` is TTS-friendly (numbers as words), `display` is for the UI."""
    name: str
    text: str
    display: str | None = None
    actions: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "display": self.display or self.text, "actions": self.actions}
