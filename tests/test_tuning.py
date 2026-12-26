"""Настройки мира с экрана."""

import copy
import json

import pytest
from fastapi.testclient import TestClient

from capsim.common.mechanics import MECHANICS
from capsim.live.app import create_app
from capsim.live.tuning import DEFAULTS, KNOBS, Tuning
from capsim.live.world import World


@pytest.fixture(autouse=True)
def untouched_mechanics():
    before = copy.deepcopy(MECHANICS)
    yield
    MECHANICS.clear()
    MECHANICS.update(before)


def test_every_knob_points_to_a_number_within_its_range():
    for knob in Tuning(50, 7).describe()["knobs"]:
        assert 0 <= knob["usual"] <= knob["top"], knob["path"]
    assert len({k.path for k in KNOBS}) == len(KNOBS)


def test_changes_are_applied_clamped_and_remembered(tmp_path):
    path = tmp_path / "settings.json"
    tuning = Tuning(50, 7, path)
    tuning.apply({"mechanics": {"FRAUD.chance": 99, "FRAUD.gullible_from": 0}, "population": {"Fraudster": .2, "King": 1},
                  "agents": 5000})
    assert MECHANICS["FRAUD"]["chance"] == .6
    assert MECHANICS["FRAUD"]["gullible_from"] == DEFAULTS["FRAUD"]["gullible_from"]  # не из списка ручек
    assert "King" not in MECHANICS["POPULATION"]
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["mechanics"] == {"FRAUD.chance": .6} and saved["population"] == {"Fraudster": .2}

    MECHANICS["FRAUD"]["chance"] = DEFAULTS["FRAUD"]["chance"]
    again = Tuning(50, 7, path)
    assert MECHANICS["FRAUD"]["chance"] == .6 and again.agents == 150

    again.reset()
    assert MECHANICS["FRAUD"] == DEFAULTS["FRAUD"] and MECHANICS["POPULATION"] == DEFAULTS["POPULATION"]


@pytest.mark.parametrize("bad", [{"agents": "много"}, {"money": float("nan")}, {"mechanics": {"FRAUD.share": None}},
                                 {"population": {p: 0 for p in DEFAULTS["POPULATION"]}}])
def test_bad_changes_leave_everything_as_it_was(bad):
    before = copy.deepcopy(MECHANICS)
    with pytest.raises(ValueError):
        Tuning(50, 7).apply({"mechanics": {"TONE.feed": 0}, **bad} if "mechanics" not in bad else bad)
    assert MECHANICS == before


def test_broken_file_does_not_stop_the_world(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{oops", encoding="utf-8")
    assert Tuning(20, 3, path).agents == 20


def test_screen_changes_reach_viewers_and_the_next_world():
    with TestClient(create_app(World(agents=20, days=1))) as client, client.websocket_connect("/ws") as socket:
        def wait(kind):
            while True:
                for message in socket.receive_json():
                    if message["kind"] == kind:
                        return message

        assert wait("snapshot")["settings"]["agents"] == 20
        crowd = {p: 0 for p in DEFAULTS["POPULATION"]} | {"Doctor": .5}
        socket.send_json({"command": "tune", "value": {"agents": 12, "money": .3, "population": crowd}})
        assert wait("settings")["settings"]["agents"] == 12
        socket.send_json({"command": "restart"})
        world = wait("snapshot")
        assert [a["profession"] for a in world["agents"]] == ["Doctor"] * 12
        money = client.get(f"/api/agents/{world['agents'][0]['id']}").json()["state"]["financial_capability"]
        assert money <= 1.6
