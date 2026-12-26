"""Политика: казна, выборы, решения мэра, петиции, скандалы и отставка."""

import random

import pytest

from capsim.domain import politics
from capsim.domain.events import PaydayEvent, TrendInfluenceEvent, WakeUpEvent
from capsim.domain.politics import (
    CAMPS, POLITICS, Campaign, CampaignEvent, CouncilEvent, ElectionEvent, Mayor, Petition, PetitionEvent,
    ReferendumEvent, ResignationEvent, ScandalEvent, SpeechEvent, likes, main_camp, needs, next_time, views)
from capsim.domain.world_events import CATALOG, LawEvent
from capsim.db.memory_repository import InMemoryRepository
from capsim.engine.journal import Journal
from capsim.engine.simulation_engine import SimulationEngine
from tests.test_mechanics import person, world
from tests.test_schedule import WORKER


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(11)


@pytest.fixture(autouse=True)
def everyone_votes(monkeypatch):
    monkeypatch.setitem(POLITICS["APOLITICAL"], "share", 0.0)


def town(size=20, treasury=20.0, **changes):
    engine = world(*(person(first_name=f"Имя{i}", last_name="Я", **changes) for i in range(size)))
    engine.hall.treasury = treasury
    return engine


def with_mayor(engine, camp="care", since=-1440.0, greed=0.0):
    mayor = engine.agents[0]
    mayor.greed = greed
    engine.hall.mayor = Mayor(mayor.id, camp, since)
    return mayor


def planned(engine, kind):
    return [e.event for e in engine.event_queue if isinstance(e.event, kind)]


def test_every_law_is_known_to_every_camp():
    for camp in CAMPS.values():
        assert set(camp["laws"]) == set(CATALOG["LAWS"])


def test_needs_cover_every_law():
    assert set(needs(town())) == set(CATALOG["LAWS"])


def test_next_time_is_always_ahead():
    assert next_time(0.0, 10) == 120
    assert next_time(120.0, 10) == 120 + 1440
    assert next_time(0.0, 8) == 1440


def test_views_follow_life():
    poor, rich = person("Artist", financial_capability=0.1), person("Artist", financial_capability=4.5)
    assert sum(views(poor).values()) == pytest.approx(1)
    assert views(poor)["care"] > views(rich)["care"]
    before = views(rich)["order"]
    rich.cheated = 1.0
    assert views(rich)["order"] > before


# --- казна

def test_payday_sends_the_tax_to_the_treasury():
    engine = town(1, 0.0, financial_capability=1.0, routine=WORKER)
    worker = engine.agents[0]
    worker.worked = 540.0
    PaydayEvent(600.0, worker.id).process(engine)
    earned = worker.financial_capability - 1.0
    assert earned > 0
    assert engine.hall.treasury == pytest.approx(earned / 9, rel=0.05)


def test_benefit_is_limited_by_the_treasury():
    rich, broke = (town(1, money, profession="Unemployed", routine=WORKER) for money in (5.0, 0.0))
    for engine in (rich, broke):
        WakeUpEvent(1440.0, engine.agents[0].id).process(engine)
    assert rich.agents[0].financial_capability > broke.agents[0].financial_capability
    assert rich.hall.treasury < 5.0 and broke.hall.treasury == 0.0


def test_laws_move_money_between_people_and_treasury():
    for law in ("payout", "tax"):
        engine = town(10, 5.0)
        total = 5.0 + sum(p.financial_capability for p in engine.agents)
        LawEvent(0.0, law).process(engine)
        assert engine.hall.treasury + sum(p.financial_capability for p in engine.agents) == pytest.approx(total)
        assert engine.hall.treasury >= -1e-9


def test_treasury_never_goes_below_zero():
    engine = town(5, 0.1)
    assert engine.hall.spend(3.0) == pytest.approx(0.1)
    assert engine.hall.treasury == 0.0


