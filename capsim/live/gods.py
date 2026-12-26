"""Боги: кто вошёл в мир, как его зовут, что ему можно и как часто."""

import json
import math
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Deque, Dict, Iterable, List, Optional, Set

COOLDOWN_SEC = 120        # столько бог отдыхает после вмешательства
CROWD_LIMIT = 5           # столько вмешательств гостей мир выдерживает за это же время
MAX_NAMES = 1000
NAME_LENGTH = (2, 24)
OWNER_NAME = "Хозяин"
RESERVED = ("Город", "Мэр", "Мэрия", "Хозяин", "Хозяйка", "Администратор", "Модератор")

# Латинские буквы и цифры, которые на глаз не отличить от русских
LOOKALIKES = str.maketrans("abcehkmoptxy03ё", "авсенкмортхуозе")


class Refusal(Exception):
    """Вмешаться нельзя; текст объясняет человеку почему."""


@dataclass(frozen=True)
class Visitor:
    id: str
    owner: bool = False


# Хозяин один, с какого бы устройства ни вошёл
OWNER = Visitor("owner", owner=True)


def tidy_name(raw: Any) -> str:
    """Имя без лишних пробелов. Отказывает, если показывать его другим нельзя."""
    if not isinstance(raw, str):
        raise ValueError("bad name")
    name = " ".join(unicodedata.normalize("NFKC", raw).split())
    if not NAME_LENGTH[0] <= len(name) <= NAME_LENGTH[1]:
        raise Refusal(f"В имени должно быть от {NAME_LENGTH[0]} до {NAME_LENGTH[1]} знаков.")
    letters = [c for c in name if c.isalpha()]
    known = all(unicodedata.name(c, "").startswith(("LATIN", "CYRILLIC")) for c in letters)
    if not letters or not known or not all(c.isalpha() or c in "0123456789 -_." for c in name):
        raise Refusal("В имени могут быть русские и латинские буквы, цифры, пробел, дефис и точка.")
    return name


def likeness(name: str) -> str:
    """Одинакова у имён, которые легко перепутать: «Анна», «анна» и «Aннa» с латинскими буквами."""
    return "".join(c for c in name.casefold().translate(LOOKALIKES) if c.isalnum())


class Gods:
    """Имена, перезарядка и список тех, кому вход закрыт."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path
        self.names: Dict[str, str] = {}
        self.banned: Set[str] = set()
        self._ready_at: Dict[str, float] = {}
        self._crowd: Deque[float] = deque()
        self._load()

    # --- имена

    def name(self, visitor: Visitor) -> Optional[str]:
        return self.names.get(visitor.id) or (OWNER_NAME if visitor.owner else None)

    def call(self, visitor: Visitor, raw: Any) -> None:
        """Закрепляет имя за посетителем до нового мира."""
        if visitor.id in self.names:
            raise Refusal("Имя уже выбрано. Сменить его можно в новом мире.")
        name = tidy_name(raw)
        taken = {likeness(other) for other in (*self.names.values(), *RESERVED)}
        if likeness(name) in taken:
            raise Refusal("Это имя уже занято. Попробуйте другое.")
        if len(self.names) >= MAX_NAMES:
            raise Refusal("Имена в этом мире закончились.")
        self.names[visitor.id] = name
        self._save()

    def new_world(self, online: Iterable[str]) -> None:
        """Имена ушедших освобождаются, присутствующие остаются собой."""
        online = set(online)
        self.names = {who: name for who, name in self.names.items() if who in online}
        self._save()

    # --- перезарядка

    def wait(self, visitor: Visitor) -> int:
        """Сколько секунд посетителю ждать до следующего вмешательства."""
        if visitor.owner:
            return 0
        return max(0, math.ceil(self._ready_at.get(visitor.id, 0.0) - time.monotonic()))

    def check(self, visitor: Visitor) -> None:
        """Отказывает, если вмешаться сейчас нельзя."""
        if not self.name(visitor):
            raise Refusal("Сначала назовитесь.")
        if visitor.owner:
            return
        if wait := self.wait(visitor):
            raise Refusal(f"Силы вернутся через {wait // 60}:{wait % 60:02}.")
        while self._crowd and self._crowd[0] <= time.monotonic() - COOLDOWN_SEC:
            self._crowd.popleft()
        if len(self._crowd) >= CROWD_LIMIT:
            raise Refusal("Боги слишком часто вмешиваются. Дайте миру пару минут.")

    def spend(self, visitor: Visitor) -> None:
        if visitor.owner:
            return
        now = time.monotonic()
        self._ready_at = {who: ready for who, ready in self._ready_at.items() if ready > now}
        self._ready_at[visitor.id] = now + COOLDOWN_SEC
        self._crowd.append(now)

    # --- порядок

    def ban(self, visitor_id: Any) -> None:
        if not isinstance(visitor_id, str) or visitor_id == OWNER.id:
            raise ValueError("bad visitor")
        self.banned.add(visitor_id)
        self._save()

    def describe(self, online: Iterable[Visitor]) -> Dict[str, Any]:
        """Кто сейчас в мире. Несколько вкладок одного человека считаются за одного."""
        people = {visitor.id: visitor for visitor in online}.values()
        gods: List[Dict[str, Any]] = [
            {"id": v.id, "name": self.name(v), "owner": v.owner} for v in people if self.name(v)]
        return {"gods": sorted(gods, key=lambda g: (not g["owner"], g["name"])), "watching": len(people) - len(gods)}

    # --- файл: имена и запреты переживают перезапуск сервера

    def _load(self) -> None:
        if not self.path or not self.path.exists():
            return
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.names = {str(who): str(name) for who, name in saved["names"].items()}
            self.banned = {str(who) for who in saved["banned"]}
        except (ValueError, KeyError, TypeError, AttributeError):
            self.names, self.banned = {}, set()

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        draft = self.path.with_suffix(".tmp")
        draft.write_text(json.dumps({"names": self.names, "banned": sorted(self.banned)}, ensure_ascii=False),
                         encoding="utf-8")
        draft.replace(self.path)
