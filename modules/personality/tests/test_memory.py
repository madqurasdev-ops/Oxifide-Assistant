import pytest

from va_personality.config import EmbeddingSettings, MemorySettings, PersonalityConfig
from va_personality.embeddings import HashingEmbedder, build_embedder, cosine
from va_personality.memory import MemoryStore
from va_personality.service import PersonalityService


def make_service(tmp_path, mode="local-hash", **mem):
    cfg = PersonalityConfig(memory=MemorySettings(**mem), embedding=EmbeddingSettings(mode=mode), data_dir=tmp_path)
    return PersonalityService(cfg, MemoryStore(tmp_path / "db.sqlite3"), build_embedder(cfg.embedding))


def test_hashing_embedder_similarity():
    e = HashingEmbedder(256)
    a, b, c = e.embed(["моя собака любит гулять", "собака гуляет в парке", "курс биткоина вырос"])
    assert abs(cosine(a, a) - 1) < 1e-6
    assert cosine(a, b) > cosine(a, c)


def test_build_context_shape(tmp_path):
    svc = make_service(tmp_path)
    ctx = svc.build_context("Привет!")
    msgs = ctx["messages"]
    assert msgs[0]["role"] == "system" and svc.persona.name in msgs[0]["content"]
    assert msgs[-1] == {"role": "user", "content": "Привет!"}
    assert ctx["chat_options"]["max_tokens"] == svc.persona.max_tokens


def test_recent_turns_and_fact_retrieval(tmp_path):
    svc = make_service(tmp_path, min_score=0.1)
    svc.memory_add("Пользователя зовут Андрей, у него собака по кличке Бублик")
    svc.remember("как дела?", "отлично")
    ctx = svc.build_context("как зовут мою собаку?")
    roles = [m["role"] for m in ctx["messages"]]
    assert roles == ["system", "user", "assistant", "user"]
    assert "Бублик" in ctx["messages"][0]["content"]
    assert any(m["kind"] == "fact" for m in ctx["memories_used"])


def test_summarization_handshake(tmp_path):
    svc = make_service(tmp_path, summarize_after=6, keep_recent=2, recent_messages=10)
    req = None
    for i in range(4):
        out = svc.remember(f"вопрос {i}", f"ответ {i}")
        req = req or out["summarize_request"]
    assert req is not None  # 8 messages > 6
    assert len([m for m in req["messages"] if m["role"] != "system"]) == 6  # 8 - keep_recent(2)
    # no duplicate request while one is pending
    assert svc.remember("ещё", "ещё")["summarize_request"] is None

    res = svc.apply_summary(req["request_id"], "Пользователь задавал вопросы 0-2.")
    assert res["summarized_count"] == 6
    ctx = svc.build_context("что дальше?")
    assert "Краткое содержание" in ctx["messages"][0]["content"]
    assert ctx["messages"][1]["content"] == "вопрос 3"  # summarized ones dropped from the verbatim window
    with pytest.raises(KeyError):
        svc.apply_summary(req["request_id"], "again")


def test_external_embedding_mode(tmp_path):
    svc = make_service(tmp_path, mode="external", embed_turns=False)
    out = svc.memory_add("любит зелёный чай")
    assert out["embed_requests"] == [{"memory_id": out["memory_id"], "text": "любит зелёный чай"}]
    assert svc.build_context("чай")["memories_used"] == []  # no vectors yet, no query vector
    svc.store_embeddings([{"memory_id": out["memory_id"], "vector": [1.0, 0.0, 0.0]}], "nvidia:e")
    ctx = svc.build_context("чай", query_embedding={"space": "nvidia:e", "vector": [0.9, 0.1, 0.0]})
    assert ctx["memories_used"][0]["memory_id"] == out["memory_id"]
    # other space never matches
    assert svc.search("чай", query_embedding={"space": "gemini:x", "vector": [1.0, 0.0, 0.0]}) == []


def test_persona_update_persists(tmp_path):
    svc = make_service(tmp_path)
    svc.update_persona({"name": "Ника", "temperature": 0.3})
    svc2 = make_service(tmp_path)
    assert svc2.persona.name == "Ника" and svc2.persona.temperature == 0.3
    with pytest.raises(ValueError):
        svc.update_persona({"bogus": 1})


def test_forget(tmp_path):
    svc = make_service(tmp_path)
    mid = svc.memory_add("временный факт")["memory_id"]
    assert svc.store.delete_memory(mid) and not svc.store.delete_memory(mid)
