"""Запуск живой ленты: python -m capsim.live"""

import argparse
import logging
from pathlib import Path

import structlog
import uvicorn

from .app import create_app
from .storyteller import DEFAULT_MODEL, Storyteller
from .world import World


def main() -> None:
    parser = argparse.ArgumentParser(description="CAPSIM: живая лента симуляции")
    parser.add_argument("--agents", type=int, help="сколько жителей (по умолчанию 50 или как в настройках)")
    parser.add_argument("--days", type=int, help="сколько дней (по умолчанию 7 или как в настройках)")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--journal-dir", type=Path, default=Path("journals"))
    parser.add_argument("--claude", action="store_true", help="тексты постов пишет Claude (платные запросы к API)")
    parser.add_argument("--claude-model", default=DEFAULT_MODEL)
    parser.add_argument("--claude-posts", type=int, default=300, help="сколько постов за запуск отдать Claude")
    parser.add_argument("--settings", type=Path, default=Path("journals/settings.json"),
                        help="куда сохранять настройки, изменённые на экране")
    args = parser.parse_args()

    # Движок пишет в лог каждое событие, для просмотра это лишнее
    logging.basicConfig(level=logging.WARNING)
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING))

    storyteller = None
    if args.claude:
        try:
            storyteller = Storyteller(args.claude_posts, args.claude_model)
        except ImportError:
            parser.error('для --claude нужен пакет: uv pip install --python venv/bin/python "anthropic>=1.5"')

    world = World(journal_dir=args.journal_dir, storyteller=storyteller, settings_path=args.settings)
    # Явно заданное в командной строке важнее сохранённого с экрана
    world.tuning.agents = args.agents or world.tuning.agents
    world.tuning.days = args.days or world.tuning.days
    print(f"Лента: http://localhost:{args.port}")
    uvicorn.run(create_app(world), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