def test_tax_break_and_tax_never_overlap():
    engine = town(10, 50.0)
    LawEvent(0.0, "tax_break").process(engine)
    assert engine.hall.tax_rate(engine) == 0.0
    assert not {"tax", "tax_break"} & set(needs(engine))


# --- выборы

def test_campaign_leads_to_a_mayor():
    engine = town()
    CampaignEvent(120.0).process(engine)
    assert len(engine.hall.campaign.candidates) == 3
    assert len(planned(engine, SpeechEvent)) == 9
    assert sum(engine.hall.poll(engine).values()) == pytest.approx(1)

    engine.current_time = 720.0
    ElectionEvent(720.0).process(engine)
    hall = engine.hall
    assert hall.mayor.id in hall.last_vote["count"]
    assert hall.opposition and hall.opposition != hall.mayor.id
    assert hall.campaign is None
    assert hall.next_election == 120 + 3 * 1440


def test_mayor_runs_again():
    engine = town()
    mayor = with_mayor(engine)
    CampaignEvent(4440.0).process(engine)
    assert engine.hall.campaign.candidates[mayor.id] == "care"


def test_campaign_speech_wins_sympathy():
    engine = town(2)
    author, reader = engine.agents
    engine.hall.campaign = Campaign({author.id: "care"}, 720.0)
    speech = SpeechEvent(author.id, "HEALTH", 200.0, "Слова", "campaign", "Positive")
    speech.process(engine)
    assert speech.created_trend.speech == "Слова"
    engine.hall.heard(reader, speech.created_trend)
    assert reader.sympathy[author.id] > 0


def test_criticism_lowers_trust():
    engine = town(3)
    with_mayor(engine)
    speech = SpeechEvent(engine.agents[1].id, "HEALTH", 200.0, "Плохо", "critic", "Negative")
    speech.process(engine)
    engine.hall.heard(engine.agents[2], speech.created_trend)
    assert engine.agents[2].trust < 0


# --- решения

def test_mayor_answers_fraud_with_patrols():
    engine = town()
    with_mayor(engine, "order")
    engine.hall.victims_today = 10
    CouncilEvent(240.0).process(engine)
    law, = planned(engine, LawEvent)
    assert law.code == "patrol" and "Подпись: мэр" in law.text
    assert engine.hall.victims_today == 0


def test_patrols_get_in_the_way_of_fraud():
    engine = town()
    LawEvent(0.0, "patrol").process(engine)
    assert engine.fraud_factor() < 0.5
    assert engine.hall.treasury < 20.0


def test_people_petition_when_the_mayor_is_deaf(monkeypatch):
    engine = town()
    with_mayor(engine, "growth")
    monkeypatch.setattr(politics, "needs", lambda *_: {"payout": 0.6})
    CouncilEvent(240.0).process(engine)
    assert not planned(engine, LawEvent)
    assert planned(engine, PetitionEvent)[0].law == "payout"


@pytest.mark.parametrize("signed, passed", [(20, True), (1, False)])
def test_petition_needs_signatures(signed, passed):
    engine = town(financial_capability=0.1)
    hall = engine.hall
    hall.petition = Petition("payout", engine.agents[0].id, 720.0, {p.id for p in engine.agents[:signed]})
    ReferendumEvent(720.0, "payout").process(engine)
    assert bool(planned(engine, LawEvent)) is passed
    assert hall.petition is None


def test_petition_event_opens_signing():
    engine = town(financial_capability=0.1)
    PetitionEvent(300.0, "payout").process(engine)
    petition = engine.hall.petition
    assert petition.signed == {petition.author}
    assert planned(engine, ReferendumEvent)


def test_law_changes_trust_by_views():
    engine = town(2)
    with_mayor(engine)
    fan, critic = engine.agents
    fan.financial_capability = fan.comfort = 0.1
    critic.profession, critic.comfort = "Businessman", 5.0
    LawEvent(0.0, "payout").process(engine)
    assert likes(fan, "payout") > likes(critic, "payout")
    assert fan.trust > critic.trust


# --- скандалы и отставка

