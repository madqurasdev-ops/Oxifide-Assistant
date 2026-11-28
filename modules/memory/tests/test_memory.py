import pytest

from va_memory.config import EmbeddingSettings, MemoryConfig, MemorySettings
from va_memory.embeddings import HashingEmbedder, build_embedder, cosine
from va_memory.service import MemoryService
from va_memory.store import MemoryStore


def make_service(tmp_path, mode="local-hash", **mem):
    cfg = MemoryConfig(memory=MemorySettings(**mem), embedding=EmbeddingSettings(mode=mode), data_dir=tmp_path)
    return MemoryService(cfg, MemoryStore(tmp_path / "db.sqlite3"), build_embedder(cfg.embedding))


def turn(svc, user, assistant, session="default"):
    svc.ingest("user", user, session)
    return svc.ingest("assistant", assistant, session)


def test_default_embedder_is_local_hash(tmp_path):
    svc = make_service(tmp_path)
    assert isinstance(svc.embedder, HashingEmbedder)
    assert svc.stats()["embedding_space"] == "local:hash256"
    assert MemoryConfig(data_dir=tmp_path).db_path.name == "memory.sqlite3"


def test_hashing_embedder_similarity_and_determinism():
    e = HashingEmbedder(256)
    a, b, c = e.embed(["моя собака любит гулять", "собака гуляет в парке", "курс биткоина вырос"])
    assert abs(cosine(a, a) - 1) < 1e-6
    assert cosine(a, b) > cosine(a, c)
    assert HashingEmbedder(256).embed(["моя собака любит гулять"])[0] == a  # deterministic across instances


def test_ingest_session_and_episode_memory(tmp_path):
    svc = make_service(tmp_path)
    first = svc.ingest("user", "как дела?", "s1")
    assert first["memory_id"] is None and first["needs_summary"] is False
    out = svc.ingest("assistant", "отлично", "s1")
    assert out["memory_id"] is not None and out["embed_requests"] == []
    sess = svc.get_session("s1")
    assert sess["summary"] is None
    assert sess["messages"] == [{"role": "user", "content": "как дела?"}, {"role": "assistant", "content": "отлично"}]
    assert svc.get_session("other")["messages"] == []
    hits = svc.search("как дела", min_score=0.1)["hits"]
    assert hits and hits[0]["kind"] == "episode" and isinstance(hits[0]["id"], str) and hits[0]["ts"]


def test_remember_profile_search_kinds_and_profile(tmp_path):
    svc = make_service(tmp_path, min_score=0.1)
    fid = svc.remember("Пользователя зовут Андрей, у него собака по кличке Бублик")["id"]
    turn(svc, "какая погода?", "солнечно")
    hits = svc.search("как зовут мою собаку?")["hits"]
    assert hits[0]["id"] == fid and hits[0]["kind"] == "profile"
    assert all(h["kind"] == "episode" for h in svc.search("погода", kinds=["episode"])["hits"])
    assert svc.search("собака", exclude_ids=[fid])["hits"] == [] or all(
        h["id"] != fid for h in svc.search("собака", exclude_ids=[fid])["hits"])
    assert svc.get_profile()["facts"][0]["id"] == fid
    with pytest.raises(ValueError):
        svc.remember("x", kind="summary")


def test_summarization_handshake(tmp_path):
    svc = make_service(tmp_path, summarize_after=6, keep_recent=2, recent_messages=10)
    assert svc.summarize_now("default")["needs_llm"] is False
    needs = [turn(svc, f"вопрос {i}", f"ответ {i}")["needs_summary"] for i in range(4)]
    assert needs[-1] is True  # 8 messages > 6
    req = svc.summarize_now("default")
    assert req["needs_llm"] and req["request_id"] and "Не более" in req["system"]
    assert req["prompt"].count("\n") + 1 == 6  # 8 - keep_recent(2)
    assert svc.summarize_now("default")["needs_llm"] is False  # no duplicate while one is pending

    res = svc.upsert_summary("default", "Пользователь задавал вопросы 0-2.", request_id=req["request_id"])
    assert res["summarized_count"] == 6
    sess = svc.get_session("default")
    assert sess["summary"]["text"].startswith("Пользователь задавал")
    assert sess["messages"][0]["content"] == "вопрос 3"  # summarized ones dropped from the verbatim window
    with pytest.raises(KeyError):
        svc.upsert_summary("default", "again", request_id=req["request_id"])
    # rolling: the next request folds the previous summary in
    for i in range(4, 8):
        turn(svc, f"вопрос {i}", f"ответ {i}")
    assert svc.summarize_now("default")["prompt"].startswith("Предыдущая заметка: Пользователь задавал")


