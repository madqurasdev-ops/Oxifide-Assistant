from va_music.backends import StubBackend


async def test_play_resume_pause_cycle():
    b = StubBackend()
    assert (await b.now_playing()).status == "stopped"
    r = await b.play()
    assert r["status"] == "playing" and r["track"]["title"] == "Кукла колдуна"
    assert (await b.pause())["status"] == "paused"
    np = await b.now_playing()
    assert np.status == "paused" and np.track.artist == "Король и Шут"


async def test_play_query_queues_matches_and_next_prev_wrap():
    b = StubBackend()
    r = await b.play(query="кино")
    assert r["found"] and r["track"]["artist"] == "Кино"
    await b.play()
    assert (await b.next())["track"]["artist"] == "Кино"  # queue of one wraps
    b2 = StubBackend()
    await b2.play()
    assert (await b2.prev())["track"]["title"] == "Bohemian Rhapsody"
    assert (await b2.next())["track"]["title"] == "Кукла колдуна"


async def test_play_unknown_query_and_uri():
    b = StubBackend()
    assert (await b.play(query="nothing like this"))["found"] is False
    assert (await b.play(uri="stub://track/3"))["track"]["title"] == "Numb"
    assert (await b.play(uri="stub://nope"))["found"] is False


async def test_search_is_case_insensitive_and_limited():
    b = StubBackend()
    assert [t.title for t in await b.search("LINKIN")] == ["Numb"]
    assert len(await b.search("", limit=2)) == 2
