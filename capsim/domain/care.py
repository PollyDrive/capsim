"""
Помощь: врач возвращает силы, учитель учит не верить обману, наставник успокаивает.

Раз в час каждый из них на своей смене принимает того, кому это нужнее всего.
Числа лежат в config/mechanics.yaml, раздел CARE.
"""

import random
from typing import TYPE_CHECKING, Any, Dict, List, Optional
from uuid import UUID

from ..common.mechanics import MECHANICS
from . import schedule
from .events import BaseEvent, EventPriority, _PersonalEvent

if TYPE_CHECKING:
    from ..engine.simulation_engine import SimulationEngine
    from .person import Person

HELPERS = ("Doctor", "Teacher", "SpiritualMentor")


def need(person: "Person", helper: str) -> float:
    """Насколько человеку нужен врач, учитель или наставник. 0, если не нужен."""
    spec = MECHANICS["CARE"][helper]
    if helper == "Doctor":
        return max(0.0, spec["energy_below"] - float(person.energy_level))
    if helper == "Teacher":
        fraud = MECHANICS["FRAUD"]
        if person.profession in fraud["professions"] or person.wary >= spec["enough"]:
            return 0.0
        trust = float(person.trend_receptivity) - fraud["gullible_from"]
        return max(0.0, trust) + person.cheated if trust > 0 else 0.0
    gloom = -person.feed_mood - spec["gloom_from"]
    return max(0.0, gloom) + (person.cheated if person.cheated >= spec["cheated_from"] else 0.0)


def give(person: "Person", helper: str) -> None:
    """Меняет того, кому помогли."""
    spec = MECHANICS["CARE"][helper]
    power = MECHANICS["CARE"]["power"]
    if helper == "Doctor":
        person.apply_effects({"energy_level": spec["energy"] * power})
    elif helper == "Teacher":
        person.wary = min(1.0, person.wary + spec["wary"] * power)
        person.inspiration = min(1.0, person.inspiration + spec["inspiration"] * power)
    else:
        person.feed_mood = min(1.0, person.feed_mood + spec["mood"] * power)
        person.calm = min(1.0, person.calm + spec["calm"] * power)
        person.cheated *= max(0.0, 1 - spec["forgives"] * power)
    if random.random() < MECHANICS["CARE"]["talks"]:
        person.on_mind = spec["topic"]


class CareEvent(_PersonalEvent):
    """Один человек помог другому: приём у врача, занятие или беседа."""

    def __init__(self, timestamp: float, agent_id: UUID, helper_id: UUID, care: str):
        super().__init__(timestamp, agent_id)
        self.helper_id = helper_id
        self.care: Optional[str] = care  # профессия того, кто помогает; None, если встреча не вышла

    def happen(self, agent: "Person", engine: "SimulationEngine") -> None:
        if not agent.awake(self.timestamp):  # собирался прийти, но уснул
            self.care = None
            return
        give(agent, self.care)
        agent.cared[self.care] = self.timestamp
        helper = engine.find_agent(self.helper_id)
        if helper:
            helper.apply_effects({"energy_level": -MECHANICS["CARE"]["tires"], "social_status": MECHANICS["CARE"]["thanks"]})


class ReceptionEvent(BaseEvent):
    """Начало часа: те, кто на смене, выбирают, кого принять."""

    def __init__(self, timestamp: float):
        super().__init__(EventPriority.SYSTEM, timestamp)

    def process(self, engine: "SimulationEngine") -> None:
        spec = MECHANICS["CARE"]
        busy: Dict[Any, bool] = {}
        for helper in self._on_duty(engine) if spec["power"] > 0 else []:
            person = self._neediest(engine, helper, busy)
            if person:
                busy[person.id] = True
                visit = CareEvent(self.timestamp + random.uniform(1.0, 40.0), person.id, helper.id, helper.profession)
                if engine.should_schedule_future_event(visit.timestamp):
                    engine.add_event(visit, visit.priority, visit.timestamp)

        following = ReceptionEvent(self.timestamp + spec["every"])
        if engine.should_schedule_future_event(following.timestamp):
            engine.add_event(following, following.priority, following.timestamp)

    def _on_duty(self, engine: "SimulationEngine") -> List["Person"]:
        short = engine.short_day()
        staff = [p for p in engine.agents if p.profession in HELPERS and p.energy_level >= MECHANICS["WORK"]["min_energy"]
                 and p.doing(self.timestamp, short) == schedule.WORK]
        random.shuffle(staff)
        return staff

    def _neediest(self, engine: "SimulationEngine", helper: "Person", busy: Dict[Any, bool]) -> Optional["Person"]:
        care, again = helper.profession, MECHANICS["CARE"]["again"]
        waiting = [(need(p, care), p) for p in engine.agents
                   if p is not helper and p.id not in busy and p.awake(self.timestamp)
                   and self.timestamp - p.cared.get(care, -again) >= again]
        level, person = max(waiting, key=lambda pair: pair[0], default=(0.0, None))
        return person if level > 0 else None