def test_greedy_mayor_steals_and_gets_caught(monkeypatch):
    engine = town()
    mayor = with_mayor(engine, greed=1.0)
    monkeypatch.setitem(POLITICS["GREED"], "exposed", 1.0)
    CouncilEvent(240.0).process(engine)
    stolen = engine.hall.mayor.stolen
    assert stolen > 0
    scandal, = planned(engine, ScandalEvent)

    treasury, trust = engine.hall.treasury, engine.agents[1].trust
    scandal.process(engine)
    assert engine.hall.treasury == pytest.approx(treasury + stolen / 2)
    assert engine.agents[1].trust < trust
    assert mayor.social_status < 3.0


def test_distrust_ends_the_term():
    engine = town()
    with_mayor(engine)
    for p in engine.agents:
        p.trust = -0.9
    CouncilEvent(240.0).process(engine)
    resignation, = planned(engine, ResignationEvent)
    resignation.process(engine)
    assert engine.hall.mayor is None
    assert planned(engine, CampaignEvent)[0].timestamp == 120 + 1440


def test_empty_treasury_makes_the_city_dirty():
    engine = town(treasury=0.0)
    CouncilEvent(240.0).process(engine)
    dirty, = planned(engine, politics.DirtyCityEvent)
    dirty.process(engine)
    assert "politics-dirty" in engine.conditions


# --- аполитичные

def test_apolitical_never_vote_sign_or_run(monkeypatch):
    engine = town(20, energy_level=4.0)
    monkeypatch.setitem(POLITICS["APOLITICAL"], "share", 0.5)
    idle = {p.id for p in engine.agents if politics.indifference(p)}
    assert 0 < len(idle) < 20 and idle == {p.id for p in engine.agents if politics.indifference(p)}

    for _ in range(10):
        assert not idle & set(politics.pick_candidates(engine))
    voters = [p for p in engine.agents if p.id not in idle]
    engine.hall.campaign = Campaign({voters[0].id: "care"}, 720.0)
    monkeypatch.setitem(POLITICS["ELECTION"], "turnout", 1.0)
    ElectionEvent(720.0).process(engine)
    assert engine.hall.last_vote["count"] == {voters[0].id: len(voters)}

    monkeypatch.setitem(POLITICS["PETITION"], "sign", 1.0)
    PetitionEvent(800.0, "payout").process(engine)
    petition = engine.hall.petition
    assert petition and petition.author not in idle


def test_politicians_and_candidates_always_vote(monkeypatch):
    monkeypatch.setitem(POLITICS["APOLITICAL"], "share", 1.0)
    engine = town(3)
    assert politics.indifference(person("Politician")) is None
    runner, other, _ = engine.agents
    engine.hall.campaign = Campaign({runner.id: "care"}, 720.0)
    assert engine.hall.abstains(runner) is None and engine.hall.abstains(other)
    assert engine.hall.poll(engine) == {runner.id: 1.0}


# --- целый мир

@pytest.mark.asyncio
async def test_a_whole_world_has_politics():
    records = []
    engine = SimulationEngine(InMemoryRepository(), journal=Journal(listener=records.append))
    await engine.initialize(30, 5, engine.db_repo.config)
    await engine.run_simulation()

    halls = [r["hall"] for r in records if r.get("hall")]
    assert records[0]["hall"] and all(h["treasury"] >= 0 for h in halls)
    assert sum(r["type"] == "ElectionEvent" for r in records) >= 2
    assert any(h["mayor"] for h in halls) and any(h["campaign"] for h in halls)
    speeches = [r["post"] for r in records if r.get("post") and r["post"].get("purpose") == "campaign"]
    assert speeches and all(s["text"] for s in speeches)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [1, 2, 3])
async def test_tiny_worlds_survive(size, monkeypatch):
    monkeypatch.setitem(POLITICS["APOLITICAL"], "share", 0.7)
    engine = SimulationEngine(InMemoryRepository())
    await engine.initialize(size, 5, engine.db_repo.config)
    await engine.run_simulation()
    assert engine.hall.treasury >= 0
