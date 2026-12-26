"""
Журнал симуляции: полная запись того, что произошло и кого это изменило.

История в БД прорежена ради скорости, поэтому по ней нельзя восстановить жизнь
агента. Журнал сравнивает состояние агентов до и после каждого события, так что
изменение не может остаться незамеченным, где бы оно ни произошло.
"""

import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, TYPE_CHECKING

from ..common.time_utils import convert_sim_time_to_human, get_simulation_day

if TYPE_CHECKING:
    from ..domain.events import BaseEvent
    from ..domain.person import Person

TRACKED_ATTRIBUTES = (
    "energy_level",
    "financial_capability",
    "social_status",
    "trend_receptivity",
    "time_budget",
    # Что у человека на душе: от -1 до 1 и от 0 до 1
    "feed_mood",
    "inspiration",
    "desire",
)

State = Dict[Any, tuple]
Record = Dict[str, Any]


class Journal:
    """Пишет записи в файл JSONL (если задан путь) и передаёт их слушателю."""

    def __init__(self, path: Optional[Path] = None, listener: Optional[Callable[[Record], None]] = None,
                 after: Optional[Tuple[int, int]] = None):
        """
        Args:
            after: Отметка из mark(): журнал продолжается с неё, а всё записанное позже стирается
        """
        self.listener = listener
        self._seq, self._size = after or (0, 0)
        self._file = None
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            if after and path.exists():
                os.truncate(path, min(self._size, path.stat().st_size))
            self._file = path.open("a" if after else "w", encoding="utf-8")

    def mark(self) -> Tuple[int, int]:
        """Место в журнале: номер последней записи и размер файла."""
        if self._file:
            self._file.flush()
            self._size = os.fstat(self._file.fileno()).st_size
        return self._seq, self._size

    @staticmethod
    def snapshot(agents: List["Person"]) -> State:
        return {
            a.id: tuple(float(getattr(a, name) or 0.0) for name in TRACKED_ATTRIBUTES)
            for a in agents
        }

    def start(self, simulation_id: Any, end_time: float, agents: List["Person"],
              hall: Optional[Record] = None, market: Optional[Record] = None) -> None:
        """Первая запись: исходное состояние, от которого отсчитываются изменения."""
        state = self.snapshot(agents)
        self._write({
            "type": "start",
            "t": 0.0,
            "simulation_id": str(simulation_id),
            "end_time": end_time,
            "hall": hall,
            "market": market,
            "agents": [
                {
                    "id": str(a.id),
                    "name": f"{a.first_name} {a.last_name}",
                    "gender": a.gender,
                    "born": a.date_of_birth.isoformat() if a.date_of_birth else None,
                    "profession": a.profession,
                    "interests": a.interests,
                    "circle": [str(friend) for friend in a.circle],
                    "routine": asdict(a.routine) if a.routine else None,
                    "state": dict(zip(TRACKED_ATTRIBUTES, state[a.id])),
                }
                for a in agents
            ],
        })

    def event(self, event: "BaseEvent", before: State, agents: List["Person"],
              hall: Optional[Record] = None, market: Optional[Record] = None) -> None:
        """Записывает событие и разницу состояний, которую оно оставило."""
        after = self.snapshot(agents)
        changes = {}
        for agent_id, new in after.items():
            old = before[agent_id]
            if new != old:
                changes[str(agent_id)] = {
                    name: [round(o, 4), round(n, 4)]
                    for name, o, n in zip(TRACKED_ATTRIBUTES, old, new)
                    if o != n
                }

        record: Record = {"type": event.__class__.__name__, "t": round(event.timestamp, 3)}
        agent_id = getattr(event, "agent_id", None)
        if agent_id:
            record["agent_id"] = str(agent_id)
        if getattr(event, "purchase_level", None):
            record["purchase_level"] = event.purchase_level
        for name in ("item", "virtue", "price", "shop", "payer", "short", "fee"):
            if getattr(event, name, None):
                record[name] = getattr(event, name)
        if getattr(event, "care", None):
            record["care"], record["helper_id"] = event.care, str(event.helper_id)
        if getattr(event, "because", None):
            record["because"] = str(event.because)

        post = getattr(event, "created_trend", None)
        if post:
            record["post"] = {
                "id": str(post.trend_id),
                "topic": post.topic.upper(),
                "sentiment": post.sentiment,
                "coverage": post.coverage_level,
                "virality": round(post.base_virality_score, 3),
                "parent_id": str(post.parent_trend_id) if post.parent_trend_id else None,
            }

        if post and post.speech:
            record["post"]["text"] = post.speech
        if post and post.purpose:
            record["post"]["purpose"] = post.purpose
        if post and post.purpose and post.story:
            record["post"]["story"] = post.story

        if post and post.ad:
            record["post"]["ad"] = post.ad

        if hall is not None:
            record["hall"] = hall
        if market is not None:
            record["market"] = market

        condition = getattr(event, "condition", None)
        if condition:
            city = condition()
            record["city"] = {"kind": city.kind, "code": city.code, "title": city.title,
                              "text": event.text, "until": round(city.until, 3), "slot": city.slot}
            if getattr(event, "why", None):
                record["city"]["why"] = event.why
            if getattr(event, "god", None):
                record["city"]["god"] = event.god
        if getattr(event, "slot", None):
            record["ended"] = event.slot

        readers = getattr(event, "readers", None)
        if readers is not None:
            record["trend_id"] = str(event.trend_id)
            record["readers"] = {str(reader): aligned for reader, aligned in readers.items()}
        if getattr(event, "victims", None):
            record["victims"] = {str(victim): round(loss, 4) for victim, loss in event.victims.items()}

        record["changes"] = changes
        self._write(record)

    def text(self, post_id: str, t: float, text: str) -> None:
        """Слова поста, если их сочинила модель: повторить их по журналу иначе нельзя."""
        self._write({"type": "text", "t": round(t, 3), "post_id": post_id, "text": text}, tell=False)

    def close(self) -> None:
        if self._file:
            self.mark()
            self._file.close()
            self._file = None

    def _write(self, record: Record, tell: bool = True) -> None:
        self._seq += 1
        record = {
            "seq": self._seq,
            "day": get_simulation_day(record["t"]),
            "clock": convert_sim_time_to_human(record["t"]),
            **record,
        }
        if self._file:
            self._file.write(json.dumps(record, ensure_ascii=False) + "\n")
        if self.listener and tell:
            self.listener(record)
