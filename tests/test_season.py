"""Тесты сезонов и мира, который переживает перезапуск сервера."""

import asyncio
import json
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from capsim.engine.journal import Journal
from capsim.live import save
from capsim.live import world as live
from capsim.live.app import create_app
from capsim.live.season import KARMA, Chronicle, Legacy, Seasons
from capsim.live.world import World

GOOD, BAD = ({code: k for code in KARMA} for k in (1.0, -1.0))


def make(tmp_path, days=1, agents=15):
    return World(agents=agents, days=days, journal_dir=tmp_path, save_path=tmp_path / "world.pickle",
                 seasons_path=tmp_path / "seasons.json", gods_path=tmp_path / "gods.json")


def hurry(world, until=float("inf")):
    """Время летит без ожидания и замирает на отметке until."""
    world.until = until
    if "_pace" in world.__dict__:
        return

    async def pace(minutes):
        while world.now + minutes > world.until:
            world.now = max(world.now, world.until)
            await asyncio.sleep(0.01)
        world.now += minutes
    world._pace = pace


async def reach(world, test, seconds=20.0):
    for _ in range(int(seconds / 0.01)):
        if test(world):
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not met")


def records(tmp_path):
    lines = next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


# --- перезапуск сервера ----------------------------------------------------


@pytest.mark.asyncio
async def test_world_continues_after_a_restart_and_loses_no_event(tmp_path):
    first = make(tmp_path)
    hurry(first, until=400.0)
    await first.open()
    await reach(first, lambda w: w.now >= 400.0)
    first.set_speed(5.0)
    first.pause()
    first._move()
    engine, before = first._engine, first.snapshot()
    queue = Counter((e.timestamp, type(e.event).__name__) for e in engine.event_queue)
    people = {str(p.id): (p.energy_level, p.financial_capability, p.feed_mood) for p in engine.agents}
    await first.close()

    second = make(tmp_path)
    hurry(second, until=400.0)
    await second.open()
    after = second.snapshot()
    for key in ("agents", "posts", "hall", "where"):
        assert after[key] == before[key]
    assert second.now == 400.0 and second.speed == 5.0 and second.clock()["paused"]
    engine = second._engine
    assert Counter((e.timestamp, type(e.event).__name__) for e in engine.event_queue) == queue
    assert {str(p.id): (p.energy_level, p.financial_capability, p.feed_mood) for p in engine.agents} == people

    second.play()
    hurry(second)
    await reach(second, lambda w: w.status == "finished")
    await second.close()
    written = records(tmp_path)
    assert [r["seq"] for r in written] == list(range(1, len(written) + 1))
    times = [r["t"] for r in written]
    assert times == sorted(times) and times[-1] > 1300
    assert len(list(tmp_path.glob("*.jsonl"))) == 1


@pytest.mark.asyncio
async def test_after_a_crash_the_journal_forgets_what_the_world_forgot(tmp_path):
    first = make(tmp_path)
    hurry(first, until=200.0)
    await first.open()
    await reach(first, lambda w: w.now >= 200.0)
    first._save()
    saved = len(records(tmp_path))
    hurry(first, until=500.0)
    await reach(first, lambda w: w.now >= 200.0 and w._journal.mark()[0] > saved)
    first._keeper.cancel()
    await first.stop()  # сервер упал: последнего сохранения не было

    second = make(tmp_path)
    hurry(second, until=200.0)
    await second.open()
    assert second.now == 200.0 and len(records(tmp_path)) == saved
    await second.close()


def test_unfit_save_starts_a_new_world(tmp_path):
    path = tmp_path / "world.pickle"
    save.write(path, "one", {"a": 1})
    assert path.stat().st_mode & 0o777 == 0o600
    assert save.read(path, "one") == {"a": 1}
    assert save.read(path, "two") is None
    path.write_bytes(b"one\nbroken")
    assert save.read(path, "one") is None

    world = make(tmp_path)
    with TestClient(create_app(world)) as client:
        assert client.get("/healthz").status_code in (200, 404) and len(world.agents) == 15
    assert save.read(path, world._stamp)["world"]["status"] == "running"


def test_stamp_notices_new_fields_only():
    assert save.shape() == save.shape()
    assert save.shape() != save.shape(extra=(World._reset,))
    assert save.shape(names=["home0"]) != save.shape(names=["home0", "home1"])


def test_journal_continues_from_the_mark(tmp_path):
    path = tmp_path / "j.jsonl"
    journal = Journal(path)
    journal.text("а", 1.0, "первый")
    mark = journal.mark()
    journal.text("б", 2.0, "лишний")
    journal.close()
    again = Journal(path, after=mark)
    again.text("в", 3.0, "второй")
    again.close()
    assert [(r["seq"], r["text"]) for r in records(tmp_path)] == [(1, "первый"), (2, "второй")]


