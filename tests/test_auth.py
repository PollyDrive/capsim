"""Вход по паролю: что видно без него, как считаются попытки и какие команды не роняют сервер."""

import os
import re
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from capsim.live import auth
from capsim.live.app import create_app
from capsim.live.auth import COOKIE, HASH_VARIABLE, OWNER_HASH_VARIABLE, Attempts, Lock, hash_password
from capsim.live.world import World

PASSWORD = "длинный тестовый пароль"
HASH = hash_password(PASSWORD)


@pytest.fixture
def client():
    with TestClient(create_app(World(agents=10, days=1), HASH)) as opened:
        opened.follow_redirects = False
        yield opened


def enter(client, password=PASSWORD, **options):
    return client.post("/login", data={"password": password}, **options)


def test_nothing_is_visible_without_the_password(client):
    assert client.get("/").headers["location"] == "/login"
    for path in ("/city.js", "/api/agents/x", "/api/posts/x/replies", "/docs", "/openapi.json", "/logout"):
        assert client.get(path).status_code == 401, path
    for path in ("/ws", "/other"):
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(path):
            pass
    assert client.get("/healthz").json() == {"status": "ok"}


def test_password_opens_the_city_and_logout_closes_it(client):
    answer = enter(client)
    assert answer.status_code == 303 and answer.headers["location"] == "/"
    cookie = answer.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert "<body data-locked>" in client.get("/").text
    with client.websocket_connect("/ws") as socket:
        assert socket.receive_json()[0]["kind"] == "snapshot"
    assert client.post("/logout").status_code == 303
    assert client.get("/").headers["location"] == "/login"


def test_cookie_is_secure_over_https():
    app = create_app(World(agents=10, days=1), HASH)
    with TestClient(app, base_url="https://city.test") as client:
        client.follow_redirects = False
        assert "secure" in enter(client).headers["set-cookie"].lower()


def test_guessing_is_stopped_even_with_the_right_password_after(client):
    codes = [enter(client, "неверно").status_code for _ in range(auth.MAX_FAILURES + 1)]
    assert codes == [401] * auth.MAX_FAILURES + [429]
    assert enter(client).status_code == 429


def test_attempts_are_counted_per_owner_and_expire(monkeypatch):
    attempts, now = Attempts(), [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    for number in range(auth.MAX_FAILURES):
        attempts.spend(f"2001:db8::{number}")
    assert attempts.exhausted("2001:db8::ffff") and not attempts.exhausted("2001:db8:1::1")
    assert not attempts.exhausted("203.0.113.5")
    now[0] += auth.FAILURE_WINDOW_SEC + 1
    assert not attempts.exhausted("2001:db8::1")


def test_forged_and_old_sessions_are_refused(monkeypatch):
    lock, session = Lock(HASH), Lock(HASH).session("гость")
    assert lock.knows(session) == "гость"
    until, who, signature = session.split(".")
    for bad in (None, "", ".", "x.y", f"{int(until) + 1}.{who}.{signature}", f"{until}.owner.{signature}",
                f"{until}.{who}.", "9999999999.é", lock.seal("id", f"{until}.{who}")):
        assert not lock.knows(bad), bad
    assert not Lock(hash_password("совсем другой пароль")).knows(session)
    monkeypatch.setattr(auth.time, "time", lambda: int(until) + 1)
    assert not lock.knows(session)


def test_odd_login_requests_are_refused(client):
    assert enter(client, headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/login", content=b"x" * 10_000).status_code == 400
    assert client.post("/login", content=b"\xff\xfe").status_code == 400
    assert client.put("/login").status_code == 403


@pytest.mark.parametrize("broken", ["scrypt", "scrypt.a.b", "md5.x.y", "просто пароль"])
def test_broken_hash_does_not_start(broken):
    with pytest.raises(ValueError):
        Lock(broken)


def test_short_password_is_refused():
    with pytest.raises(ValueError):
        hash_password("короткий")


def test_page_runs_only_its_own_scripts():
    with TestClient(create_app(World(agents=10, days=1))) as client:
        answer = client.get("/")
        policy = answer.headers["content-security-policy"]
        assert len(re.findall(r"'sha256-[^']+'", policy)) == answer.text.count("<script>") == 1
        assert "script-src 'self' 'sha256-" in policy and "frame-ancestors 'none'" in policy
        assert client.get("/docs").status_code == 404
        assert answer.headers["referrer-policy"] == "same-origin"  # иначе браузер не отправит форму входа


@pytest.mark.parametrize("message", [
    [1], {"command": "end", "value": ["x"]}, {"command": "speed", "value": {}},
    {"command": "tune", "value": {"mechanics": 5}}, {"command": "law", "value": []},
])
def test_strange_commands_close_only_their_own_connection(message):
    with TestClient(create_app(World(agents=10, days=1))) as client:
        with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws") as socket:
            socket.send_json(message)
            while True:
                socket.receive_json()
        with client.websocket_connect("/ws") as socket:
            assert socket.receive_json()[0]["kind"] == "snapshot"


def test_public_address_requires_a_password(monkeypatch):
    monkeypatch.delenv(HASH_VARIABLE, raising=False)
    started = subprocess.run([sys.executable, "-B", "-m", "capsim.live", "--host", "0.0.0.0", "--port", "0"],
                             capture_output=True, text=True, timeout=30)
    assert started.returncode == 2 and HASH_VARIABLE in started.stderr


def test_password_without_an_owner_does_not_start():
    started = subprocess.run([sys.executable, "-B", "-m", "capsim.live", "--port", "0"], capture_output=True, text=True,
                             timeout=30, env={**os.environ, HASH_VARIABLE: HASH, OWNER_HASH_VARIABLE: ""})
    assert started.returncode == 2 and OWNER_HASH_VARIABLE in started.stderr


def test_only_the_last_journals_are_kept(tmp_path):
    for day in range(1, 6):
        (tmp_path / f"2026-01-0{day}_00-00-00.jsonl").touch()
    (tmp_path / "settings.json").touch()
    World(journal_dir=tmp_path)._drop_old_journals()
    assert len(list(tmp_path.glob("*.jsonl"))) == 5
    World(journal_dir=tmp_path, keep_journals=3)._drop_old_journals()
    assert sorted(p.name[:10] for p in tmp_path.glob("*.jsonl")) == ["2026-01-04", "2026-01-05"]
    assert (tmp_path / "settings.json").exists()
