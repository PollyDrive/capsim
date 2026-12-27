"""Запуск живой ленты: python -m capsim.live"""

import argparse
import logging
import os
from pathlib import Path

import structlog
import uvicorn
from dotenv import dotenv_values

from .app import create_app
from .auth import HASH_VARIABLE, OWNER_HASH_VARIABLE
from .storyteller import (DEFAULT_MODEL, OPENCODE_KEY, PRICES, SEASON_LIMIT, SEASON_REQUESTS, PaidApi, Purse, Storyteller,
                          Subscription)
from .world import World


LOOPBACK = ("127.0.0.1", "::1", "localhost")
MAX_MESSAGE_BYTES = 64 * 1024


def main() -> None:
    parser = argparse.ArgumentParser(description="CAPSIM: живая лента симуляции")
    parser.add_argument("--agents", type=int, help="сколько жителей в следующем мире (по умолчанию 50 или как в настройках)")
    parser.add_argument("--days", type=int, help="сколько дней в следующем мире (по умолчанию 7 или как в настройках)")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--host", default="127.0.0.1", help="какой адрес слушать; кроме этого компьютера только с паролем")
    parser.add_argument("--behind-proxy", action="store_true",
                        help="верить адресу посетителя от прокси; порт при этом не должен быть виден снаружи")
    parser.add_argument("--keep-journals", type=int, help="сколько последних записей хранить (по умолчанию все)")
    parser.add_argument("--journal-dir", type=Path, default=Path("journals"))
    parser.add_argument("--new", action="store_true", help="начать новый мир, а не продолжить сохранённый")
    parser.add_argument("--claude", choices=("subscription", "api"), nargs="?", const="subscription",
                        help="ответы в ветках пишет Claude, пока город смотрят: из подписки (программа claude на этом "
                             "компьютере) или через платный API")
    parser.add_argument("--claude-model", default=DEFAULT_MODEL, choices=PRICES)
    parser.add_argument("--claude-limit", type=float,
                        help=f"предел на сезон: запросы для подписки (по умолчанию {SEASON_REQUESTS}) "
                             f"или доллары для API ({SEASON_LIMIT})")
    parser.add_argument("--settings", type=Path, default=Path("journals/settings.json"),
                        help="куда сохранять настройки, изменённые на экране")
    args = parser.parse_args()

    password_hash = os.getenv(HASH_VARIABLE)
    if args.host not in LOOPBACK and not password_hash:
        parser.error(f"для --host {args.host} нужен пароль: задайте {HASH_VARIABLE} (python -m capsim.live.auth)")
    owner_hash = os.getenv(OWNER_HASH_VARIABLE)
    if password_hash and not owner_hash:
        parser.error(f"у мира с паролем должен быть хозяин: задайте {OWNER_HASH_VARIABLE} (python -m capsim.live.auth)")

    # Движок пишет в лог каждое событие, для просмотра это лишнее
    logging.basicConfig(level=logging.WARNING)
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING))

    storyteller = None
    if args.claude == "subscription":
        try:
            writer = Subscription(args.claude_model)
        except FileNotFoundError:
            parser.error("для --claude нужна программа claude, вход в неё: claude auth login")
        purse = Purse(SEASON_REQUESTS if args.claude_limit is None else args.claude_limit, args.journal_dir / "requests.json")
        storyteller = Storyteller(purse, writer)
    elif args.claude == "api":
        key = dotenv_values(".env").get(OPENCODE_KEY)
        if key:
            os.environ.setdefault(OPENCODE_KEY, key)
        try:
            writer = PaidApi(args.claude_model)
        except ImportError:
            parser.error('для --claude api нужен пакет: uv pip install --python venv/bin/python "anthropic>=1.5"')
        purse = Purse(SEASON_LIMIT if args.claude_limit is None else args.claude_limit, args.journal_dir / "spending.json")
        storyteller = Storyteller(purse, writer)

    world = World(journal_dir=args.journal_dir, storyteller=storyteller, settings_path=args.settings,
                  gods_path=args.journal_dir / "gods.json",
                  keep_journals=args.keep_journals,
                  save_path=args.journal_dir / "world.pickle", seasons_path=args.journal_dir / "seasons.json")
    if args.new:
        world.save_path.unlink(missing_ok=True)
    # Явно заданное в командной строке важнее сохранённого с экрана
    world.tuning.agents = args.agents or world.tuning.agents
    world.tuning.days = args.days or world.tuning.days
    print(f"Лента: http://localhost:{args.port}")
    uvicorn.run(create_app(world, password_hash, owner_hash), host=args.host, port=args.port, log_level="warning",
                server_header=False, ws_max_size=MAX_MESSAGE_BYTES, proxy_headers=args.behind_proxy,
                forwarded_allow_ips="*" if args.behind_proxy else None)


if __name__ == "__main__":
    main()
