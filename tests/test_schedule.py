"""Сутки: режимы, сон, смены, зарплата, ночная жизнь и чтение пропущенного."""

import random
from types import SimpleNamespace
from uuid import uuid4

import pytest

from capsim.common.mechanics import MECHANICS
from capsim.db.memory_repository import InMemoryRepository
from capsim.domain import schedule
from capsim.domain.events import EnergyRecoveryEvent, PaydayEvent, PublishPostAction, TrendInfluenceEvent, WakeUpEvent
from capsim.domain.person import Person
from capsim.domain.trend import Trend
from capsim.domain.world_events import CityNewsEvent, LawEvent
from capsim.engine.simulation_engine import SimulationEngine

SIMULATION = uuid4()
WORKER = schedule.Routine("w", "usual", False, bed=-30.0, wake=430.0, shift=(540.0, 1080.0))  # 09:00-18:00
AT_WORK, EVENING, NIGHT = 120.0, 720.0, 1140.0  # 10:00, 20:00, 03:00


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(5)


def person(profession="Developer", routine=WORKER, **changes):
    values = dict(profession=profession, simulation_id=SIMULATION, interests={"Knowledge": 5.0}, energy_level=3.0,
                  time_budget=3.0, social_status=3.0, trend_receptivity=3.0, financial_capability=2.0, routine=routine)
    return Person(**{**values, **changes})


def world(*agents):
    engine = SimulationEngine(InMemoryRepository())
    engine.agents, engine.end_time = list(agents), 10_000.0
    return engine


def crowd(profession, count):
    people = [SimpleNamespace(id=uuid4(), profession=profession, routine=None) for _ in range(count)]
    schedule.assign_routines(people)
    return [p.routine for p in people]


@pytest.mark.parametrize("profession", ["Fraudster", "Unemployed"])
def test_half_of_them_live_at_night(profession):
    assert [sum(r.nocturnal for r in crowd(profession, n)) for n in (1, 2, 3, 10)] == [0, 1, 1, 5]


def test_owls_go_to_bed_at_five_and_never_work_in_the_morning():
    owls = [r for r in crowd("Unemployed", 200) if r.chronotype == "owl" and not r.nocturnal]
    assert owls and all(4 * 60 < r.bed < 6 * 60 and 11 * 60 < r.wake < 13 * 60 for r in owls)
    assert {r.chronotype for r in crowd("Teacher", 200)} == {"lark", "usual"}
    assert "owl" in {r.chronotype for r in crowd("Artist", 50)}


def test_alarm_wakes_before_the_shift():
    for job in ("Teacher", "Artist", "ShopClerk", "Blogger"):
        assert all(r.wake < r.shift[0] for r in crowd(job, 100)), job


def test_everyone_sleeps_once_a_day_and_never_on_shift():
    for profession in MECHANICS["POPULATION"]:
        for routine in crowd(profession, 6):
            day = [schedule.activity(routine, 1440.0 + m) for m in range(0, 1440, 10)]
            assert 4 * 6 <= day.count("sleep") <= 10 * 6, profession
            if routine.shift:
                window = schedule.shift_window(routine, 2)
                inside = {schedule.activity(routine, window[0] + m) for m in range(0, int(window[1] - window[0]), 10)}
                assert inside == {"work", "lunch"}, profession


def test_day_goes_through_sleep_work_and_leisure():
    assert schedule.activity(WORKER, AT_WORK) == "work"
    assert schedule.activity(WORKER, 330.0) == "lunch"
    assert schedule.activity(WORKER, EVENING) == "free"
    assert schedule.activity(WORKER, NIGHT) == "sleep"
    assert schedule.activity(WORKER, 420.0) == "work" and schedule.activity(WORKER, 420.0, short=True) == "free"
    assert schedule.activity(None, NIGHT) == "free"


def test_sleep_restores_and_work_drains():
    sleeper, worker, lazy = person(), person(), person(routine=None)
    engine = world(sleeper, worker, lazy)
    EnergyRecoveryEvent(NIGHT).process(engine)
    gained, rested = sleeper.energy_level - 3.0, lazy.energy_level - 3.0
    assert gained > rested > 0
    worker.energy_level = 3.0
    EnergyRecoveryEvent(AT_WORK).process(engine)
    assert worker.energy_level < 3.0


def test_pay_comes_after_the_shift_for_hours_worked():
    honest, exhausted = person(financial_capability=1.0), person(financial_capability=1.0, energy_level=0.1)
    engine = world(honest, exhausted)
    t = 0.0
    while t < 640.0:
        t += EnergyRecoveryEvent.INTERVAL_MIN
        exhausted.energy_level = 0.1
        EnergyRecoveryEvent(t).process(engine)
    paydays = [e.event for e in engine.event_queue if isinstance(e.event, PaydayEvent)]
    assert {p.agent_id for p in paydays} == {honest.id}
    assert 600.0 <= paydays[0].timestamp <= 620.0  # 18:00
    paydays[0].process(engine)
    assert honest.financial_capability > 2.0 and honest.worked == 0


def test_short_day_law_does_not_cut_the_pay():
    engine = world()
    LawEvent(0.0, "short_day").process(engine)
    assert engine.short_day()
    assert schedule.paid_minutes(WORKER, True) == schedule.paid_minutes(WORKER) - 240


def test_nobody_shops_at_work_or_at_night():
    rich = person(financial_capability=5.0)
    chosen = lambda t: {rich.decide_action_v18(None, t) for _ in range(200)}
    assert chosen(AT_WORK) == {"Post"}
    assert any(a.startswith("Purchase") for a in chosen(EVENING))
    assert not any(a.startswith("Purchase") for a in chosen(840.0))  # 22:00, магазины закрыты
    assert chosen(NIGHT) == {None}


def test_evening_is_busier_than_work():
    evening, work = (schedule.eagerness("Developer", WORKER, t) for t in (EVENING, AT_WORK))
    assert evening > 3 * work
    assert schedule.eagerness("Blogger", WORKER, AT_WORK) > work  # для блогера лента и есть работа


def test_asleep_person_neither_posts_nor_reads_until_morning():
    author, reader = person(routine=None), person()
    engine = world(author, reader)
    PublishPostAction(reader.id, "SCIENCE", NIGHT).process(engine)
    assert not engine.active_trends

    CityNewsEvent(NIGHT, "Ночью видели огни", "SCIENCE", "Positive").process(engine)
    trend = next(iter(engine.active_trends.values()))
    reading = TrendInfluenceEvent(NIGHT + 5, trend.trend_id)
    reading.process(engine)
    assert set(reading.readers) == {author.id}

    engine.event_queue.clear()
    woke = schedule.next_wake(WORKER, NIGHT)
    WakeUpEvent(woke, reader.id).process(engine)
    later = [e.event for e in engine.event_queue]
    catch_up = next(e for e in later if isinstance(e, TrendInfluenceEvent))
    catch_up.process(engine)
    assert set(catch_up.readers) == {reader.id}
    assert [e.timestamp > woke + 1000 for e in later if isinstance(e, WakeUpEvent)] == [True]
