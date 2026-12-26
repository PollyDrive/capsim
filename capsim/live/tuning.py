"""
Настройки мира, которые можно менять с экрана.

Исходные значения лежат в config/mechanics.yaml. Правки с экрана меняют механики
сразу, а в файл настроек попадает только то, что отличается от исходного.
"""

import copy
import json
import math
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional

from ..common.mechanics import MECHANICS

DEFAULTS: Dict[str, Any] = copy.deepcopy(MECHANICS)


class Knob(NamedTuple):
    path: str
    group: str
    label: str
    hint: str
    top: float


# Нижняя граница у всех ручек 0: механика выключена
KNOBS = (
    Knob("TONE.energy", "Настроение ленты", "Усталость", "Насколько вымотанный человек пишет тревожнее", .5),
    Knob("TONE.money", "Настроение ленты", "Деньги", "Насколько бедность портит тон, сильнее всего в постах об экономике", .5),
    Knob("TONE.feed", "Настроение ленты", "Прочитанное", "Насколько чужие посты заражают настроением", .4),
    Knob("TONE.reply", "Настроение ленты", "Тон ответа", "Насколько ответ подхватывает тон исходного поста", .4),
    Knob("TONE.funny", "Настроение ленты", "Забавное", "Какая доля хороших постов развлекает, а не вдохновляет", 1),
    Knob("TONE.angry", "Настроение ленты", "Возмущение", "Какая доля плохих постов возмущает, а не тревожит", 1),
    Knob("FEED.worry", "Настроение ленты", "Цена тревоги", "Сколько свободного времени отнимает тревожный пост", .2),
    Knob("TRENDS.pull", "Тренды", "Заразность тем", "Насколько чаще люди пишут о том, что зацепило их в ленте", 300),
    Knob("TRENDS.tires", "Тренды", "Пресыщение", "Как быстро тема надоедает тем, кто о ней читает", .2),
    Knob("CARE.power", "Помощь", "Врач, учитель, наставник", "Сколько пользы приносит приём, занятие или беседа", 2),
    Knob("SLEEP.gain", "Сутки", "Сила сна", "Сколько сил возвращает сон", .3),
    Knob("WORK.pay", "Сутки", "Зарплаты", "Во сколько раз смена оплачивается щедрее обычного", 2),
    Knob("WORK.posting", "Сутки", "Лента на работе", "Как часто на смене отвлекаются на ленту", 1),
    Knob("INSPIRATION.weight", "Желания", "Вдохновение", "Как сильно хорошие новости толкают к саморазвитию", 6),
    Knob("ADVERTISING.weight", "Желания", "Сила рекламы", "Как сильно реклама толкает к покупкам", 9),
    Knob("SHOW_OFF.chance", "Желания", "Хвастовство", "Как часто о крупной покупке пишут в ленту", 1),
    Knob("ATTENTION_COST.High", "Влияние", "Цена громкого поста", "Сколько статуса стоит самый широкий охват", .2),
    Knob("FRAUD.chance", "Мошенники", "Убедительность", "Как часто доверчивый читатель попадается", .6),
    Knob("FRAUD.share", "Мошенники", "Жадность", "Какую долю денег теряет жертва", .6),
)
MONEY_RANGE = (.3, 2.0)
AGENTS_RANGE = (10, 150)
DAYS_RANGE = (1, 30)
MAX_SHARE = .5


def _number(value: Any, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("a number is expected")
    return min(high, max(low, value))


def _get(tree: Dict[str, Any], path: str) -> float:
    section, name = path.split(".")
    return tree[section][name]


class Tuning:
    """Текущие настройки: механики действуют сразу, состав жителей со следующего мира."""

    def __init__(self, agents: int, days: int, path: Optional[Path] = None):
        self.agents, self.days, self.money = agents, days, 1.0
        self.path = path
        if path and path.exists():
            try:
                self.apply(json.loads(path.read_text(encoding="utf-8")), save=False)
            except (ValueError, AttributeError):
                pass  # испорченный файл не мешает запуску, остаются исходные значения

    def apply(self, changes: Dict[str, Any], save: bool = True) -> None:
        """Проверяет все правки и только потом применяет их."""
        knobs = {k.path: k for k in KNOBS}
        mechanics = {p: _number(v, 0, knobs[p].top) for p, v in changes.get("mechanics", {}).items() if p in knobs}
        shares = {p: _number(v, 0, MAX_SHARE) for p, v in changes.get("population", {}).items()
                  if p in MECHANICS["POPULATION"]}
        if not any({**MECHANICS["POPULATION"], **shares}.values()):
            raise ValueError("nobody to live in the world")
        agents = int(_number(changes.get("agents", self.agents), *AGENTS_RANGE))
        days = int(_number(changes.get("days", self.days), *DAYS_RANGE))
        money = _number(changes.get("money", self.money), *MONEY_RANGE)

        for path, value in mechanics.items():
            section, name = path.split(".")
            MECHANICS[section][name] = value
        MECHANICS["POPULATION"].update(shares)
        self.agents, self.days, self.money = agents, days, money
        if save:
            self._save()

    def reset(self) -> None:
        """Возвращает механики и состав жителей к config/mechanics.yaml."""
        self.apply({
            "mechanics": {k.path: _get(DEFAULTS, k.path) for k in KNOBS},
            "population": DEFAULTS["POPULATION"],
            "money": 1.0,
        })

    def enrich(self, professions: Dict[str, Any], legacy: float = 1.0) -> None:
        """
        Меняет стартовые деньги в справочнике профессий будущего мира.

        Args:
            legacy: Во сколько раз прошлый мир сделал этот богаче
        """
        for spec in professions.values():
            wealth = spec["attributes"]
            wealth["financial_capability"] = [min(5.0, v * self.money * legacy) for v in wealth["financial_capability"]]

    def describe(self) -> Dict[str, Any]:
        """Всё, что нужно экрану настроек."""
        knobs: List[Dict[str, Any]] = [
            {**k._asdict(), "value": _get(MECHANICS, k.path), "usual": _get(DEFAULTS, k.path)} for k in KNOBS
        ]
        return {
            "knobs": knobs,
            "population": dict(MECHANICS["POPULATION"]),
            "max_share": MAX_SHARE,
            "agents": self.agents, "agents_range": AGENTS_RANGE,
            "days": self.days, "days_range": DAYS_RANGE,
            "money": self.money, "money_range": MONEY_RANGE,
        }

    def _save(self) -> None:
        if not self.path:
            return
        changed = {
            "agents": self.agents, "days": self.days, "money": self.money,
            "mechanics": {k.path: _get(MECHANICS, k.path) for k in KNOBS
                          if _get(MECHANICS, k.path) != _get(DEFAULTS, k.path)},
            "population": {p: s for p, s in MECHANICS["POPULATION"].items() if s != DEFAULTS["POPULATION"][p]},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(changed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
