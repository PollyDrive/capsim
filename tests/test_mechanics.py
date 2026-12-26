"""Механики общества: настроение, вдохновение, покупки, законы о доходах, мошенники."""

import random
from collections import Counter
from uuid import uuid4

import pytest

from capsim.common.economic_balance import economic_balance_manager
from capsim.common.mechanics import MECHANICS, headcount
from capsim.common.topic_mapping import get_all_topic_codes
from capsim.db.memory_repository import InMemoryRepository
from capsim.domain.events import PublishPostAction, PurchaseAction, SelfDevAction, TrendInfluenceEvent
from capsim.domain.person import Person
from capsim.domain.trend import Trend, side
from capsim.domain.world_events import LawEvent
from capsim.engine.simulation_engine import SimulationEngine

SIMULATION = uuid4()
INTERESTS = {"Economics": 3.0, "Wellbeing": 3.0, "Spirituality": 3.0, "Knowledge": 3.5, "Creativity": 3.0, "Society": 3.0}


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(11)


def person(profession="Teacher", **changes):
    values = dict(profession=profession, simulation_id=SIMULATION, interests=dict(INTERESTS), energy_level=3.0,
                  time_budget=3.0, social_status=3.0, trend_receptivity=3.0, financial_capability=3.0)
    return Person(**{**values, **changes})


def world(*agents):
    engine = SimulationEngine(InMemoryRepository())
    engine.agents = list(agents)
    engine.end_time = 10_000.0
    return engine


def publish(engine, author, topic="SCIENCE", sentiment="Positive", purpose=None):
    trend = Trend.create_from_action(topic, author.id, SIMULATION, 3.0, "High", sentiment=sentiment)
    trend.purpose = purpose
    engine.active_trends[str(trend.trend_id)] = trend
    return trend


def positive_share(engine, *args, **kwargs):
    return sum(side(engine.choose_sentiment(*args, **kwargs)) == "Positive" for _ in range(1500)) / 1500


def test_tone_follows_energy_money_and_what_was_read():
    engine = world()
    happy = person(energy_level=5.0, feed_mood=1.0)
    broke = person(energy_level=0.5, feed_mood=-1.0)
    broke.financial_capability = 0.0
    assert positive_share(engine, "HEALTH", happy) > positive_share(engine, "HEALTH", broke) + 0.3
    assert broke.tone_shift("ECONOMIC") < broke.tone_shift("HEALTH")


def test_reply_picks_up_the_tone_of_the_post():
    author = person()
    engine = world(author)
    good, bad = publish(engine, author), publish(engine, author, sentiment="Negative")
    assert positive_share(engine, "SCIENCE", author, good) > positive_share(engine, "SCIENCE", author, bad) + 0.1


def test_inspiring_posts_lead_to_self_development_of_that_kind():
    reader = person()
    for _ in range(10):
        reader.absorb_post("CULTURE", "Positive", aligned=True)
    assert reader.inspiration == 1.0
    kinds = Counter(reader.choose_virtue() for _ in range(400))
    assert kinds.most_common(1)[0][0] == "art"

    def urge(who):
        return sum(who.decide_action_v18(None, 100.0) == "SelfDev" for _ in range(800))
    assert urge(reader) > urge(person()) * 1.2


def test_self_development_has_a_kind_and_something_to_write_about():
    athlete = person("Athlete", interests={**INTERESTS, "Wellbeing": 4.5}, inspiration=0.8)
    event = SelfDevAction(athlete.id, 10.0)
    event.process(world(athlete))
    assert event.virtue in MECHANICS["VIRTUES"]
    assert athlete.on_mind in MECHANICS["VIRTUES"][event.virtue]["topics"]
    assert athlete.inspiration == 0.0


def test_self_development_costs_more_energy_than_a_post():
    for name in MECHANICS["VIRTUES"]:
        student, author = person(), person()
        student.choose_virtue = lambda name=name: name
        SelfDevAction(student.id, 10.0).process(world(student))
        PublishPostAction(author.id, "HEALTH", 10.0).process(world(author))
        if name != "sport":  # спорт сразу возвращает часть сил
            assert student.energy_level <= author.energy_level, name


