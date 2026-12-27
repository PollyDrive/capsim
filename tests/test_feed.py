"""Лента: круг знакомых, отбор по интересам и цена внимания."""

import random
from uuid import uuid4

import pytest

from capsim.common.mechanics import MECHANICS
from capsim.db.memory_repository import InMemoryRepository
from capsim.domain.events import PublishPostAction, TrendInfluenceEvent
from capsim.domain.feed import form_circles, leisure, notices, reading_cost, show
from capsim.domain.person import Person
from capsim.domain.trend import Trend
from capsim.engine.simulation_engine import SimulationEngine

SIMULATION = uuid4()
MORNING, EVENING = 5.0, 800.0


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(7)


def person(science=3.0, **changes):
    values = dict(profession="Teacher", simulation_id=SIMULATION, interests={"Knowledge": science, "Economics": 5 - science},
                  energy_level=3.0, time_budget=3.0, social_status=3.0, trend_receptivity=3.0, financial_capability=3.0)
    return Person(**{**values, **changes})


def post(author, coverage="Middle", topic="SCIENCE"):
    return Trend.create_from_action(topic, author.id if author else None, SIMULATION, 3.0, coverage, sentiment="Positive")


def world(*agents):
    engine = SimulationEngine(InMemoryRepository())
    engine.agents, engine.end_time = list(agents), 10_000.0
    return engine


def share_noticed(reader, trend, at=MORNING):
    return sum(notices(reader, trend, at) for _ in range(1000)) / 1000


def test_circles_are_mutual_and_mostly_like_minded():
    scholars, traders = [person(4.8) for _ in range(20)], [person(0.2) for _ in range(20)]
    everyone = scholars + traders
    form_circles(everyone)
    by_id = {p.id: p for p in everyone}
    assert all(p.circle and p.id not in p.circle for p in everyone)
    assert all(p.id in by_id[friend].circle for p in everyone for friend in p.circle)
    own = {p.id for p in scholars}
    ties = [friend in own for p in scholars for friend in p.circle]
    assert sum(ties) / len(ties) > 0.7


def test_low_coverage_reaches_only_the_circle():
    author, friend, stranger = person(), person(), person(5.0)
    friend.follow(author.id)
    assert show([author, friend, stranger], post(author, "Low")) == [friend]
    assert show([author, friend, stranger], post(author, "High")) == [friend, stranger]


def test_answer_always_reaches_the_one_it_is_for():
    author, asker, stranger = person(), person(science=0.0), person()
    answer = post(author, "Low")
    answer.answers_to = asker.id
    assert show([author, asker, stranger], answer) == [asker]
    assert notices(asker, answer, MORNING)
    answer.coverage_level = "Middle"
    assert show([author, asker, stranger], answer)[0] is asker


def test_algorithm_prefers_interested_people():
    author, keen, cold = person(), [person(4.8) for _ in range(30)], [person(0.5) for _ in range(30)]
    shown = show([author, *keen, *cold], post(author))
    assert len(shown) == 36 and sum(p in keen for p in shown) >= 28


def test_people_stop_at_their_topics_and_friends():
    author, keen, cold = person(), person(4.5), person(1.5)
    assert share_noticed(keen, post(author)) > share_noticed(cold, post(author)) + 0.3
    before = share_noticed(cold, post(author))
    cold.follow(author.id)
    assert share_noticed(cold, post(author)) > before * 2


def test_busy_people_scroll_past():
    author, reader = person(), person(4.5)
    assert leisure(reader, MORNING) == pytest.approx(1.0, abs=0.01)
    reader.time_budget = 1.0
    assert leisure(reader, MORNING) < 0.4  # с утра истратил почти весь день
    assert leisure(reader, EVENING) == 1.0  # к вечеру столько и должно остаться
    reader.time_budget = 0.0
    assert share_noticed(reader, post(author)) == 0
    assert not notices(reader, post(None), MORNING)


def test_reading_takes_time():
    author, reader, idle = person(), person(5.0), person(5.0, time_budget=0.0)
    for p in (reader, idle):
        p.follow(author.id)
    engine = world(author, reader, idle)
    trend = post(author, "High")
    engine.active_trends[str(trend.trend_id)] = trend
    event = TrendInfluenceEvent(MORNING, trend.trend_id)
    event.process(engine)
    assert set(event.readers) == {reader.id}
    assert reader.time_budget == pytest.approx(3.0 - MECHANICS["FEED"]["read_cost"])


def test_anxious_posts_take_longer_unless_the_reader_is_calm():
    spec, reader, calm = MECHANICS["FEED"], person(), person(calm=1.0)
    trend = post(person())
    for sentiment in ("Positive", "Funny", "Angry"):
        trend.sentiment = sentiment
        assert reading_cost(reader, trend) == spec["read_cost"]
    trend.sentiment = "Negative"
    assert reading_cost(reader, trend) == pytest.approx(spec["read_cost"] + spec["worry"])
    assert reading_cost(calm, trend) == spec["read_cost"]
    trend = post(None)  # новость города не пролистывают
    trend.sentiment = "Negative"
    engine = world(reader)
    engine.active_trends[str(trend.trend_id)] = trend
    TrendInfluenceEvent(MORNING, trend.trend_id, only=reader.id).process(engine)
    assert reader.time_budget == pytest.approx(3.0 - spec["read_cost"] - spec["worry"], abs=0.0051)  # время хранится до сотых


def test_everyone_with_time_reads_the_city():
    assert share_noticed(person(0.1), post(None, "High")) == 1.0


def test_reply_brings_the_author_into_the_circle():
    author, reader = person(), person()
    engine = world(author, reader)
    trend = post(author, "High")
    engine.active_trends[str(trend.trend_id)] = trend
    PublishPostAction(reader.id, "SCIENCE", 30.0, trigger_trend_id=trend.trend_id).process(engine)
    assert reader.circle == [author.id] and author.circle == []


def test_deceived_reader_drops_the_crook(monkeypatch):
    monkeypatch.setitem(MECHANICS["FRAUD"], "chance", 1.0)
    crook, naive = person(profession="Fraudster"), person(5.0, trend_receptivity=4.5)
    naive.follow(crook.id)
    engine = world(crook, naive)
    trend = post(crook, "High")
    trend.purpose = "scam"
    engine.active_trends[str(trend.trend_id)] = trend
    event = TrendInfluenceEvent(MORNING, trend.trend_id)
    event.process(engine)
    assert event.victims and naive.circle == []


def test_circle_forgets_the_oldest():
    me, room = person(), MECHANICS["FEED"]["circle_max"]
    authors = [uuid4() for _ in range(room + 1)]
    for author in authors:
        me.follow(author)
    assert me.circle == authors[1:]
    me.follow(authors[1])  # снова ответил старому знакомому
    assert me.circle[-1] == authors[1] and len(me.circle) == room
