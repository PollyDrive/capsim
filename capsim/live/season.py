"""Сезоны: летопись идущего мира, его карма и память о прошлых мирах."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional

import yaml

from ..domain.trend import side

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "seasons.yaml"
SEASONS: Dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
BREAK_SEC: float = SEASONS["BREAK_SEC"]
KARMA: Dict[str, Dict[str, Any]] = SEASONS["KARMA"]
DAY_MIN = 1440.0

Record = Dict[str, Any]
Karma = Dict[str, float]


class Chronicle:
    """Копит всё, что понадобится для итогов сезона."""

    def __init__(self) -> None:
        self.started: Dict[str, Dict[str, float]] = {}
        self.touched = {"Positive": 0, "Negative": 0}
        self.victims = 0
        self.scandals = 0
        self.resignations = 0
        self.mayors: List[Dict[str, str]] = []
        self.laws: Dict[str, int] = {}
        self.gods: Dict[str, Dict[str, Any]] = {}
        self.helped: Dict[str, int] = {}  # кто скольким помог

    def begin(self, agents: Dict[str, Record]) -> None:
        self.started = {agent_id: dict(agent["state"]) for agent_id, agent in agents.items()}

    def note(self, record: Record) -> None:
        self.victims += len(record.get("victims", ()))
        if "care" in record:
            self.helped[record["helper_id"]] = self.helped.get(record["helper_id"], 0) + 1
        if "post" in record:
            self.scandals += record["type"] == "ScandalEvent"
            self.resignations += record["type"] == "ResignationEvent"
        if record.get("city", {}).get("kind") == "law":
            title = record["city"]["title"]
            self.laws[title] = self.laws.get(title, 0) + 1
        mayor = (record.get("hall") or {}).get("mayor")
        if mayor and (not self.mayors or self.mayors[-1]["id"] != mayor["id"]):
            self.mayors.append({"id": mayor["id"], "camp": mayor["camp"]})

    def act(self, visitor_id: str, name: str) -> None:
        """Бог вмешался в мир."""
        god = self.gods.setdefault(visitor_id, {"id": visitor_id, "acts": 0, "touched": 0})
        god["name"] = name
        god["acts"] += 1

    def read(self, post: Record, touched: int) -> None:
        if post["purpose"] != "ad":  # радость рекламы ничего не говорит о настроении города
            self.touched[side(post["sentiment"])] += touched
        if post["god"] and post["god"]["id"] in self.gods:
            self.gods[post["god"]["id"]]["touched"] += touched

    # --- итоги

    def _mean_money(self, states: Collection[Dict[str, float]]) -> float:
        return sum(s["financial_capability"] for s in states) / max(1, len(states))

    def measure(self, agents: Dict[str, Record], now: float) -> Karma:
        """Сырые показатели, из которых складывается карма."""
        person_days = max(1.0, now / DAY_MIN) * max(1, len(agents))
        gained = self._mean_money([a["state"] for a in agents.values()]) - self._mean_money(self.started.values())
        touched = sum(self.touched.values())
        return {
            "wealth": gained,
            "mood": self.touched["Positive"] / touched if touched else KARMA["mood"]["usual"],
            "honesty": -(self.victims + SEASONS["SCANDAL"] * self.scandals) / person_days,
        }

    def karma(self, agents: Dict[str, Record], now: float) -> Karma:
        return {code: round(min(1.0, max(-1.0, (value - KARMA[code]["usual"]) / KARMA[code]["spread"])), 2)
                for code, value in self.measure(agents, now).items()}

    def results(self, agents: Dict[str, Record], posts: Collection[Record], now: float) -> Dict[str, Any]:
        """Чем запомнился мир."""
        def champion(attribute: str) -> Optional[Dict[str, Any]]:
            gains = {i: a["state"][attribute] - self.started[i][attribute] for i, a in agents.items()}
            best = max(gains, key=gains.get, default=None)
            if best is None or gains[best] < 0.05:
                return None
            return {"name": agents[best]["name"], "profession": agents[best]["profession"], "gain": round(gains[best], 1)}

        # Ответы и речи не в счёт: запоминается то, что человек сказал от себя
        said = [p for p in posts if p["author_id"] and not p["parent"] and not p["purpose"]]
        loudest = max(said, key=lambda p: (p["touched"], p["read"]), default=None)
        kindest = max(self.helped, key=self.helped.get, default=None)
        return {
            "karma": self.karma(agents, now),
            "residents": len(agents),
            "posts": len(posts),
            "money": [round(self._mean_money(self.started.values()), 2),
                      round(self._mean_money([a["state"] for a in agents.values()]), 2)],
            "victims": self.victims,
            "scandals": self.scandals,
            "resignations": self.resignations,
            "mayors": [{"name": agents[m["id"]]["name"], "camp": m["camp"]} for m in self.mayors],
            "laws": dict(sorted(self.laws.items(), key=lambda law: -law[1])),
            "richest": champion("financial_capability"),
            "famous": champion("social_status"),
            "kindest": {"name": agents[kindest]["name"], "profession": agents[kindest]["profession"],
                        "count": self.helped[kindest]} if kindest else None,
            "loudest": {"name": agents[loudest["author_id"]]["name"], "text": loudest["text"],
                        "touched": loudest["touched"]} if loudest and loudest["touched"] else None,
            "gods": sorted(self.gods.values(), key=lambda g: (-g["touched"], -g["acts"])),
        }


class Legacy:
    """Что новый мир получает от кармы прежнего."""

    def __init__(self, karma: Optional[Karma] = None):
        self.karma = karma or {}

    def _push(self, code: str) -> float:
        return KARMA[code]["legacy"] * self.karma.get(code, 0.0)

    @property
    def money(self) -> float:
        """Во сколько раз жители богаче на старте."""
        return 1 + self._push("wealth")

    @property
    def mood(self) -> float:
        """С каким настроением жители просыпаются в первый день, от -1 до 1."""
        return self._push("mood")

    @property
    def gullibility(self) -> float:
        """Во сколько раз чаще верят мошенникам."""
        return 1 - self._push("honesty")

    def describe(self) -> List[str]:
        """Наследство словами. Пусто, если прошлый мир ничем не выделился."""
        def percent(factor: float) -> int:
            return round(abs(factor - 1) * 100)

        lines = []
        if percent(self.money):
            lines.append(f"Жители начинают {'богаче' if self.money > 1 else 'беднее'} на {percent(self.money)}%.")
        if abs(self.mood) >= 0.05:
            lines.append("Первый день город встречает в хорошем настроении." if self.mood > 0
                         else "Первый день город встречает в тревоге.")
        if percent(self.gullibility):
            lines.append(f"Мошенникам верят {'реже' if self.gullibility < 1 else 'чаще'} на {percent(self.gullibility)}%.")
        return lines


class Seasons:
    """Память о завершённых сезонах. Хранится отдельно от мира и переживает любые его поломки."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path
        self.past: List[Dict[str, Any]] = []
        if path and path.exists():
            try:
                past = json.loads(path.read_text(encoding="utf-8"))
                Legacy(past[-1]["karma"]).describe()
                self.past = [season for season in past if isinstance(season["number"], int)]
            except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                self.past = []  # испорченный файл не мешает запуску

    @property
    def number(self) -> int:
        """Номер сезона, который идёт после последнего завершённого."""
        return self.past[-1]["number"] + 1 if self.past else 1

    @property
    def legacy(self) -> Legacy:
        return Legacy(self.past[-1]["karma"] if self.past else None)

    def finish(self, results: Dict[str, Any], days: int) -> None:
        season = {"number": self.number, "days": days,
                  "ended": datetime.now(timezone.utc).isoformat(timespec="seconds"), **results}
        self.past = [*self.past, season][-SEASONS["KEEP"]:]
        self._save()

    def describe(self, banned: Collection[str] = ()) -> List[Dict[str, Any]]:
        """Прошлые сезоны от нового к старому, без тех, кому закрыт вход."""
        return [{**season, "gods": [{k: v for k, v in god.items() if k != "id"}
                                    for god in season["gods"] if god["id"] not in banned],
                 "legacy": Legacy(season["karma"]).describe()} for season in reversed(self.past)]

    def _save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        draft = self.path.with_suffix(".tmp")
        draft.write_text(json.dumps(self.past, ensure_ascii=False), encoding="utf-8")
        draft.replace(self.path)