def test_expensive_purchase_is_named_and_shown_off(monkeypatch):
    monkeypatch.setitem(MECHANICS["SHOW_OFF"], "chance", 1.0)
    buyer = person("Businessman", financial_capability=5.0, desire=0.9)
    engine = world(buyer)
    event = PurchaseAction(buyer.id, "L3", 10.0)
    event.process(engine)
    assert event.item in {good["item"] for good in MECHANICS["GOODS"]["L3"]}
    assert buyer.desire == 0.0
    posts = [e.event for e in engine.event_queue if isinstance(e.event, PublishPostAction)]
    assert len(posts) == 1 and posts[0].tone > 0 and posts[0].topic == "ECONOMIC"


def test_food_gives_strength_and_clothes_do_not(monkeypatch):
    change = {}
    for good in MECHANICS["GOODS"]["L1"]:
        monkeypatch.setitem(MECHANICS["GOODS"], "L1", [good])
        buyer = person(energy_level=2.0)
        PurchaseAction(buyer.id, "L1", 10.0).process(world(buyer))
        change[good["item"]] = buyer.energy_level - 2.0
    assert change["продукты"] > 0 > change["одежда"]


def test_attention_costs_status_and_topic_leaves_the_mind():
    star = person(social_status=4.5, on_mind="CULTURE")
    PublishPostAction(star.id, "CULTURE", 10.0).process(world(star))
    assert star.social_status == pytest.approx(4.5 - MECHANICS["ATTENTION_COST"]["High"])
    assert star.on_mind is None


def test_income_laws_change_the_pay():
    engine = world()
    LawEvent(0.0, "raise").process(engine)
    assert engine.income_factor() == pytest.approx(1.2)

    def earned(factor):
        worker = person("Worker", financial_capability=1.0)
        return economic_balance_manager.pay_shift(worker, 1.0, factor)
    assert earned(1.4) == pytest.approx(earned(1.0) * 1.4)


def test_fraudster_takes_money_only_from_the_gullible(monkeypatch):
    monkeypatch.setitem(MECHANICS["FRAUD"], "chance", 1.0)
    crook = person("Fraudster", financial_capability=1.0)
    naive, sceptic = person(trend_receptivity=4.0), person(trend_receptivity=1.0)
    engine = world(crook, naive, sceptic)
    # Охват не полный, поэтому мошенник пробует несколько раз
    event = None
    while not (event and event.victims):
        event = TrendInfluenceEvent(5.0, publish(engine, crook, "CONSPIRACY", purpose="scam").trend_id)
        event.process(engine)
    assert set(event.victims) == {naive.id}
    assert naive.financial_capability + crook.financial_capability == pytest.approx(4.0)
    assert naive.trend_receptivity < 4.0
    assert sceptic.financial_capability == 3.0


def test_crook_cheats_only_with_his_own_posts(monkeypatch):
    monkeypatch.setitem(MECHANICS["FRAUD"], "chance", 1.0)
    crook, naive = person("Fraudster"), person(trend_receptivity=4.0)
    engine = world(crook, naive)
    bait, plain = PublishPostAction(crook.id, "SCIENCE", 5.0), PublishPostAction(naive.id, "SCIENCE", 5.0)
    bait.process(engine)
    plain.process(engine)
    answer = PublishPostAction(crook.id, "SCIENCE", 100.0, trigger_trend_id=plain.created_trend.trend_id)
    answer.process(engine)
    assert [e.created_trend.purpose for e in (bait, plain, answer)] == ["scam", None, None]
    for _ in range(20):
        event = TrendInfluenceEvent(105.0, answer.created_trend.trend_id)
        event.process(engine)
        assert not event.victims


def test_population_is_split_without_losses(monkeypatch):
    known = InMemoryRepository().config["professions"]
    assert set(MECHANICS["POPULATION"]) == set(known) == set(Person.BASE_AFFINITIES)
    for total in (1, 7, 50, 100):
        assert sum(headcount(total, known).values()) == total
    monkeypatch.setitem(MECHANICS["POPULATION"], "Student", 0.5)
    assert headcount(100, known)["Student"] > 20
    assert "Student" not in headcount(100, {"Teacher", "Doctor"})


def test_every_profession_can_be_born():
    ranges = {p: {k: tuple(v) for k, v in s["attributes"].items()}
              for p, s in InMemoryRepository().config["professions"].items()}
    for profession in ranges:
        born = Person.create_random_agent(profession, SIMULATION, ranges)
        assert born.choose_topic() in get_all_topic_codes()
        assert profession in economic_balance_manager.config.income_coefficients
