"""Тренды: темы заражают, надоедают и остывают, а зритель видит, с чего началось."""

import random

import pytest

from capsim.common.mechanics import MECHANICS
from capsim.domain.events import PublishPostAction, TrendInfluenceEvent
from capsim.domain.world_events import CityNewsEvent
from capsim.live.waves import Waves
from capsim.live.world import World
from tests.test_mechanics import person, publish, world

SPEC = MECHANICS["TRENDS"]
USUAL = {"ECONOMIC": .5, "SPORT": .1, "CULTURE": .4}


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(5)


def share(reader, topic, tries=600):
    return sum(reader.choose_topic() == topic for _ in range(tries)) / tries


def test_a_hit_makes_readers_write_about_the_same():
    calm, caught = person(), person()
    hit = publish(world(), person(), "SPORT")
    caught.absorb_post("SPORT", "Positive", True, hit.trend_id, spark=1.0)
    assert share(caught, "SPORT") > 2 * share(calm, "SPORT")
    assert caught.lured_by("SPORT") in (hit.trend_id, None) and calm.lured_by("SPORT") is None
    assert any(caught.lured_by("SPORT") for _ in range(20))


def test_repeats_make_the_topic_boring_and_time_heals():
    reader = person()
    for _ in range(40):
        reader.absorb_post("SPORT", "Positive", True, spark=SPEC["spark"])
        reader.calm_down()
    bored = share(reader, "SPORT")
    assert reader.weary["SPORT"] > 0.6 and bored < share(person(), "SPORT")
    for _ in range(300):
        reader.calm_down()
    assert reader.weary["SPORT"] < 0.05 and reader.hooked["SPORT"] < 0.01


def test_writing_lets_the_topic_go():
    author = person()
    author.absorb_post("SCIENCE", "Positive", True, spark=1.0)
    before = author.hooked["SCIENCE"]
    PublishPostAction(author.id, "SCIENCE", 10.0).process(world(author))
    assert author.hooked["SCIENCE"] == pytest.approx(before * SPEC["vented"])


def test_picked_up_post_is_weaker_than_the_source(monkeypatch):
    first, second = person(), person()
    engine = world(first, second)
    monkeypatch.setitem(SPEC, "hit", 1000.0)
    start = PublishPostAction(first.id, "SPORT", 5.0)
    start.process(engine)
    assert start.created_trend.spark == 1.0
    echo = PublishPostAction(second.id, "SPORT", 60.0)
    echo.because = start.created_trend.trend_id
    echo.process(engine)
    assert echo.created_trend.spark == pytest.approx(SPEC["passed"])


def test_news_from_a_god_catches_the_city():
    reader = person()
    engine = world(reader)
    news = CityNewsEvent(5.0, "На площади нашли дверь", "CONSPIRACY", "Negative")
    news.process(engine)
    TrendInfluenceEvent(6.0, news.created_trend.trend_id).process(engine)
    assert reader.hooked["CONSPIRACY"] > 0.3 and reader.hooked_by["CONSPIRACY"] == news.created_trend.trend_id


def test_old_posts_do_not_push_to_write():
    engine = world()
    old, fresh = publish(engine, person()), publish(engine, person())
    old.posted_at, old.base_virality_score = 0.0, 5.0
    fresh.posted_at, fresh.base_virality_score = 1000.0, 1.0
    engine.current_time = 1010.0
    assert engine.talk_of_the_town() is fresh
    engine.current_time = 5000.0
    assert engine.talk_of_the_town() is None


def test_usual_topics_sum_to_one():
    assert sum(world(person(), person("Athlete")).usual_topics().values()) == pytest.approx(1)


# --- что видит зритель

def flood(waves, start, count, source=None, reply=False, topic="SPORT", step=4.0):
    for n in range(count):
        waves.note(f"{topic}{start}-{n}", topic, start + n * step, source, reply)
    return start + count * step


def test_wave_grows_cools_and_ends():
    waves = Waves(USUAL)
    for n in range(20):
        waves.note(f"e{n}", "ECONOMIC", n * 5.0)
    waves.note("start", "SPORT", 100.0)
    now = flood(waves, 101.0, 14, "start")
    assert waves.refresh(now)
    wave, = waves.describe()
    assert wave["topic"] == "SPORT" and wave["growing"] and wave["origin"] == "start" and wave["caught"] == 14
    assert wave["lift"] > 1.5

    cooled = False
    for hour in range(12):
        now = flood(waves, now, 12, topic="ECONOMIC", step=5.0)
        waves.refresh(now)
        cooled = cooled or any(not w["growing"] for w in waves.describe())
    assert cooled and not waves.describe()


def test_origin_is_found_through_a_chain():
    waves = Waves(USUAL)
    waves.note("start", "SPORT", 0.0)
    waves.note("middle", "SPORT", 1.0, "start")
    flood(waves, 2.0, 12, "middle", step=1.0)
    waves.refresh(20.0)
    assert waves.describe()[0]["origin"] == "start"


def test_talk_in_one_thread_or_pure_chance_is_not_a_trend():
    for reply, source in ((True, "start"), (False, None)):
        waves = Waves(USUAL)
        waves.note("start", "SPORT", 0.0)
        flood(waves, 1.0, 14, source, reply)
        waves.refresh(60.0)
        assert waves.surge("SPORT") > 2 and not waves.describe()


def test_page_learns_who_suggested_the_topic():
    live = World(agents=2)
    from tests.test_town import person as resident
    base = {"t": 1.0, "day": 0, "clock": "08:01", "changes": {}}
    live._on_record({**base, "type": "start", "agents": [{**resident(i), "profession": "Doctor"} for i in range(2)]})
    raw = {"topic": "SPORT", "sentiment": "Positive", "parent_id": None, "coverage": "High"}
    live._on_record({**base, "type": "PublishPostAction", "seq": 1, "agent_id": "agent-0", "post": {**raw, "id": "a"}})
    live._on_record({**base, "type": "PublishPostAction", "seq": 2, "agent_id": "agent-1", "because": "a", "post": {**raw, "id": "b"}})
    assert live.posts["b"]["because"] == {"id": "a", "author_id": "agent-0", "text": live.posts["a"]["text"]}
    assert live.posts["a"]["because"] is None and live.timelines["agent-1"][-1]["because"] == "a"
    assert live.trace("a")["people"][0]["deeds"][0]["what"] == "post"
