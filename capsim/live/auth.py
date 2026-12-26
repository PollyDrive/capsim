"""
Вход по паролю для города, открытого в интернет.

Паролей два: гостевой, один на всех, и хозяйский. На сервере лежат только их хэши
из CAPSIM_PASSWORD_HASH и CAPSIM_OWNER_PASSWORD_HASH; получить их:
python -m capsim.live.auth
Вход запоминает подписанная кука, в ней же id посетителя. Ключ подписи выводится
из хэша, поэтому новый пароль сразу закрывает входы, сделанные по прежнему.
"""

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from starlette.requests import HTTPConnection, Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from .gods import OWNER, Visitor

HASH_VARIABLE = "CAPSIM_PASSWORD_HASH"
OWNER_HASH_VARIABLE = "CAPSIM_OWNER_PASSWORD_HASH"
COOKIE = "capsim_session"
ID_COOKIE = "capsim_id"  # переживает выход, чтобы человек вернулся под своим именем
VISITOR = "capsim_visitor"  # под этим ключом приложение находит посетителя в scope
SESSION_SEC = 30 * 24 * 3600
MIN_PASSWORD = 12
MAX_FORM_BYTES = 4096

MAX_FAILURES = 5
FAILURE_WINDOW_SEC = 15 * 60
MAX_TRACKED_CLIENTS = 10_000

PAGE = (Path(__file__).parent / "static" / "login.html").read_text(encoding="utf-8")


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3, maxmem=2**26, dklen=32)


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"в пароле должно быть хотя бы {MIN_PASSWORD} знаков")
    salt = secrets.token_bytes(16)
    return f"scrypt.{_encode(salt)}.{_encode(_digest(password, salt))}"


class Lock:
    """Проверяет пароль и подпись куки."""

    def __init__(self, password_hash: str):
        try:
            kind, salt, digest = password_hash.strip().split(".")
            self._salt, self._expected = _decode(salt), _decode(digest)
        except ValueError:
            kind = ""
        if kind != "scrypt" or len(self._salt) != 16 or len(self._expected) != 32:
            raise ValueError("password hash is broken, make a new one: python -m capsim.live.auth")

    def opens(self, password: str) -> bool:
        return hmac.compare_digest(_digest(password, self._salt), self._expected)

    def seal(self, purpose: str, text: str) -> str:
        """Текст с подписью: подделать или переставить в другую куку его нельзя."""
        signature = hmac.new(self._expected, f"{purpose}|{text}".encode(), hashlib.sha256).hexdigest()
        return f"{text}.{signature}"

    def unseal(self, purpose: str, sealed: Optional[str]) -> Optional[str]:
        text = (sealed or "").rpartition(".")[0]
        return text if hmac.compare_digest(self.seal(purpose, text).encode(), (sealed or "").encode()) else None

    def session(self, visitor_id: str) -> str:
        return self.seal("session", f"{int(time.time()) + SESSION_SEC}.{visitor_id}")

    def knows(self, session: Optional[str]) -> Optional[str]:
        """Id посетителя, если его вход ещё действует."""
        until, _, visitor_id = (self.unseal("session", session) or "").partition(".")
        return visitor_id if visitor_id and int(until) > time.time() else None


class Attempts:
    """Считает неверные пароли с каждого адреса."""

    def __init__(self) -> None:
        self._failures: "OrderedDict[str, List[float]]" = OrderedDict()

    @staticmethod
    def _key(client: str) -> str:
        try:
            address = ipaddress.ip_address(client)
        except ValueError:
            return client
        # Одному владельцу IPv6 обычно достаётся целая сеть /64
        return str(ipaddress.ip_network((address, 64), strict=False)) if address.version == 6 else client

    def _recent(self, key: str) -> List[float]:
        return [t for t in self._failures.get(key, []) if t > time.monotonic() - FAILURE_WINDOW_SEC]

    def exhausted(self, client: str) -> bool:
        return len(self._recent(self._key(client))) >= MAX_FAILURES

    def spend(self, client: str) -> None:
        key = self._key(client)
        self._failures[key] = [*self._recent(key), time.monotonic()]
        self._failures.move_to_end(key)
        while len(self._failures) > MAX_TRACKED_CLIENTS:
            self._failures.popitem(last=False)

    def forget(self, client: str) -> None:
        self._failures.pop(self._key(client), None)


def same_site(connection: HTTPConnection) -> bool:
    """Чужая страница в том же браузере не должна управлять миром."""
    origin = connection.headers.get("origin")
    return not origin or urlparse(origin).netloc == connection.headers.get("host")


