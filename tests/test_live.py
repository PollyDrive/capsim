"""Тесты живой ленты."""

import asyncio
import json
import time
from collections import Counter
from itertools import count
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from capsim.common.topic_mapping import get_all_topic_codes
from capsim.domain.politics import HallNewsEvent
from capsim.domain.trend import TONES
from capsim.domain.world_events import CATALOG
from capsim.live.app import create_app
from capsim.live.storyteller import PaidApi, Purse, Storyteller, Subscription
from capsim.live.pins import HALF_LIFE_MIN, PIN_FROM, Pins
from capsim.live.voice import ABOUT, AGREE, DISAGREE, MANNERS, PHRASES, SCAMS, manner_of, write_post, write_reply
from capsim.live.world import SPEEDS, World


def _collect(socket, until, seconds=8.0):
    """Читает сообщения, пока условие не выполнится."""
    seen, deadline = [], time.monotonic() + seconds
    while time.monotonic() < deadline:
        seen.extend(socket.receive_json())
        if until(seen):
            return seen
    raise AssertionError("condition not met")


def test_text_is_stable_for_the_same_post():
    assert write_post("a", "SPORT", "Positive", "dry") == write_post("a", "SPORT", "Positive", "dry")
    to = {"name": "Анна", "sentiment": "Negative", "text": "", "about": None}
    assert write_reply("a", "Positive", to) == write_reply("a", "Positive", to)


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
            assert client.get(f"/api/posts/{answer['parent']['id']}/thread").json()[1:]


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
        self.requests, self.numbers = [], count()
        self.reply = reply or (lambda posts: [{"number": p["номер"], "text": f"слова {next(self.numbers)}"} for p in posts])
        self.messages = self

    async def create(self, **request):
        self.requests.append(request)
        posts = json.loads(request["messages"][0]["content"])["написать"]
        answer = self.reply(posts)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=1000, output_tokens=200), content=[
            SimpleNamespace(type="text", text=json.dumps({"posts": answer}))])


PRICE = 1000 * 0.1e-6 + 200 * 0.5e-6  # один ответ FakeClaude


