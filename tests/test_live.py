"""Тесты живой ленты."""

import asyncio
import json
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from capsim.common.topic_mapping import get_all_topic_codes
from capsim.live.app import create_app
from capsim.live.storyteller import Storyteller
from capsim.live.voice import NEWS, PROFESSION_VOICE, REPLIES, write_post
from capsim.live.world import SPEEDS, World


def _collect(socket, until, seconds=8.0):
    """Читает сообщения, пока условие не выполнится."""
    seen, deadline = [], time.monotonic() + seconds
    while time.monotonic() < deadline:
        seen.extend(socket.receive_json())
        if until(seen):
            return seen
    raise AssertionError("condition not met")


def test_every_topic_and_profession_has_a_voice():
    for topic in get_all_topic_codes():
        for sentiment in ("Positive", "Negative"):
            for profession in PROFESSION_VOICE:
                assert write_post("x", topic, sentiment, profession)
    assert set(NEWS) == set(get_all_topic_codes())
    assert len(REPLIES) == 4


def test_text_is_stable_for_the_same_post():
    reply_to = {"name": "Анна", "sentiment": "Negative"}
    assert write_post("a", "SPORT", "Positive", "Worker", reply_to) == write_post("a", "SPORT", "Positive", "Worker", reply_to)


def test_feed_streams_posts_with_reach_and_writes_journal(tmp_path):
    with TestClient(create_app(World(agents=20, days=1, journal_dir=tmp_path))) as client:
        with client.websocket_connect("/ws") as socket:
            snapshot = socket.receive_json()[0]
            assert snapshot["kind"] == "snapshot" and len(snapshot["agents"]) == 20

            socket.send_json({"command": "speed", "value": SPEEDS[-1]})
            seen = _collect(socket, lambda m: any(x["kind"] == "reach" and x["read"] for x in m))
            post = next(x["post"] for x in seen if x["kind"] == "post")
            assert post["text"]

            profile = client.get(f"/api/agents/{post['author_id']}").json()
            assert any(item.get("post_id") == post["id"] for item in profile["timeline"])
        assert client.get("/api/agents/unknown").status_code == 404
        assert "<html" in client.get("/").text

    lines = next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["type"] == "start" and len(lines) > 1


def test_pause_stops_the_clock_and_restart_makes_a_new_world():
    with TestClient(create_app(World(agents=10, days=1))) as client, client.websocket_connect("/ws") as socket:
        first = socket.receive_json()[0]
        socket.send_json({"command": "speed", "value": SPEEDS[-1]})
        socket.send_json({"command": "pause"})
        _collect(socket, lambda m: any(x["kind"] == "clock" and x["paused"] for x in m))
        stopped = [x["t"] for x in _collect(socket, lambda m: len(m) >= 3) if x["kind"] == "clock"]
        assert len(set(stopped)) == 1

        socket.send_json({"command": "restart"})
        fresh = _collect(socket, lambda m: any(x["kind"] == "snapshot" for x in m))
        snapshot = next(x for x in fresh if x["kind"] == "snapshot")
        assert snapshot["agents"][0]["id"] != first["agents"][0]["id"]
        assert not snapshot["clock"]["paused"]


def test_other_sites_cannot_control_the_world():
    with TestClient(create_app(World(agents=5, days=1))) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as socket:
                socket.receive_json()


@pytest.mark.asyncio
async def test_speed_sets_real_duration():
    world = World(agents=5, days=1)
    world.set_speed(30.0)
    started = time.monotonic()
    await world._pace(15.0)
    assert 0.4 < time.monotonic() - started < 1.0
    with pytest.raises(ValueError):
        world.set_speed(7)


@pytest.mark.asyncio
async def test_slow_viewer_gets_fresh_snapshot():
    world = World(agents=5, days=1)
    viewer = world.join()
    for _ in range(viewer.maxsize + 2):
        world._broadcast({"kind": "clock"})
    assert viewer.qsize() < 10
    assert (await viewer.get())["kind"] == "snapshot"


# --- рычаги ---------------------------------------------------------------


def _news(seen):
    return [m["post"] for m in seen if m["kind"] == "post" and m["post"]["city"]]


def test_levers_publish_city_posts_and_start_conditions():
    with TestClient(create_app(World(agents=30, days=1))) as client:
        with client.websocket_connect("/ws") as socket:
            snapshot = socket.receive_json()[0]
            assert "rain" in snapshot["weather"] and "tax" in snapshot["laws"]
            # На паузе мир стоит, но вмешаться в него можно
            socket.send_json({"command": "pause"})
            socket.send_json({"command": "weather", "value": "rain"})
            socket.send_json({"command": "law", "value": "tax"})
            socket.send_json({"command": "news", "text": "  На площади\nнашли дверь ", "topic": "SCIENCE", "sentiment": "Negative"})
            seen = _collect(socket, lambda m: len(_news(m)) == 3 and len(m[-1].get("conditions", [])) == 3)
            assert [p["city"] for p in _news(seen)] == ["weather", "law", "news"]
            assert _news(seen)[2]["text"] == "На площади нашли дверь"
            assert {c["code"] for c in seen[-1]["conditions"]} == {"rain", "tax", "news"}

            socket.send_json({"command": "end", "value": "law-tax"})
            _collect(socket, lambda m: "tax" not in {c["code"] for c in m[-1].get("conditions", [{"code": "tax"}])})


