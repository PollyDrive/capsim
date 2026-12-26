"""Боги: имена, права гостей и хозяина, перезарядка, счётчик, порядок."""

import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from capsim.live import gods as rules
from capsim.live.app import OWNER_COMMANDS, create_app
from capsim.live.auth import COOKIE, hash_password
from capsim.live.gods import OWNER, Gods, Refusal, Visitor, likeness, tidy_name
from capsim.live.world import REMOVED_TEXT, World

GUEST_PASSWORD, OWNER_PASSWORD = "пароль для гостей", "пароль для хозяина"
HASHES = hash_password(GUEST_PASSWORD), hash_password(OWNER_PASSWORD)
ANNA, BORIS = Visitor("a"), Visitor("b")


# --- имена

@pytest.mark.parametrize("twin", ["анна", " Анна ", "АННА", "Aннa", "А н-на"])
def test_similar_names_are_one_name(twin):
    gods = Gods()
    gods.call(ANNA, "Анна")
    with pytest.raises(Refusal):
        gods.call(BORIS, twin)


@pytest.mark.parametrize("bad", ["", "я", "x" * 25, "12345", "<b>Зевс</b>", "Зевс\u202e", "Ζεύς", "🔥🔥🔥", "Мэр", "город"])
def test_bad_names_are_refused(bad):
    with pytest.raises(Refusal):
        Gods().call(ANNA, bad)


def test_residents_names_are_allowed_and_a_name_is_kept():
    gods = Gods()
    gods.call(ANNA, "  Елена   Смирнова ")
    assert gods.name(ANNA) == "Елена Смирнова"
    with pytest.raises(Refusal):
        gods.call(ANNA, "Другое имя")
    assert tidy_name("Zeus-2") == "Zeus-2" and likeness("Ёж") == likeness("еж")


def test_names_and_bans_survive_a_restart_and_free_up_in_a_new_world(tmp_path):
    path = tmp_path / "gods.json"
    gods = Gods(path)
    gods.call(ANNA, "Анна")
    gods.call(BORIS, "Борис")
    gods.ban("c")
    again = Gods(path)
    assert again.name(ANNA) == "Анна" and again.banned == {"c"}
    again.new_world(["b"])
    assert Gods(path).names == {"b": "Борис"}
    path.write_text("{oops")
    assert Gods(path).names == {}


# --- перезарядка

def test_cooldown_and_crowd_limit(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rules.time, "monotonic", lambda: now[0])
    gods = Gods()
    guests = [Visitor(str(n)) for n in range(rules.CROWD_LIMIT + 1)]
    for number, guest in enumerate(guests):
        gods.names[guest.id] = f"Бог {number}"
    for guest in guests[:-1]:
        gods.check(guest)
        gods.spend(guest)
    with pytest.raises(Refusal, match="2:00"):
        gods.check(guests[0])
    with pytest.raises(Refusal, match="слишком часто"):
        gods.check(guests[-1])
    gods.check(OWNER)
    now[0] += rules.COOLDOWN_SEC
    gods.check(guests[0])
    assert gods.wait(guests[0]) == 0


def test_counter_counts_people_not_tabs():
    gods = Gods()
    gods.call(ANNA, "Анна")
    seen = gods.describe([ANNA, ANNA, BORIS, OWNER])
    assert [g["name"] for g in seen["gods"]] == ["Хозяин", "Анна"] and seen["watching"] == 1


# --- через сервер

@pytest.fixture
def app(tmp_path):
    return create_app(World(agents=20, days=1, gods_path=tmp_path / "gods.json"), *HASHES)


def enter(server, password):
    """Ещё один браузер. Цикл событий у всех общий, как на настоящем сервере."""
    client = TestClient(server.app)
    client.portal = server.portal
    client.follow_redirects = False
    assert client.post("/login", data={"password": password}).status_code == 303
    return client