def test_claude_writes_replies_in_order_and_journal_keeps_words(tmp_path):
    claude = FakeClaude()
    world = World(agents=50, days=1, journal_dir=tmp_path, storyteller=Storyteller(writer=PaidApi(client=claude)))
    with TestClient(create_app(world)) as client:
        with client.websocket_connect("/ws") as socket:
            socket.receive_json()
            socket.send_json({"command": "watching", "value": True})
            socket.send_json({"command": "speed", "value": SPEEDS[2]})
            seen = _collect(socket, lambda m: sum(x["kind"] == "post" and x["post"]["by_claude"] for x in m) >= 3, seconds=40)
    posts = [x["post"] for x in seen if x["kind"] == "post"]
    assert [p["seq"] for p in posts] == sorted(p["seq"] for p in posts)
    written = [p for p in posts if p["by_claude"]]
    assert all(p["parent"] and p["text"].startswith("слова ") for p in written)
    briefs = [b for r in claude.requests for b in json.loads(r["messages"][0]["content"])["написать"]]
    assert all(b["характер"] and b["начало_ветки"] for b in briefs)
    records = [json.loads(line) for line in next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert {r["post_id"] for r in records if r["type"] == "text"} >= {p["id"] for p in written}


def test_claude_is_not_called_while_nobody_watches():
    async def until(ready):
        async with asyncio.timeout(40):
            while not ready():
                await asyncio.sleep(0.02)

    async def scenario():
        claude = FakeClaude()
        world = World(agents=50, days=1, storyteller=Storyteller(writer=PaidApi(client=claude)))
        replies = lambda: sum(p["parent"] is not None for p in world.posts.values())
        world.set_speed(SPEEDS[3])
        await world.start()
        try:
            viewer = world.join()  # вкладка открыта, но человека перед ней нет
            await until(lambda: replies() >= 3)
            assert not claude.requests and not world._waiting

            world.set_speed(SPEEDS[2])
            world.watch(viewer, True)
            await until(lambda: any(p["by_claude"] for p in world.posts.values()))

            world._watching[viewer] = time.monotonic()  # страница давно молчит
            await asyncio.sleep(0.1)
            asked, known = len(claude.requests), replies()
            world.set_speed(SPEEDS[3])
            await until(lambda: replies() >= known + 3)
            assert len(claude.requests) == asked and world.status == "running"
        finally:
            await world.stop()
    asyncio.run(scenario())


def test_season_spending_never_exceeds_the_limit(tmp_path):
    path = tmp_path / "spending.json"

    async def scenario():
        claude = FakeClaude()
        teller = Storyteller(Purse(0.01, path), PaidApi(client=claude))
        teller.begin(3)
        for _ in range(100):
            await teller.write([{"автор": "А"}])
        assert not teller.active and 0 < teller.purse.spent <= 0.01
        assert teller.purse.spent == pytest.approx(len(claude.requests) * PRICE)

        # Перезапуск сервера и новый мир в том же сезоне денег не добавляют
        again = Storyteller(Purse(0.01, path), PaidApi(client=claude))
        again.begin(3)
        assert again.purse.spent == pytest.approx(teller.purse.spent)
        again.begin(4)
        assert again.purse.spent == 0 and again.active
    asyncio.run(scenario())


def test_lost_answer_is_counted_as_paid(tmp_path):
    async def scenario():
        slow = Storyteller(Purse(0.01), PaidApi(client=FakeClaude(lambda posts: TimeoutError())))
        await slow.write([{"автор": "А"}])
        assert slow.purse.spent > 0.001
        refusal = RuntimeError("no")
        refusal.status_code = 429
        refused = Storyteller(Purse(0.01), PaidApi(client=FakeClaude(lambda posts: refusal)))
        await refused.write([{"автор": "А"}])
        assert refused.purse.spent == pytest.approx(0)
    asyncio.run(scenario())
    broken = tmp_path / "spending.json"
    broken.write_text("{")
    purse = Purse(0.2, broken)
    purse.begin(1)
    assert purse.left == 0


# --- характеры, ветки и закреплённое ----------------------------------------


def test_every_manner_has_phrases_of_its_own():
    for manner in MANNERS:
        for topic in get_all_topic_codes():
            assert all(len(PHRASES[manner][topic][tone]) >= 7 for tone in TONES)
    assert {manner_of(str(i), "Doctor") for i in range(200)} == set(MANNERS)
    assert manner_of("a", "Doctor") == manner_of("a", "Doctor")


def test_scams_ask_for_money_on_every_topic():
    ordinary = {text for topics in PHRASES.values() for tones in topics.values() for posts in tones.values() for text, _ in posts}
    for topic in get_all_topic_codes():
        for tone in ("Positive", "Negative"):
            assert len(SCAMS[topic][tone]) >= 4 and not ordinary & set(SCAMS[topic][tone])
            assert write_post("x", topic, tone, "dry", scam=True) in SCAMS[topic][tone]


def test_every_city_event_has_answers_about_it():
    events = {event.code for event in HallNewsEvent.__subclasses__()}
    assert events and "politics" not in events
    for code in {*events, *CATALOG["WEATHER"], *CATALOG["LAWS"], "news", "speech", "critic", "petition", "ad", "scam", "fraud", "market"}:
        assert all(len(ABOUT[code][tone]) >= 3 for tone in TONES), code


def test_thread_stays_on_topic_and_does_not_repeat():
    said, thread = Counter(), []
    to = {"name": None, "sentiment": "Positive", "text": "Город выбирает мэра.", "about": "campaign"}
    for n in range(len(ABOUT["campaign"]["Negative"])):
        thread.append(write_reply(str(n), "Negative", to, thread, said))
    assert set(thread) == set(ABOUT["campaign"]["Negative"])

    # Своих слов больше нет: дальше короткие реплики, тоже без повторов
    for n in range(10):
        thread.append(write_reply(f"more {n}", "Negative", to, thread, said))
    assert len(set(thread)) == len(thread) and not any("{" in text for text in thread)

    neighbour = {"name": "Анна", "sentiment": "Negative", "text": thread[0], "about": None}
    answers = [write_reply(str(n), "Negative", neighbour) for n in range(60)]
    assert {a.replace("Анна", "{name}") for a in answers} <= set(AGREE)
    assert write_reply("x", "Positive", neighbour).replace("Анна", "{name}") in DISAGREE


def test_posts_do_not_repeat_while_there_are_fresh_ones():
    said, shelf = Counter(), PHRASES["dry"]["SPORT"]["Negative"]
    texts = [write_post(str(i), "SPORT", "Negative", "dry", said) for i in range(len(shelf))]
    assert len(set(texts)) == len({text for text, _ in shelf})


def test_pins_hold_hot_threads_and_let_them_go():
    pins = Pins()
    pins.warm("quiet", PIN_FROM * 50 / 2, 0)
    pins.warm("hot", PIN_FROM * 50, 0)
    assert pins.refresh(0, 50) and pins.pinned == ["hot"]
    assert not pins.refresh(HALF_LIFE_MIN, 50) and pins.pinned == ["hot"]
    assert pins.refresh(HALF_LIFE_MIN * 1.3, 50) and pins.pinned == []
    for n in range(5):
        pins.warm(str(n), PIN_FROM * 50 + n, 1000)
    pins.refresh(1000, 50)
    assert pins.pinned == ["4", "3", "2"]


def test_thread_is_shown_whole():
    world = World(agents=5, days=1)

    def add(post_id, parent=None):
        root = world.posts[parent]["root"] if parent else post_id
        world.posts[post_id] = {"id": post_id, "root": root, "parent": {"id": parent} if parent else None}

    for post_id, parent in (("a", None), ("other", None), ("b", "a"), ("c", "a"), ("d", "b"), ("e", "d")):
        add(post_id, parent)
    whole = [("a", 0), ("b", 1), ("d", 2), ("e", 3), ("c", 1)]
    assert [(p["id"], p["depth"]) for p in world.thread("a")] == whole
    assert [(p["id"], p["depth"]) for p in world.thread("e")] == whole
    assert world.thread("nope") == []


def test_storyteller_survives_bad_answers_and_gives_up_without_access():
    async def scenario():
        odd = Storyteller(writer=PaidApi(client=FakeClaude(lambda posts: [{"number": 9, "text": "мимо"}, {"number": 1, "text": " "}])))
        assert await odd.write([{"автор": "А"}, {"автор": "Б"}]) == [None, None] and odd.active

        denied = RuntimeError("no")
        denied.status_code = 401
        closed = Storyteller(writer=PaidApi(client=FakeClaude(lambda posts: denied)))
        assert await closed.write([{"автор": "А"}]) == [None]
        assert not closed.active and closed.problem

        flaky = Storyteller(writer=PaidApi(client=FakeClaude(lambda posts: TimeoutError())))
        for _ in range(3):
            await flaky.write([{"автор": "А"}])
        assert not flaky.active
    asyncio.run(scenario())


def test_subscription_never_gets_paid_keys_and_reports_expired_login(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "key-of-another-bill")
    monkeypatch.setenv("OPENCODE_API_KEY", "key-of-another-bill")
    program = tmp_path / "claude"

    def pretend(answer):
        program.write_text(f"#!/bin/sh\ncat > /dev/null\nenv > {tmp_path}/env\ncat <<'END'\n{json.dumps(answer)}\nEND\n")
        program.chmod(0o755)

    async def scenario():
        teller = Storyteller(Purse(2), Subscription(program=str(program)))
        pretend({"is_error": False, "structured_output": {"posts": [{"number": 1, "text": "Иду голосовать."}]}})
        assert await teller.write([{"начало_ветки": "Выборы"}]) == ["Иду голосовать."]
        assert "key-of-another-bill" not in (tmp_path / "env").read_text() and teller.purse.spent == 1

        pretend({"is_error": True, "result": "Failed to authenticate: run claude auth login"})
        assert await teller.write([{"начало_ветки": "Выборы"}]) == [None]
        assert teller.purse.spent == 1 and "войти" in teller.problem
    asyncio.run(scenario())
