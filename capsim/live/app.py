"""Веб-приложение живой ленты."""

import asyncio
import base64
import hashlib
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse

from .auth import VISITOR, Gate, SafeHeaders, same_site
from .gods import OWNER, Refusal, Visitor
from .world import World

STATIC = Path(__file__).parent / "static"
SCRIPTS = ("stage", "city")
SEND_PERIOD_SEC = 0.1

# Время, законы, настройки и порядок в мире решает только хозяин
OWNER_COMMANDS = {"pause", "play", "speed", "law", "tune", "untune", "restart", "ban", "remove"}


def _inline_scripts() -> List[str]:
    """Отпечатки скриптов внутри страницы: остальные браузер не запустит."""
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    return [f"'sha256-{base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()}'"
            for code in re.findall(r"<script>(.*?)</script>", page, re.S)]


def create_app(world: World, password_hash: Optional[str] = None,
               owner_hash: Optional[str] = None) -> FastAPI:
    """
    Args:
        password_hash: Хэш гостевого пароля; без него входа нет и каждый посетитель хозяин
        owner_hash: Хэш пароля хозяина; без него все вошедшие гости
    """
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await world.open()
        yield
        await world.close()

    app = FastAPI(title="CAPSIM Live", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.world = world
    if password_hash:
        app.add_middleware(Gate, password_hash=password_hash, owner_hash=owner_hash,
                           banned=lambda visitor_id: visitor_id in world.gods.banned)
    app.add_middleware(SafeHeaders, script_hashes=_inline_scripts)

    @app.get("/")
    async def index() -> HTMLResponse:
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        if password_hash:
            page = page.replace("<body>", "<body data-locked>", 1)  # странице есть откуда выйти
        return HTMLResponse(page, headers={"Cache-Control": "no-cache"})

    @app.get("/{name}.js")
    async def script(name: str) -> FileResponse:
        if name not in SCRIPTS:
            raise HTTPException(404, "script not found")
        return FileResponse(STATIC / f"{name}.js", headers={"Cache-Control": "no-cache"})

    @app.get("/api/agents/{agent_id}")
    async def agent(agent_id: str) -> Dict[str, Any]:
        profile = world.profile(agent_id)
        if profile is None:
            raise HTTPException(404, "agent not found")
        return profile

    @app.get("/api/posts/{post_id}/thread")
    async def thread(post_id: str) -> List[Dict[str, Any]]:
        return world.thread(post_id)

    @app.get("/api/posts/{post_id}/trace")
    async def trace(post_id: str) -> Dict[str, Any]:
        found = world.trace(post_id)
        if found is None:
            raise HTTPException(404, "post not found")
        return found

    @app.get("/api/agenda")
    async def agenda() -> List[Dict[str, Any]]:
        return world.agenda()

    @app.get("/api/season")
    async def season() -> Dict[str, Any]:
        return world.season()

    @app.websocket("/ws")
    async def feed(socket: WebSocket) -> None:
        if not same_site(socket):
            await socket.close(code=1008)
            return

        await socket.accept()
        visitor = socket.scope.get(VISITOR) or OWNER
        viewer = world.join(visitor)
        sender = asyncio.create_task(_send(socket, viewer))
        try:
            while True:
                message = await socket.receive_json()
                try:
                    if isinstance(message, dict) and message.get("command") == "watching":
                        world.watch(viewer, message.get("value") is True)
                    else:
                        await _control(world, visitor, message)
                except Refusal as reason:
                    world.tell(viewer, {"kind": "notice", "text": str(reason)})
        except WebSocketDisconnect:
            pass
        except (ValueError, TypeError, KeyError, AttributeError):  # не то, что шлёт наша страница
            await socket.close(code=1008)
        finally:
            world.leave(viewer)
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)

    return app


async def _send(socket: WebSocket, viewer: asyncio.Queue) -> None:
    """Шлёт накопившееся пачкой, чтобы на большой скорости не дёргать страницу."""
    while True:
        messages = [await viewer.get()]
        while not viewer.empty():
            messages.append(viewer.get_nowait())
        if None in messages:  # хозяин закрыл вход
            await socket.close(code=1008)
            return
        await socket.send_json(messages)
        await asyncio.sleep(SEND_PERIOD_SEC)


async def _control(world: World, visitor: Visitor, message: Any) -> None:
    command = message.get("command") if isinstance(message, dict) else None
    if not isinstance(command, str):
        raise ValueError("bad command")
    if command in OWNER_COMMANDS and not visitor.owner:
        raise Refusal("Это может только хозяин мира.")
    if command == "pause":
        world.pause()
    elif command == "play":
        world.play()
    elif command == "speed":
        world.set_speed(message.get("value"))
    elif command == "weather":
        world.change_weather(message.get("value"), visitor)
    elif command == "law":
        world.pass_law(message.get("value"), visitor)
    elif command == "news":
        world.publish_news(message.get("text"), message.get("topic"), message.get("sentiment"), visitor)
    elif command == "end":
        world.end_condition(message.get("value"), visitor)
    elif command == "name":
        world.name_god(message.get("value"), visitor)
    elif command == "ban":
        world.ban(message.get("value"))
    elif command == "remove":
        world.remove_news(message.get("value"))
    elif command == "tune":
        world.tune(message.get("value"))
    elif command == "untune":
        world.untune()
    elif command == "restart":
        await world.restart()
    else:
        raise ValueError(f"unknown command: {command}")
