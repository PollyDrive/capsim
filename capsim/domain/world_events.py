"""
Внешние события мира: погода, законы и новости.

Каждое событие выходит в ленту записью от города, может сразу изменить состояние
людей и оставляет после себя условие, которое действует несколько часов.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional, Union, TYPE_CHECKING

import yaml

from ..common.mechanics import MECHANICS
from .events import BaseEvent, EventPriority, TrendInfluenceEvent
from .trend import CoverageLevel, Trend, side

if TYPE_CHECKING:
    from ..engine.simulation_engine import SimulationEngine

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "world_events.yaml"
CATALOG: Dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))

WEATHER_SLOT = "weather"  # погода одна: новая сменяет прежнюю


@dataclass
class Condition:
    """То, что действует на мир, пока не истечёт."""

    slot: str
    kind: str
    code: str
    title: str
    until: float
    recovery: float = 1.0
    mood: Union[float, Dict[str, float]] = field(default_factory=dict)
    only_positive: bool = False
    income: float = 1.0
    ad_ban: bool = False
    tax: float = 0.0
    fraud: float = 1.0

    def mood_for(self, topic: str) -> float:
        return self.mood.get(topic.upper(), 0.0) if isinstance(self.mood, dict) else self.mood


class CityNewsEvent(BaseEvent):
    """Запись от города, которую прочитают все."""

    kind = "news"

    def __init__(self, timestamp: float, text: str, topic: str, sentiment: str,
                 priority: int = EventPriority.TREND):
        super().__init__(priority, timestamp)
        self.text = text
        self.topic = topic.upper()
        self.sentiment = sentiment
        self.created_trend: Optional[Trend] = None

    def condition(self) -> Condition:
        spec = CATALOG["NEWS"]
        shift = spec["mood"] if side(self.sentiment) == "Positive" else -spec["mood"]
        return Condition(
            slot=f"news-{self.event_id}", kind=self.kind, code="news", title="Новость",
            until=self.timestamp + spec["hours"] * 60, mood={self.topic: shift},
        )

    def effects(self) -> Dict[str, float]:
        return {}

    def process(self, engine: "SimulationEngine") -> None:
        condition = self.condition()
        engine.conditions[condition.slot] = condition

        effects = self.effects()
        money = effects.get("financial_capability", 0.0)
        if money > 0:
            effects["financial_capability"] = min(money, engine.hall.treasury / max(1, len(engine.agents)))
        for agent in engine.agents if effects else []:
            for name, delta in effects.items():
                old = getattr(agent, name)
                agent.apply_effects({name: delta})
                if name == "financial_capability":
                    engine.hall.treasury -= getattr(agent, name) - old  # деньги приходят из казны и уходят в неё
                engine.add_to_batch_update({
                    "type": "attribute_history",
                    "person_id": agent.id,
                    "simulation_id": engine.simulation_id,
                    "attribute_name": name,
                    "old_value": old,
                    "new_value": getattr(agent, name),
                    "delta": delta,
                    "reason": self.__class__.__name__,
                    "source_trend_id": None,
                    "change_timestamp": self.timestamp,
                })

        self._publish(engine)

    def _publish(self, engine: "SimulationEngine") -> None:
        spec = CATALOG["CITY_POST"]
        trend = Trend.create_from_action(
            topic=self.topic, originator_id=None, simulation_id=engine.simulation_id,
            base_virality=spec["virality"], coverage_level=CoverageLevel.HIGH.value,
            sentiment=self.sentiment,
        )
        trend.posted_at, trend.reply_boost = self.timestamp, spec["reply_boost"]
        trend.spark = MECHANICS["TRENDS"]["god_news" if self.kind == "news" else "news"]
        trend.story = self.condition().code
        engine.active_trends[str(trend.trend_id)] = trend
        self.created_trend = trend
        engine.add_to_batch_update({
            "type": "trend_creation",
            "trend_id": trend.trend_id,
            "simulation_id": trend.simulation_id,
            "topic": trend.topic,
            "originator_id": None,
            "base_virality_score": trend.base_virality_score,
            "coverage_level": trend.coverage_level,
            "sentiment": trend.sentiment,
            "parent_trend_id": None,
            "timestamp": self.timestamp,
        })
        reading = TrendInfluenceEvent(self.timestamp + 5.0, trend.trend_id)
        engine.add_event(reading, reading.priority, reading.timestamp)


class _CatalogEvent(CityNewsEvent):
    """Событие, описанное в config/world_events.yaml."""

    section: str

    def __init__(self, timestamp: float, code: str, strength: float, priority: int):
        if code not in CATALOG[self.section]:
            raise ValueError(f"unknown {self.kind}: {code}")
        self.spec = CATALOG[self.section][code]
        self.code = code
        self.strength = strength
        super().__init__(timestamp, self.spec["news"], self.spec["topic"], self.spec["sentiment"], priority)

    def condition(self) -> Condition:
        return Condition(
            slot=WEATHER_SLOT if self.kind == "weather" else f"{self.kind}-{self.code}",
            kind=self.kind, code=self.code, title=self.spec["title"],
            until=self.timestamp + self.spec["hours"] * 60,
            recovery=self.spec.get("recovery", 1.0),
            mood=self.spec.get("mood", {}),
            only_positive=self.spec.get("only_positive", False),
            income=self.spec.get("income", 1.0),
            ad_ban=self.spec.get("ad_ban", False),
            tax=self.spec.get("tax", 0.0),
            fraud=self.spec.get("fraud", 1.0),
        )

    def effects(self) -> Dict[str, float]:
        return {name: delta * self.strength for name, delta in self.spec.get("effects", {}).items()}


class WeatherEvent(_CatalogEvent):
    """Перемена погоды."""

    kind, section = "weather", "WEATHER"

    def __init__(self, timestamp: float, weather_type: str, severity: float = 1.0):
        super().__init__(timestamp, weather_type, severity, EventPriority.WEATHER)
        self.weather_type = weather_type
        self.severity = severity


class LawEvent(_CatalogEvent):
    """Новый закон."""

    kind, section = "law", "LAWS"

    def __init__(self, timestamp: float, law_type: str, impact_factor: float = 1.0, signed: str = "", why: str = ""):
        super().__init__(timestamp, law_type, impact_factor, EventPriority.LAW)
        self.law_type = law_type
        self.impact_factor = impact_factor
        self.why = why  # что в городе привело к этому закону
        if signed:
            self.text = f"{self.text} {signed}"

    def process(self, engine: "SimulationEngine") -> None:
        engine.hall.spend(self.spec.get("cost", 0.0) * len(engine.agents))
        super().process(engine)
        engine.hall.judge_law(self.code, engine)


class ConditionEndEvent(BaseEvent):
    """Досрочный конец погоды или закона."""

    def __init__(self, timestamp: float, slot: str):
        super().__init__(EventPriority.SYSTEM, timestamp)
        self.slot = slot

    def process(self, engine: "SimulationEngine") -> None:
        engine.conditions.pop(self.slot, None)
