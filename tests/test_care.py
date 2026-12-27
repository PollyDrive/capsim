"""Врач, учитель и наставник помогают тем, кому это нужнее всего."""

import random

import pytest

from capsim.common.mechanics import MECHANICS
from capsim.domain.care import HELPERS, CareEvent, ReceptionEvent, need
from capsim.domain.events import TrendInfluenceEvent
from capsim.domain.schedule import make_routine
from capsim.live.season import Chronicle
from capsim.live.world import World
from tests.test_mechanics import person, world
from tests.test_town import person as resident

SPEC = MECHANICS["CARE"]
NOON = 200.0  # 11:20, все трое на смене


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(4)


def helper(profession):
    worker = person(profession)
    worker.routine = make_routine(str(worker.id), profession)
    return worker


def visits(engine, now=NOON):
    planned = []
    engine.add_event = lambda event, *_: planned.append(event)
    ReceptionEvent(now).process(engine)
    return [event for event in planned if isinstance(event, CareEvent)]


def help_out(care, client):
    staff = helper(care)
    CareEvent(NOON, client.id, staff.id, care).process(world(staff, client))
    return staff


def test_each_helper_takes_the_one_in_most_need():
    tired, worn, naive, sad = (person(energy_level=1.5), person(energy_level=0.6),
                                person(trend_receptivity=4.5), person(feed_mood=-0.9))
    fine = person(trend_receptivity=2.0)
    staff = {job: helper(job) for job in HELPERS}
    for who in staff.values():
        who.trend_receptivity = 2.0
    taken = {v.care: v.agent_id for v in visits(world(tired, worn, naive, sad, fine, *staff.values()))}
    assert taken == {"Doctor": worn.id, "Teacher": naive.id, "SpiritualMentor": sad.id}


def test_nobody_is_received_after_hours_or_twice_a_day(monkeypatch):
    doctor, tired = helper("Doctor"), person(energy_level=0.6)
    engine = world(doctor, tired)
    assert len(visits(engine)) == 1
    assert not visits(engine, now=900.0)  # 23:00
    tired.cared["Doctor"] = NOON - 60
    assert not visits(engine)
    tired.cared.clear()
    monkeypatch.setitem(SPEC, "power", 0.0)
    assert not visits(engine)


def test_doctor_gives_strength_and_spends_own():
    tired = person(energy_level=1.0)
    doctor = help_out("Doctor", tired)
    assert tired.energy_level == pytest.approx(1.0 + SPEC["Doctor"]["energy"])
    assert doctor.energy_level < 3.0 and doctor.social_status > 3.0


def test_teacher_makes_people_harder_to_fool():
    naive, taught = person(trend_receptivity=5.0), person(trend_receptivity=5.0)
    help_out("Teacher", taught)
    assert taught.wary == pytest.approx(SPEC["Teacher"]["wary"]) and need(taught, "Teacher") == 0 < need(naive, "Teacher")

    def fooled(reader):
        event = TrendInfluenceEvent(0.0, None)
        count = 0
        for _ in range(3000):
            event.victims.clear()
            event._try_to_deceive(reader, {"trend_receptivity": 0.0})
            count += len(event.victims)
        return count
    assert fooled(taught) < 0.7 * fooled(naive)


def test_mentor_calms_down_and_bad_posts_hurt_less():
    sad, other = person(feed_mood=-0.8, cheated=1.0), person()
    help_out("SpiritualMentor", sad)
    assert sad.feed_mood == pytest.approx(-0.2) and sad.cheated == 0.5
    sad.feed_mood = 0.0
    for reader in (sad, other):
        reader.absorb_post("CULTURE", "Negative", True)
    assert other.feed_mood < sad.feed_mood < 0


def test_effects_of_care_fade():
    reader = person(wary=0.6, calm=0.7)
    for _ in range(72 * 7):
        reader.calm_down()
    assert reader.wary < 0.1 and reader.calm < 0.01


def test_sleeping_person_misses_the_visit():
    sleeper = helper("Worker")
    sleeper.energy_level = 1.0
    doctor = helper("Doctor")
    visit = CareEvent(1200.0, sleeper.id, doctor.id, "Doctor")  # 04:00
    visit.process(world(sleeper, doctor))
    assert visit.care is None and sleeper.energy_level == 1.0


def test_viewer_sees_the_visit():
    live = World(agents=2)
    base = {"t": 200.0, "day": 0, "clock": "11:20", "seq": 1}
    jobs = ("Doctor", "Worker")
    live._on_record({**base, "type": "start", "changes": {}, "agents": [{**resident(i), "profession": jobs[i]} for i in range(2)]})
    live._on_record({**base, "type": "CareEvent", "agent_id": "agent-1", "helper_id": "agent-0", "care": "Doctor",
                     "changes": {"agent-1": {"energy_level": [1.0, 2.0]}}})
    patient, doctor = live.timelines["agent-1"][-1], live.timelines["agent-0"][-1]
    assert (patient["what"], patient["other"]) == ("cared", "agent-0")
    assert (doctor["what"], doctor["other"]) == ("helps", "agent-1")
    assert live.purchases[-1]["care"] == "Doctor" and live._errands["agent-1"].place == "hospital"
    assert live.chronicle.helped == {"agent-0": 1}


def test_season_remembers_who_helped_most():
    names = ("financial_capability", "social_status", "energy_level")
    agents = {str(i): {"name": f"Житель {i}", "profession": "Doctor", "state": dict.fromkeys(names, 2.0)} for i in range(2)}
    chronicle = Chronicle()
    chronicle.begin(agents)
    assert chronicle.results(agents, [], 200.0)["kindest"] is None
    for helper_id in ("0", "1", "1"):
        chronicle.note({"type": "CareEvent", "care": "Doctor", "helper_id": helper_id})
    assert chronicle.results(agents, [], 200.0)["kindest"] == {"name": "Житель 1", "profession": "Doctor", "count": 2}
