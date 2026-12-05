import json
from pathlib import Path

from va_personality.config import DEFAULT_NAME, LoreSettings, Persona, PersonalityConfig, load_config
from va_personality.defaults import defaults_dir, load_lore, parse_persona_markdown, truncate_to_tokens
from va_personality.service import PersonalityService

MODULE_DIR = Path(__file__).resolve().parents[1]


def make_service(tmp_path, **cfg_kw):
    cfg = PersonalityConfig(data_dir=tmp_path, **cfg_kw)
    return PersonalityService(cfg)


def test_default_persona_is_artem_from_markdown():
    p = Persona()
    assert p.name == "Артём" == DEFAULT_NAME
    prompt = p.render()
    assert "Ты — Артём" in prompt and "Мира" not in prompt
    assert "Неофициальный характер" not in prompt  # HTML comment is stripped
    assert "Язык ответа: ru." in prompt


def test_defaults_found_independent_of_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PERSONALITY_CONFIG", raising=False)
    assert defaults_dir() == MODULE_DIR / "defaults"
    assert load_config().persona.name == "Артём"


def test_example_toml_keeps_artem():
    cfg = load_config(MODULE_DIR / "personality.example.toml")
    assert cfg.persona.name == "Артём" and "Ты — Артём" in cfg.persona.render()
    assert cfg.lore.enabled == "auto"


def test_render_tolerates_braces():
    p = Persona(system_prompt="{name}: JSON вида {\"a\": 1} и {unknown}")
    assert p.render() == "Артём: JSON вида {\"a\": 1} и {unknown}"


def test_legacy_mira_override_does_not_shadow_artem(tmp_path):
    (tmp_path / "persona.override.json").write_text(json.dumps(
        {"name": "Мира", "style": "дружелюбно, коротко, по делу; без эмодзи; удобно для озвучки", "temperature": 0.3},
        ensure_ascii=False), encoding="utf-8")
    svc = make_service(tmp_path)
    assert svc.persona.name == "Артём" and svc.persona.temperature == 0.3  # real edit kept
    saved = json.loads((tmp_path / "persona.override.json").read_text(encoding="utf-8"))
    assert saved == {"version": 2, "persona": {"temperature": 0.3}}


def test_explicit_update_to_mira_is_honoured(tmp_path):
    svc = make_service(tmp_path)
    svc.update_persona({"name": "Мира"})
    assert make_service(tmp_path).persona.name == "Мира"
    assert svc.reset_persona().name == "Артём"
    assert make_service(tmp_path).persona.name == "Артём"


def test_parse_markdown():
    name, body = parse_persona_markdown("# Имя\n<!-- note -->\n\nТекст.\n")
    assert name == "Имя" and body == "Текст."


def test_truncate_to_tokens():
    text = "Абзац один.\n\n" + "Б" * 20 + "\n\n" + "В" * 200
    assert truncate_to_tokens(text, 1000) == text
    assert truncate_to_tokens(text, 20) == "Абзац один.\n\n" + "Б" * 20  # paragraph boundary within 60 chars
    assert truncate_to_tokens(text, 0) == ""


def test_lore_optional_and_limited(tmp_path):
    lore = tmp_path / "lore.md"
    assert load_lore(str(lore), 100) == ""  # missing -> nothing
    lore.write_text("# Лор\n\nМетро. " + "Тоннели. " * 400, encoding="utf-8")
    text = load_lore(str(lore), 50)
    assert text.startswith("Метро.") and len(text) <= 150

    svc = make_service(tmp_path / "d", lore=LoreSettings(file=str(lore), max_tokens=50))
    sys_msg = svc.compose("привет")["messages"][0]["content"]
    assert "Справка о мире" in sys_msg and "Метро." in sys_msg
    svc.update_persona({"name": "Ника"})  # auto: lore only for the default Артём
    assert "Справка о мире" not in svc.compose("привет")["messages"][0]["content"]
    svc_off = make_service(tmp_path / "e", lore=LoreSettings(enabled="off", file=str(lore)))
    assert "Справка о мире" not in svc_off.compose("привет")["messages"][0]["content"]


LORE_MD = """# Лор Артёма

Вводная: мир после катастрофы, жизнь под землёй.

## Станции
ВДНХ — родная станция. Чай из грибов.

## Оружие
Пневматика «Тихарь», самодельные патроны.

## Примеры
В: Что ты пьёшь по утрам?
О: Грибной чай, привычка с ВДНХ.

В: Чем стреляешь?
О: Лучше вообще не стрелять, но «Тихарь» под рукой.

В: Боишься темноты?
О: Темнота честнее, чем кажется.
"""


def test_lore_relevant_sections_and_examples(tmp_path):
    from va_personality.defaults import Lore

    lore = Lore(LORE_MD)
    assert sum(c.is_example for c in lore.chunks) == 3
    text = lore.select("чем ты стреляешь, какое оружие?", max_tokens=45)
    assert text.startswith("Вводная") and "Тихарь" in text and "Грибной чай" not in text
    text = lore.select("какой чай ты пьёшь утром", max_tokens=45)
    assert "Грибной чай" in text and "## Примеры" in text

    path = tmp_path / "artem_lore.md"
    path.write_text(LORE_MD, encoding="utf-8")
    svc = make_service(tmp_path / "d", lore=LoreSettings(file=str(path), max_tokens=45))
    sys_msg = svc.compose("чем стреляешь?")["messages"][0]["content"]
    assert "Тихарь" in sys_msg
    svc2 = make_service(tmp_path / "e", lore=LoreSettings(file=str(path), max_tokens=10, select="truncate"))
    assert "Вводная" in svc2.compose("x")["messages"][0]["content"]


def test_lore_subheadings_and_lists_are_not_orphaned():
    from va_personality.defaults import Lore

    md = ("# Лор\n\nВводная.\n\n## Характер\n\nЧего избегать:\n\n- пафоса\n- эмодзи\n\n"
          "## Примеры\n\n### О себе\n\n**Вопрос.** Как тебя зовут?\n**Ответ.** Артём.\n\n"
          "### Бытовые\n\n**Вопрос.** Поставь таймер.\n**Ответ.** Ставлю.\n")
    lore = Lore(md)
    texts = [c.text for c in lore.chunks]
    assert not any(t.startswith("#") for t in texts)  # "### О себе" is context, not a chunk
    assert "Чего избегать:\n- пафоса\n- эмодзи" in texts  # lead-in kept with its list
    out = lore.select("таймер", max_tokens=25)
    assert "Поставь таймер" in out and "Как тебя зовут" not in out
