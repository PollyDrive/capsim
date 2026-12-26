"""Веб-приложение живой ленты."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from .world import World

STATIC = Path(__file__).parent / "static"
SCRIPTS = ("stage", "city")
SEND_PERIOD_SEC = 0.1


def create_app(world: World) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await world.start()
        yield
        await world.stop()

    app = FastAPI(title="CAPSIM Live", lifespan=lifespan)

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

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

    @app.get("/api/posts/{post_id}/replies")
    async def replies(post_id: str) -> List[Dict[str, Any]]:
        return world.replies(post_id)

    @app.websocket("/ws")
    async def feed(socket: WebSocket) -> None:
        # Чужая страница в том же браузере не должна управлять миром
        origin = socket.headers.get("origin")
        if origin and urlparse(origin).netloc != socket.headers.get("host"):
            await socket.close(code=1008)
            return

        await socket.accept()
        viewer = world.join()
        sender = asyncio.create_task(_send(socket, viewer))
        try:
            while True:
                await _control(world, await socket.receive_json())
        except WebSocketDisconnect:
            pass
        except ValueError:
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
        await socket.send_json(messages)
        await asyncio.sleep(SEND_PERIOD_SEC)


async def _control(world: World, message: Any) -> None:
    command = message.get("command") if isinstance(message, dict) else None
    if command == "pause":
        world.pause()
    elif command == "play":
        world.play()
    elif command == "speed":
        world.set_speed(message.get("value"))
    elif command == "weather":
        world.change_weather(message.get("value"))
    elif command == "law":
        world.pass_law(message.get("value"))
    elif command == "news":
        world.publish_news(message.get("text"), message.get("topic"), message.get("sentiment"))
    elif command == "end":
        world.end_condition(message.get("value"))
    elif command == "tune":
        world.tune(message.get("value"))
    elif command == "untune":
        world.untune()
    elif command == "restart":
        await world.restart()
    else:
        raise ValueError(f"unknown command: {command}")