def test_people_answer_city_news():
    with TestClient(create_app(World(agents=50, days=1))) as client:
        with client.websocket_connect("/ws") as socket:
            socket.receive_json()
            socket.send_json({"command": "law", "value": "payout"})
            socket.send_json({"command": "speed", "value": SPEEDS[-1]})
            seen = _collect(socket, lambda m: any(
                x["kind"] == "post" and x["post"]["parent"] and x["post"]["parent"]["author_id"] is None for x in m))
            answer = next(x["post"] for x in seen if x["kind"] == "post" and x["post"]["parent"]
                          and x["post"]["parent"]["author_id"] is None)
            assert client.get(f"/api/posts/{answer['parent']['id']}/replies").json()


@pytest.mark.parametrize("message", [
    {"command": "weather", "value": "frogs"},
    {"command": "news", "text": "x", "topic": "NOPE", "sentiment": "Positive"},
    {"command": "news", "text": 5, "topic": "SPORT", "sentiment": "Positive"},
])
def test_unknown_levers_are_rejected(message):
    with TestClient(create_app(World(agents=5, days=1))) as client:
        with client.websocket_connect("/ws") as socket:
            socket.receive_json()
            socket.send_json(message)
            with pytest.raises(WebSocketDisconnect):
                for _ in range(100):
                    socket.receive_json()


# --- тексты от Claude -----------------------------------------------------


class FakeClaude:
    """Отвечает как Messages API, запоминая запросы."""

    def __init__(self, reply=None):
        self.requests = []
        self.reply = reply or (lambda posts: [{"number": p["номер"], "text": f"слова {p['автор']}"} for p in posts])
        self.messages = self

    async def create(self, **request):
        self.requests.append(request)
        posts = json.loads(request["messages"][0]["content"])["написать"]
        answer = self.reply(posts)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(stop_reason="end_turn", content=[
            SimpleNamespace(type="text", text=json.dumps({"posts": answer}))])


def test_claude_writes_posts_in_order_and_journal_keeps_words(tmp_path):
    claude = FakeClaude()
    world = World(agents=30, days=1, journal_dir=tmp_path, storyteller=Storyteller(limit=8, client=claude))
    with TestClient(create_app(world)) as client:
        with client.websocket_connect("/ws") as socket:
            socket.receive_json()
            socket.send_json({"command": "speed", "value": SPEEDS[2]})
            seen = _collect(socket, lambda m: sum(x["kind"] == "post" for x in m) >= 14, seconds=20)
    posts = [x["post"] for x in seen if x["kind"] == "post"]
    assert [p["seq"] for p in posts] == sorted(p["seq"] for p in posts)
    written = [p for p in posts if p["by_claude"]]
    assert len(written) == 8 and all(p["text"].startswith("слова ") for p in written)
    assert sum(len(json.loads(r["messages"][0]["content"])["написать"]) for r in claude.requests) == 8
    records = [json.loads(line) for line in next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert {r["post_id"] for r in records if r["type"] == "text"} == {p["id"] for p in written}


def test_claude_is_not_called_while_nobody_watches():
    async def until(ready):
        async with asyncio.timeout(20):
            while not ready():
                await asyncio.sleep(0.02)

    async def scenario():
        claude = FakeClaude()
        world = World(agents=30, days=1, storyteller=Storyteller(limit=1000, client=claude))
        world.set_speed(SPEEDS[2])
        await world.start()
        try:
            await until(lambda: len(world.posts) >= 5)
            assert not claude.requests and not world._waiting

            viewer = world.join()
            await until(lambda: any(p["by_claude"] for p in world.posts.values()))

            world.leave(viewer)
            asked, known = len(claude.requests), len(world.posts)
            await until(lambda: len(world.posts) >= known + 5)
            assert len(claude.requests) == asked and world.status == "running"
        finally:
            await world.stop()
    asyncio.run(scenario())


def test_storyteller_survives_bad_answers_and_gives_up_without_access():
    async def scenario():
        odd = Storyteller(client=FakeClaude(lambda posts: [{"number": 9, "text": "мимо"}, {"number": 1, "text": " "}]))
        assert await odd.write({}, [{"автор": "А"}, {"автор": "Б"}]) == [None, None] and odd.active

        denied = RuntimeError("no")
        denied.status_code = 401
        closed = Storyteller(client=FakeClaude(lambda posts: denied))
        assert await closed.write({}, [{"автор": "А"}]) == [None]
        assert not closed.active and closed.problem

        flaky = Storyteller(client=FakeClaude(lambda posts: TimeoutError()))
        for _ in range(3):
            await flaky.write({}, [{"автор": "А"}])
        assert not flaky.active
    asyncio.run(scenario())
