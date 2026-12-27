"""Проверки поломок, из-за которых за симуляцией нельзя было наблюдать."""

import asyncio
import random
from collections import Counter
from uuid import uuid4

import pytest

from capsim.common.topic_mapping import get_all_topic_codes
from capsim.db.memory_repository import InMemoryRepository
from capsim.domain.events import (
    EnergyRecoveryEvent, EventPriority, PublishPostAction, TrendInfluenceEvent,
)
from capsim.domain.person import Person
from capsim.domain.trend import Trend
from capsim.engine.journal import Journal
from capsim.engine.simulation_engine import PriorityEvent, SimulationEngine


async def _instant(_minutes):
    return None


def make_person(profession, simulation_id):
    return Person(
        profession=profession,
        simulation_id=simulation_id,
        interests={"Knowledge": 4.5, "Creativity": 2.0},
        energy_level=3.0,
        time_budget=3.0,
        social_status=3.0,
        trend_receptivity=2.0,
    )


@pytest.fixture(scope="module")
def run():
    """Полтора дня мира из 40 человек."""
    async def simulate():
        random.seed(7)
        records = []
        repo = InMemoryRepository()
        saved_trends = []

        async def save_trends(trends):
            saved_trends.extend(trends)

        repo.bulk_create_trends = save_trends
        engine = SimulationEngine(repo, journal=Journal(listener=records.append), pacer=_instant)
        await engine.initialize(40, 1.5, repo.config)
        await engine.run_simulation()
        return engine, records, saved_trends

    return asyncio.run(simulate())


def test_queue_orders_by_time_then_importance():
    early = PriorityEvent(EventPriority.SYSTEM, 10.0, None)
    late = PriorityEvent(EventPriority.LOW, 20.0, None)
    assert early < late and not late < early

    system = PriorityEvent(EventPriority.SYSTEM, 10.0, None)
    action = PriorityEvent(EventPriority.AGENT_ACTION, 10.0, None)
    assert system < action


def test_time_never_goes_back(run):
    _, records, _ = run
    times = [r["t"] for r in records]
    assert times == sorted(times)


def test_system_events_do_not_multiply(run):
    _, records, _ = run
    kinds = [r["type"] for r in records]
    assert kinds.count("EnergyRecoveryEvent") <= 1.5 * 1440 / EnergyRecoveryEvent.INTERVAL_MIN
    # За полтора дня каждый просыпается один или два раза и получает не больше двух зарплат
    for kind in ("WakeUpEvent", "PaydayEvent"):
        times = Counter(r["agent_id"] for r in records if r["type"] == kind)
        assert times and max(times.values()) <= 2, kind


def test_sleeping_people_do_nothing(run):
    engine, records, _ = run
    people = {str(a.id): a for a in engine.agents}
    deeds = [r for r in records if r["type"] in ("PublishPostAction", "PurchaseAction", "SelfDevAction") and r["changes"]]
    # Дело начинают на пару минут позже, чем решились
    assert deeds and all(people[r["agent_id"]].awake(r["t"]) or people[r["agent_id"]].awake(r["t"] - 15) for r in deeds)
    for record in records:
        assert all(people[reader].awake(record["t"]) for reader in record.get("readers", {}))


def test_posts_use_known_topics_and_reach_interested_readers(run):
    _, records, _ = run
    assert {r["post"]["topic"] for r in records if "post" in r} <= set(get_all_topic_codes())
    touched = [v for r in records for v in r.get("readers", {}).values()]
    assert any(touched) and not all(touched)


def test_affinity_ignores_topic_spelling():
    person = make_person("Developer", uuid4())
    assert person.get_affinity_for_topic("SCIENCE") == person.get_affinity_for_topic("Science")
    assert person.get_affinity_for_topic("SCIENCE") != person.get_affinity_for_topic("SPIRITUAL")


def test_reading_is_applied_once(monkeypatch):
    monkeypatch.setattr("capsim.domain.events.notices", lambda *_: True)  # иначе читатель может пролистать пост
    engine = SimulationEngine(InMemoryRepository())
    simulation_id = uuid4()
    author, reader = (make_person("Teacher", simulation_id) for _ in range(2))
    engine.agents = [author, reader]
    reader.energy_level = 3.0
    reader.trend_receptivity = 2.0
    trend = Trend.create_from_action("SCIENCE", author.id, simulation_id, 3.0, "High", sentiment="Positive")
    engine.active_trends[str(trend.trend_id)] = trend

    event = TrendInfluenceEvent(5.0, trend.trend_id)
    aligned = reader.interests.get("Knowledge", 0.0) > 3.0
    expected = event._calculate_reader_effects("Positive", aligned, reader)
    event.process(engine)

    assert reader.energy_level == pytest.approx(3.0 + expected["energy_level"])
    assert reader.trend_receptivity == pytest.approx(2.0 + expected["trend_receptivity"])