def wait_for(socket, kind, test=lambda m: True, seconds=8.0):
    deadline, unread = time.monotonic() + seconds, socket.__dict__.setdefault("unread", [])
    while time.monotonic() < deadline:
        while unread:
            message = unread.pop(0)
            if message["kind"] == kind and test(message):
                return message
        unread.extend(socket.receive_json())
    raise AssertionError(f"no {kind}")


def say(socket, command, value=None, **more):
    socket.send_json({"command": command, "value": value, **more})


def news(socket, text="На площади нашли дверь"):
    say(socket, "news", text=text, topic="CULTURE", sentiment="Positive")


def test_guest_and_owner_play_together(app):
    with TestClient(app) as server:
        guest, other, owner = (enter(server, p) for p in (GUEST_PASSWORD, GUEST_PASSWORD, OWNER_PASSWORD))
        with guest.websocket_connect("/ws") as g, other.websocket_connect("/ws") as o, owner.websocket_connect("/ws") as h:
            assert not wait_for(g, "you")["owner"] and wait_for(h, "you")["owner"]

            # Права проверяет сервер, а не кнопки
            for command in sorted(OWNER_COMMANDS):
                say(g, command, "tax")
                assert "хозяин" in wait_for(g, "notice")["text"], command

            news(g)
            assert "назовитесь" in wait_for(g, "notice")["text"]
            say(g, "name", "Анна")
            assert wait_for(g, "you")["name"] == "Анна"
            say(o, "name", "анна")
            assert "занято" in wait_for(o, "notice")["text"]
            say(o, "name", "Борис")
            seen = wait_for(h, "gods", lambda m: len(m["gods"]) == 3)
            assert seen["watching"] == 0

            # Погода подписана, чужую не прервать, после чуда нужен отдых
            say(g, "weather", "storm")
            post = wait_for(o, "post", lambda m: m["post"]["god"])["post"]
            assert post["god"]["name"] == "Анна"
            slot = wait_for(o, "clock", lambda m: any(c["god"] for c in m["conditions"]))["conditions"][0]["slot"]
            say(o, "end", slot)
            assert "Анна" in wait_for(o, "notice")["text"]
            say(o, "weather", "sun")
            assert "Анна" in wait_for(o, "notice")["text"]
            news(g)
            assert "Силы" in wait_for(g, "notice")["text"]
            say(g, "end", slot)
            wait_for(g, "clock", lambda m: not any(c["kind"] == "weather" for c in m["conditions"]))

            # Хозяин убирает новость и закрывает вход
            news(o, "Грубость")
            bad = wait_for(h, "post", lambda m: m["post"]["text"] == "Грубость")["post"]
            say(h, "remove", bad["id"])
            assert wait_for(g, "removed")["id"] == bad["id"]
            assert app.state.world.posts[bad["id"]]["text"] == REMOVED_TEXT
            say(h, "ban", bad["god"]["id"])
            with pytest.raises(WebSocketDisconnect):
                while True:
                    o.receive_json()
        assert other.get("/").headers["location"] == "/login"
        assert other.post("/login", data={"password": GUEST_PASSWORD}).status_code == 403


def test_guest_returns_under_the_same_id_after_logout(app):
    with TestClient(app) as server:
        guest = enter(server, GUEST_PASSWORD)
        with guest.websocket_connect("/ws") as socket:
            before = wait_for(socket, "you")["id"]
        guest.post("/logout")
        assert COOKIE not in guest.cookies
        guest.post("/login", data={"password": GUEST_PASSWORD})
        with guest.websocket_connect("/ws") as socket:
            assert wait_for(socket, "you")["id"] == before


def test_equal_passwords_make_nobody_an_owner():
    app = create_app(World(agents=5, days=1), HASHES[0], hash_password(GUEST_PASSWORD))
    with TestClient(app) as server, enter(server, GUEST_PASSWORD).websocket_connect("/ws") as socket:
        assert not wait_for(socket, "you")["owner"]


def test_without_a_password_everyone_is_the_owner():
    with TestClient(create_app(World(agents=5, days=1))) as client, client.websocket_connect("/ws") as socket:
        you = wait_for(socket, "you")
        assert you["owner"] and you["name"] == "Хозяин"
