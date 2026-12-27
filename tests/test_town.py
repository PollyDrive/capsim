"""Тесты расстановки жителей по городу."""

import re
from dataclasses import asdict, replace
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from capsim.domain.schedule import Routine
from capsim.live.app import create_app
from capsim.live.town import HOMES, PLACES, VIRTUES, WORK, Errand, Habits, errand_place, habits, whereabouts
from capsim.live.voice import SCAMS
from capsim.live.world import JOB_NAMES, SPEEDS, World

MORNING, EVENING, NIGHT = 3 * 60, 11.5 * 60, 18 * 60
DAY_SHIFT = Routine("doctor", "usual", False, bed=-30.0, wake=430.0, shift=(480.0, 1080.0))
DOCTOR = Habits("home3", "hospital", DAY_SHIFT)
NIGHT_DOCTOR = Habits("home3", "hospital", Routine("owl", "owl", True, bed=525.0, wake=990.0, shift=(1200.0, 1920.0)))
OUTDOORS = {"park", "square", "stadium"}


def person(number=0, energy=5.0):
    return {"id": f"agent-{number}", "profession": "Doctor", "state": {"energy_level": energy},
            "routine": asdict(DAY_SHIFT)}


def test_every_profession_has_a_place_and_map_shows_all_places():
    root = Path(__file__).parent.parent
    known = set(yaml.safe_load((root / "config/simulation.yaml").read_text(encoding="utf-8"))["professions"])
    page = (root / "capsim/live/static/index.html").read_text(encoding="utf-8")
    assert known <= set(WORK) == set(JOB_NAMES)
    assert all(re.search(rf"\b{profession}:\['", page) for profession in WORK)
    assert {w for w in WORK.values() if w} <= set(PLACES)
    script = (root / "capsim/live/static/city.js").read_text(encoding="utf-8")
    drawn = re.findall(r"'(\w+)'", script[script.index("MAP = ["):script.index("const COLS")])
    assert sorted(drawn) == sorted(PLACES)


def test_day_goes_from_work_to_leisure_to_home():
    assert whereabouts(person(), DOCTOR, MORNING, set()) == "hospital"
    assert len({whereabouts(person(i), DOCTOR, EVENING, set()) for i in range(40)}) > 3
    assert whereabouts(person(), DOCTOR, NIGHT, set()) == "home3"
    assert whereabouts(person(energy=0.5), DOCTOR, EVENING, set()) == "home3"


def test_night_shift_works_while_others_sleep():
    assert whereabouts(person(), NIGHT_DOCTOR, NIGHT + 60, set()) == "hospital"
    assert whereabouts(person(), NIGHT_DOCTOR, MORNING, set()) == "home3"
    idle = Habits("home3", None, replace(NIGHT_DOCTOR.routine, shift=None))
    places = {whereabouts(person(i), idle, NIGHT, set()) for i in range(40)}
    assert places == {"cafe", "square", "park", "home3"}


def test_weather_and_laws_move_people():
    after_lunch = 7 * 60
    assert whereabouts(person(), DOCTOR, after_lunch, set()) == "hospital"
    freed = {whereabouts(person(i), DOCTOR, after_lunch, {"short_day", "sun"}) for i in range(40)}
    assert freed == OUTDOORS
    assert not OUTDOORS & {whereabouts(person(i), DOCTOR, EVENING, {"rain"}) for i in range(40)}
    assert {whereabouts(person(i), DOCTOR, EVENING, {"storm"}) for i in range(40)} == {"home3"}


def test_errand_interrupts_work_until_done():
    errand = Errand("square", MORNING + 10)
    assert whereabouts(person(), DOCTOR, MORNING, set(), errand) == "square"
    assert whereabouts(person(), DOCTOR, MORNING, {"rain"}, errand) == "hall"
    assert whereabouts(person(), DOCTOR, MORNING + 11, set(), errand) == "hospital"


def test_errands_lead_to_real_places():
    root = Path(__file__).parent.parent
    mechanics = yaml.safe_load((root / "config/mechanics.yaml").read_text(encoding="utf-8"))
    page = (root / "capsim/live/static/index.html").read_text(encoding="utf-8")
    for virtue in mechanics["VIRTUES"]:
        assert virtue in VIRTUES and VIRTUES[virtue] in PLACES and f"{virtue}:'" in page
    assert errand_place({"purchase_level": "L3", "item": "машина"}) == "showroom"
    assert errand_place({"purchase_level": "L3", "item": "жильё"}) == "office"
    assert errand_place({"purchase_level": "L1"}) == "shop" and errand_place({}) == "library"


def test_victims_of_fraud_are_told_apart_from_readers():
    world = World(agents=2)
    people = [{**person(i), "profession": "Doctor"} for i in range(2)]
    base = {"t": 1.0, "day": 0, "clock": "08:01", "changes": {}}
    world._on_record({**base, "type": "start", "agents": people})
    world._on_record({**base, "type": "PublishPostAction", "seq": 1, "agent_id": "agent-0", "post": {
        "id": "p", "topic": "ECONOMIC", "sentiment": "Positive", "parent_id": None, "purpose": "scam"}})
    world._on_record({**base, "type": "TrendInfluenceEvent", "trend_id": "p",
                      "readers": {"agent-0": True, "agent-1": False}, "victims": {"agent-1": 0.3}})
    assert world.timelines["agent-1"][-1]["what"] == "scammed"
    assert world.posts["p"]["text"] in SCAMS["ECONOMIC"]["Positive"]
    assert world.timelines["agent-0"][-1]["what"] == "touched"


def test_houses_are_shared_evenly():
    homes = [habits(i, person(i)).home for i in range(3 * HOMES)]
    assert all(homes.count(home) == 3 for home in set(homes)) and len(set(homes)) == HOMES


def test_viewers_see_people_move_and_who_was_touched():
    with TestClient(create_app(World(agents=30, days=1))) as client:
        assert "makeCity" in client.get("/city.js").text
        with client.websocket_connect("/ws") as socket:
            snapshot = socket.receive_json()[0]
            where = snapshot["where"]
            assert len(where) == 30 and set(where.values()) <= set(snapshot["places"])
            socket.send_json({"command": "speed", "value": SPEEDS[-1]})
            moved, touched = {}, []
            for _ in range(150):
                for message in socket.receive_json():
                    if message["kind"] == "move":
                        moved.update(message["to"])
                    elif message["kind"] == "reach":
                        assert len(message["who"]) <= message["touched"]
                        touched += message["who"]
                if len(moved) > 20 and touched:
                    break
            assert len(moved) > 20 and set(touched) <= set(where)
            assert any(not place.startswith("home") for place in moved.values())