def test_people_keep_interest_in_the_feed(run):
    engine, records, _ = run
    assert not [a for a in engine.agents if a.trend_receptivity < 0.1]
    second_day = [r for r in records if "post" in r and r["t"] >= 1440]
    assert len(second_day) > 20


def test_journal_replays_to_the_final_state(run):
    engine, records, _ = run
    state = {a["id"]: dict(a["state"]) for a in records[0]["agents"]}
    for record in records[1:]:
        for agent_id, changes in record["changes"].items():
            for name, (old, new) in changes.items():
                assert state[agent_id][name] == pytest.approx(old, abs=1e-3)
                state[agent_id][name] = new
    for agent in engine.agents:
        for name, value in state[str(agent.id)].items():
            assert value == pytest.approx(float(getattr(agent, name)), abs=1e-3)


def test_reply_threads_are_real_and_saved(run):
    _, records, saved = run
    posts = {r["post"]["id"]: r for r in records if "post" in r}
    readers = {}
    for r in records:
        for reader in r.get("readers", {}):
            readers.setdefault(r["trend_id"], set()).add(reader)

    replies = [r for r in posts.values() if r["post"]["parent_id"]]
    assert 0 < len(replies) < len(posts)
    for reply in replies:
        assert reply["agent_id"] in readers[reply["post"]["parent_id"]]

    parents = {str(t["trend_id"]): t["parent_trend_id"] for t in saved}
    assert parents
    for trend_id, parent in parents.items():
        assert (str(parent) if parent else None) == posts[trend_id]["post"]["parent_id"]


def test_interactions_are_aggregated_per_trend():
    engine = SimulationEngine(InMemoryRepository())
    trend_id = uuid4()
    for _ in range(3):
        engine.add_to_batch_update({"type": "trend_interaction", "trend_id": trend_id})
    assert engine._aggregated_trends == [{"trend_id": trend_id, "interaction_count": 3}]


def test_post_without_trigger_is_not_a_reply():
    engine = SimulationEngine(InMemoryRepository())
    author = make_person("Blogger", uuid4())
    author.energy_level = author.time_budget = author.trend_receptivity = 4.0
    engine.agents = [author]
    popular = Trend.create_from_action("CULTURE", uuid4(), author.simulation_id, 3.0)
    popular.total_interactions = 50
    engine.active_trends[str(popular.trend_id)] = popular

    event = PublishPostAction(author.id, "CULTURE", 60.0)
    event.process(engine)
    assert event.created_trend.parent_trend_id is None


def test_day_is_spread_until_evening(run):
    """Лента не должна пустеть к вечеру."""
    _, records, _ = run
    posts = [r["clock"] for r in records if "post" in r and r["day"] == 0]
    morning = sum("08:00" <= c < "16:00" for c in posts)
    evening = sum("16:00" <= c <= "23:59" for c in posts)
    assert evening > 0.5 * morning


def test_poor_person_earns_from_usual_income():
    from capsim.common.economic_balance import EconomicBalanceManager
    person = make_person("Developer", uuid4())
    person.financial_capability = person.baseline_finance = 3.0
    person.financial_capability = 0.0
    assert EconomicBalanceManager().calculate_daily_income(person) > 3.0


def _world_after(*events, hours=0.0):
    from capsim.domain.world_events import CityNewsEvent, LawEvent, WeatherEvent
    kinds = {"weather": WeatherEvent, "law": LawEvent}

    async def simulate():
        repo = InMemoryRepository()
        engine = SimulationEngine(repo)
        await engine.initialize(20, 2, repo.config)
        for kind, code in events:
            engine.intervene(kinds[kind](0.0, code))
        await engine._process_interventions()
        engine.current_time += hours * 60
        return engine
    return asyncio.run(simulate())


def test_weather_replaces_weather_and_laws_add_up():
    engine = _world_after(("weather", "sun"), ("weather", "storm"), ("law", "tax"), ("law", "quiet"))
    assert {c.code for c in engine.active_conditions()} == {"storm", "tax", "quiet"}
    assert engine.recovery_factor() < 1
    assert {engine.choose_sentiment("SPORT") for _ in range(40)} == {"Positive", "Funny"}  # тревожное запрещено


def test_conditions_expire():
    engine = _world_after(("weather", "storm"), ("law", "tax"), hours=6)
    assert {c.code for c in engine.active_conditions()} == {"tax"}
    assert engine.recovery_factor() == 1


def test_mood_shifts_tone_only_for_its_topic():
    engine = _world_after(("law", "tax"))
    random.seed(1)
    share = lambda topic: sum(engine.choose_sentiment(topic) in ("Positive", "Funny") for _ in range(600)) / 600
    assert share("ECONOMIC") < 0.25 and 0.4 < share("SPORT") < 0.6