class Gate:
    """Пропускает к приложению только вошедших. Стоит перед всеми адресами, включая будущие."""

    def __init__(self, app: ASGIApp, password_hash: str, owner_hash: Optional[str] = None,
                 banned: Callable[[str], bool] = lambda _: False):
        self.app = app
        self.guests = Lock(password_hash)
        self.owners = Lock(owner_hash) if owner_hash else None
        self.banned = banned
        self.attempts = Attempts()
        self._checking = asyncio.Semaphore(2)  # проверка нарочно тяжёлая: 32 МБ памяти каждая

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        connection = HTTPConnection(scope)
        path, inside = scope["path"], self._recognize(connection.cookies.get(COOKIE))
        scope = {**scope, VISITOR: inside}
        if scope["type"] == "websocket":
            if inside:
                await self.app(scope, receive, send)
            else:
                await receive()
                await send({"type": "websocket.close", "code": 1008})
            return

        if path == "/healthz":
            response: Response = JSONResponse({"status": "ok"})
        elif path == "/login":
            response = await self._login(Request(scope, receive), inside)
        elif path == "/logout" and scope["method"] == "POST" and same_site(connection):
            response = RedirectResponse("/login", 303)
            response.delete_cookie(COOKIE)
        elif inside:
            await self.app(scope, receive, send)
            return
        elif path == "/":
            response = RedirectResponse("/login", 303)
        else:
            response = JSONResponse({"detail": "login required"}, 401)
        await response(scope, receive, send)

    def _recognize(self, session: Optional[str]) -> Optional[Visitor]:
        if self.owners and self.owners.knows(session):
            return OWNER
        visitor_id = self.guests.knows(session)
        return Visitor(visitor_id) if visitor_id and not self.banned(visitor_id) else None

    async def _login(self, request: Request, inside: Optional[Visitor]) -> Response:
        if request.method in ("GET", "HEAD"):
            return RedirectResponse("/", 303) if inside else _page()
        if request.method != "POST" or not same_site(request):
            return _page("Не получилось войти. Обновите страницу.", 403)

        client = request.client.host if request.client else "unknown"
        if self.attempts.exhausted(client):
            return _page("Слишком много попыток. Подождите 15 минут.", 429)
        password = await _read_password(request)
        if password is None:
            return _page("Не получилось войти. Обновите страницу.", 400)

        # Попытка списывается до проверки, чтобы пачка одновременных запросов не обошла счётчик
        self.attempts.spend(client)
        async with self._checking:
            # Гостевой пароль первым: если по ошибке задать два одинаковых, хозяином не станет никто
            lock = self.guests if await asyncio.to_thread(self.guests.opens, password) else None
            if not lock and self.owners and await asyncio.to_thread(self.owners.opens, password):
                lock = self.owners
        if not lock:
            return _page("Пароль не подошёл.", 401)
        self.attempts.forget(client)

        cookies = {}
        if lock is self.owners:
            cookies[COOKIE] = lock.session(OWNER.id)
        else:
            visitor_id = lock.unseal("id", request.cookies.get(ID_COOKIE)) or secrets.token_urlsafe(9)
            if self.banned(visitor_id):
                return _page("Хозяин мира закрыл вам вход.", 403)
            cookies[COOKIE], cookies[ID_COOKIE] = lock.session(visitor_id), lock.seal("id", visitor_id)
        response = RedirectResponse("/", 303)
        for name, value in cookies.items():
            response.set_cookie(name, value, max_age=SESSION_SEC, httponly=True,
                                samesite="lax", secure=request.url.scheme == "https")
        return response


async def _read_password(request: Request) -> Optional[str]:
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM_BYTES:
            return None
    try:
        return parse_qs(body.decode("utf-8"), keep_blank_values=True, max_num_fields=5)["password"][0]
    except (ValueError, KeyError):
        return None


def _page(problem: str = "", status: int = 200) -> HTMLResponse:
    return HTMLResponse(PAGE.replace("{{problem}}", problem), status, {"Cache-Control": "no-store"})


class SafeHeaders:
    """Запрещает странице чужие скрипты и показ внутри чужого сайта."""

    def __init__(self, app: ASGIApp, script_hashes: Callable[[], List[str]]):
        self.app, self.script_hashes = app, script_hashes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_safely(message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message["headers"], *self._headers()]}
            await send(message)

        await self.app(scope, receive, send_safely if scope["type"] == "http" else send)

    def _headers(self) -> List[Tuple[bytes, bytes]]:
        scripts = " ".join(["'self'", *self.script_hashes()])
        policy = (f"default-src 'self'; script-src {scripts}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                  "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        return [
            (b"content-security-policy", policy.encode()),
            (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"),
            # Не no-referrer: с ним браузер шлёт форму входа с Origin: null, и same_site её отклоняет
            (b"referrer-policy", b"same-origin"),
        ]


def main() -> None:
    from getpass import getpass

    chosen = {}
    for variable, whose in ((HASH_VARIABLE, "гостей"), (OWNER_HASH_VARIABLE, "хозяина")):
        password = getpass(f"Пароль для {whose}: ")
        if password != getpass("Ещё раз: "):
            raise SystemExit("Пароли не совпали.")
        if password in chosen.values():
            raise SystemExit("Не годится: у хозяина должен быть свой пароль.")
        if len(password) < MIN_PASSWORD:
            raise SystemExit(f"Не годится: в пароле должно быть хотя бы {MIN_PASSWORD} знаков.")
        chosen[variable] = password
    for variable, password in chosen.items():
        print(f"{variable}={hash_password(password)}")


if __name__ == "__main__":
    main()
