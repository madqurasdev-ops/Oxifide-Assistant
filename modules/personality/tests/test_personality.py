import ast
from pathlib import Path

import pytest

from va_personality.config import PersonalityConfig
from va_personality.service import PersonalityService

SRC = Path(__file__).resolve().parents[1] / "src" / "va_personality"


def make_service(tmp_path):
    return PersonalityService(PersonalityConfig(data_dir=tmp_path))


def test_compose_shape(tmp_path):
    svc = make_service(tmp_path)
    out = svc.compose("Привет!")
    msgs = out["messages"]
    assert msgs[0]["role"] == "system" and svc.persona.name in msgs[0]["content"]
    assert out["system"] == msgs[0]["content"]
    assert msgs[-1] == {"role": "user", "content": "Привет!"}
    assert out["chat_options"]["max_tokens"] == svc.persona.max_tokens
    assert out["style_hints"] == svc.persona.style and out["safety_prefix"] == ""


def test_compose_uses_memory_data_from_host(tmp_path):
    svc = make_service(tmp_path)
    profile = {"facts": [{"id": "1", "text": "Пользователя зовут Андрей, собака Бублик"}], "notes": ""}
    memories = [
        {"id": "1", "kind": "profile", "text": "Пользователя зовут Андрей, собака Бублик", "score": 0.9},  # dup of profile
        {"id": "7", "kind": "episode", "text": "Пользователь: как дела?\nАссистент: отлично", "score": 0.5},  # in history
        {"id": "9", "kind": "episode", "text": "Пользователь: любимый чай?\nАссистент: зелёный", "score": 0.4},
    ]
    history = [{"role": "user", "content": "как дела?"}, {"role": "assistant", "content": "отлично"}]
    out = svc.compose("как зовут мою собаку?", profile=profile, memories=memories, summary="Говорили о чае.",
                      history=history)
    assert [m["role"] for m in out["messages"]] == ["system", "user", "assistant", "user"]
    system = out["system"]
    assert "Бублик" in system and "Говорили о чае." in system and "зелёный" in system
    assert system.count("Бублик") == 1
    assert [m["id"] for m in out["memories_used"]] == ["9"]


def test_persona_set_persists_and_reset(tmp_path):
    svc = make_service(tmp_path)
    default_name = svc.persona.name
    svc.update_persona({"name": "Ника", "temperature": 0.3})
    svc2 = make_service(tmp_path)
    assert svc2.persona.name == "Ника" and svc2.persona.temperature == 0.3
    with pytest.raises(ValueError):
        svc.update_persona({"bogus": 1})
    assert svc2.reset_persona().name == default_name
    assert make_service(tmp_path).persona.name == default_name


def test_personality_does_not_import_or_store_memory():
    """§4.1: memory is a separate module reached through the host; no direct imports, no local DB."""
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            for n in names:
                assert not n.startswith(("va_memory", "sqlite3")), f"{path.name} imports {n}"
                assert n.split(".")[-1] not in ("memory", "embeddings"), f"{path.name} imports {n}"