# --- сезоны ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_season_ends_with_results_and_a_new_world_is_born(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "KEEPER_PERIOD_SEC", 0.02)
    monkeypatch.setattr(live, "BREAK_SEC", 0.1)
    world = make(tmp_path)
    hurry(world)
    await world.open()
    residents = set(world.agents)
    await reach(world, lambda w: w.status == "finished")
    season = world.season()
    assert season["number"] == 1 and set(season["story"]["karma"]) == set(KARMA) and not season["past"]
    assert world.clock()["season"]["days"] == 1

    # Без зрителей новый мир не начинается
    await reach(world, lambda w: not w.break_left)
    await asyncio.sleep(0.1)
    assert world.status == "finished" and set(world.agents) == residents

    world.join()
    await reach(world, lambda w: not set(w.agents) & residents)
    assert world.season()["number"] == 2 or world.status == "finished"
    assert json.loads((tmp_path / "seasons.json").read_text(encoding="utf-8"))[0]["number"] == 1
    await world.close()


@pytest.mark.asyncio
async def test_pause_holds_the_break_and_an_early_restart_is_not_a_season(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "KEEPER_PERIOD_SEC", 0.02)
    monkeypatch.setattr(live, "BREAK_SEC", 0.1)
    world = make(tmp_path)
    hurry(world, until=50.0)
    await world.open()
    world.join()
    await world.restart()
    assert world.season()["number"] == 1 and not world.seasons.past

    hurry(world)
    world.pause()
    await reach(world, lambda w: w.status == "finished")
    await asyncio.sleep(0.3)
    assert world.status == "finished" and world.break_left > 0
    await world.close()


@pytest.mark.asyncio
async def test_finished_season_survives_a_restart_and_counts_once(tmp_path):
    first = make(tmp_path)
    hurry(first)
    await first.open()
    await reach(first, lambda w: w.status == "finished")
    story = first.season()["story"]
    await first.close()
    second = make(tmp_path)
    await second.open()
    await asyncio.sleep(0.05)
    assert second.status == "finished" and second.season()["story"] == story and len(second.seasons.past) == 1
    await second.close()


@pytest.mark.asyncio
async def test_karma_changes_the_next_world(tmp_path):
    worlds = {}
    for name, karma in (("good", GOOD), ("bad", BAD)):
        world = World(agents=60, days=1)
        hurry(world, until=0.0)
        world.seasons.finish({"karma": karma, "gods": []}, 7)
        await world.start()
        worlds[name] = world
        await world.stop()
    money = {name: sum(p.financial_capability for p in w._engine.agents) / 60 for name, w in worlds.items()}
    assert money["good"] > money["bad"]
    good, bad = worlds["good"]._engine, worlds["bad"]._engine
    assert good.agents[0].feed_mood > 0 > bad.agents[0].feed_mood
    assert good.fraud_factor() < 1 < bad.fraud_factor()


def test_legacy_in_words():
    assert Legacy().describe() == [] and Legacy().money == Legacy().gullibility == 1
    assert "богаче" in Legacy(GOOD).describe()[0] and "беднее" in Legacy(BAD).describe()[0]


def test_karma_compares_with_the_usual_and_stays_in_bounds():
    def world(money, victims):
        chronicle = Chronicle()
        agents = {str(i): {"state": {"financial_capability": 3.0}} for i in range(10)}
        chronicle.begin(agents)
        for agent in agents.values():
            agent["state"]["financial_capability"] = money
        chronicle.victims = victims
        return chronicle.karma(agents, 7 * 1440.0)
    usual = world(3.0 + KARMA["wealth"]["usual"], round(-KARMA["honesty"]["usual"] * 70))
    assert all(abs(k) < 0.25 for k in usual.values())
    assert world(5.0, 0)["wealth"] == world(5.0, 0)["honesty"] == 1.0
    assert world(0.0, 70)["wealth"] == world(0.0, 70)["honesty"] == -1.0


def test_banned_gods_leave_the_chronicle_and_ids_stay_private(tmp_path):
    seasons = Seasons(tmp_path / "s.json")
    seasons.finish({"karma": GOOD, "gods": [{"id": "a", "name": "Анна", "acts": 1, "touched": 2},
                                            {"id": "b", "name": "Борис", "acts": 1, "touched": 1}]}, 7)
    assert Seasons(tmp_path / "s.json").describe({"b"})[0]["gods"] == [{"name": "Анна", "acts": 1, "touched": 2}]


def test_broken_history_does_not_stop_the_server(tmp_path):
    path = tmp_path / "s.json"
    for text in ("", "[]", "{}", '[{"number": 1}]', "[1]"):
        path.write_text(text, encoding="utf-8")
        assert Seasons(path).number == 1