def test_upsert_summary_by_range_and_force(tmp_path):
    svc = make_service(tmp_path)
    turn(svc, "a", "b")
    req = svc.summarize_now(force=True)
    assert req["needs_llm"] and req["covers_from"] and req["covers_to"]
    svc.store.drop_pending(req["request_id"])
    res = svc.upsert_summary("default", "сводка", covers_from=req["covers_from"], covers_to=req["covers_to"])
    assert res["summarized_count"] == 2 and svc.get_session()["messages"] == []


def test_external_embedding_mode(tmp_path):
    svc = make_service(tmp_path, mode="external", embed_turns=False)
    out = svc.remember("любит зелёный чай")
    assert out["embed_requests"] == [{"id": out["id"], "text": "любит зелёный чай"}]
    assert svc.search("чай")["hits"] == []  # no vectors yet, no query vector
    svc.store_embeddings([{"id": out["id"], "vector": [1.0, 0.0, 0.0]}], "nvidia:e")
    hits = svc.search("чай", query_embedding={"space": "nvidia:e", "vector": [0.9, 0.1, 0.0]})["hits"]
    assert hits[0]["id"] == out["id"]
    assert svc.search("чай", query_embedding={"space": "gemini:x", "vector": [1.0, 0.0, 0.0]})["hits"] == []


def test_forget(tmp_path):
    svc = make_service(tmp_path)
    mid = svc.remember("временный факт")["id"]
    assert svc.forget(mid)["deleted"] and not svc.forget(mid)["deleted"]
    with pytest.raises(ValueError):
        svc.forget("not-a-number")


def test_stats_last_summary_at_is_null_then_iso(tmp_path):
    svc = make_service(tmp_path)
    assert svc.stats()["last_summary_at"] is None
    svc.upsert_summary("s1", "краткая сводка")
    ts = svc.stats()["last_summary_at"]
    from datetime import datetime
    assert datetime.fromisoformat(ts).tzinfo is not None  # ISO 8601 with offset (UTC)


def test_forget_last_deletes_newest_memory_overall_and_per_session(tmp_path):
    svc = make_service(tmp_path)
    assert svc.forget_last() == {"deleted": False, "id": None, "kind": None}
    turn(svc, "моя собака Рекс", "запомнил", session="s1")
    fact = svc.remember("люблю чай")["id"]
    before = svc.stats()["memories"]
    out = svc.forget_last()
    assert out == {"deleted": True, "id": fact, "kind": "profile"}
    assert svc.stats()["memories"] == before - 1
    out = svc.forget_last("s1")
    assert out["deleted"] is True and out["kind"] == "episode"
    assert svc.forget_last("s1")["deleted"] is False


def test_clear_requires_confirm_and_wipes_everything(tmp_path):
    svc = make_service(tmp_path)
    turn(svc, "привет", "здравствуй")
    svc.remember("люблю чай")
    svc.upsert_summary("default", "сводка")
    with pytest.raises(ValueError):
        svc.clear(False)
    with pytest.raises(ValueError):
        svc.clear("yes")  # type: ignore[arg-type]
    assert svc.stats()["memories"] == 3
    out = svc.clear(True)
    assert out == {"deleted_memories": 3, "deleted_summaries": 1, "deleted_messages": 2}
    st = svc.stats()
    assert st["memories"] == st["messages"] == st["pending_summaries"] == 0 and st["last_summary_at"] is None
    assert svc.get_session("default")["messages"] == [] and svc.get_session("default")["summary"] is None
