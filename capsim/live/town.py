"""
Где сейчас каждый житель.

Движок не знает о местах: он считает только события. Здесь по времени суток,
профессии, погоде, законам и последним делам человека выбирается место, где его
показать на карте. На саму симуляцию это не влияет.
"""

import random
from typing import Any, Dict, NamedTuple, Optional, Set

from ..common.time_utils import get_simulation_day

HOMES = 10

PLACES: Dict[str, str] = {
    "factory": "Завод", "office": "Офисы", "hospital": "Больница", "school": "Школа", "hall": "Мэрия",
    "theatre": "Театр", "library": "Библиотека", "temple": "Храм", "cafe": "Кафе", "shop": "Продукты",
    "mall": "Торговый центр", "showroom": "Автосалон", "park": "Парк", "square": "Площадь", "stadium": "Стадион",
    **{f"home{i}": f"Дом {i + 1}" for i in range(HOMES)},
}

WORK: Dict[str, Optional[str]] = {
    "ShopClerk": "shop", "Worker": "factory", "Developer": "office", "Politician": "hall", "Blogger": "cafe",
    "Businessman": "office", "SpiritualMentor": "temple", "Philosopher": "library", "Unemployed": None,
    "Teacher": "school", "Artist": "theatre", "Doctor": "hospital",
    "Student": "school", "Artisan": "shop", "Marketer": "office", "Athlete": "stadium", "Fraudster": "mall",
}

PURCHASES = {"L1": "shop", "L2": "mall", "L3": "showroom"}
ITEMS = {"одежда": "mall", "жильё": "office"}  # остальное продают там, где велит уровень покупки
VIRTUES = {"education": "library", "sport": "stadium", "spiritual": "temple", "art": "theatre"}
LEISURE = ("park", "park", "square", "cafe", "stadium", "theatre", "mall")
SHELTER = {"park": "cafe", "square": "hall", "stadium": "mall"}

ERRAND_MIN = 45
LUNCH_MIN = 45
OUTING_MIN = 100
TIRED = 1.0


class Habits(NamedTuple):
    home: str
    work: Optional[str]
    late: float  # на сколько минут человек живёт позже других


class Errand(NamedTuple):
    place: str
    until: float


def habits(number: int, agent: Dict[str, Any]) -> Habits:
    late = random.Random(agent["id"]).uniform(0, 60)
    return Habits(f"home{number % HOMES}", WORK[agent["profession"]], late)


def errand_place(record: Dict[str, Any]) -> str:
    """Куда человек пошёл ради покупки или саморазвития, судя по записи журнала."""
    if "purchase_level" in record:
        return ITEMS.get(record.get("item")) or PURCHASES[record["purchase_level"]]
    return VIRTUES.get(record.get("virtue"), "library")


def whereabouts(agent: Dict[str, Any], habit: Habits, now: float, codes: Set[str],
                errand: Optional[Errand] = None) -> str:
    """
    Выбирает место человека. При одинаковых аргументах ответ всегда одинаков.

    Args:
        agent: Житель с полями id и state
        habit: Его привычки
        now: Время симуляции в минутах, 0 это 08:00
        codes: Коды действующих погоды и законов
        errand: Дело, ради которого он вышел, если есть

    Returns:
        Ключ из PLACES
    """
    minute = (now + 8 * 60) % 1440 - habit.late
    if not 8 * 60 <= minute < 22 * 60 + 30:
        return habit.home

    work_ends = (14 if "short_day" in codes else 18) * 60
    lunch = 12 * 60 + 30 <= minute < 12 * 60 + 30 + LUNCH_MIN
    if errand and now < errand.until:
        place = errand.place
    elif habit.work and minute < work_ends and not lunch:
        place = habit.work
    elif agent["state"]["energy_level"] < TIRED or (minute >= work_ends and "storm" in codes):
        return habit.home
    else:
        outing = random.Random(f"{agent['id']}|{get_simulation_day(now)}|{int(minute // OUTING_MIN)}")
        good_day = {"sun", "heat"} & codes
        place = outing.choice(("park", "square", "stadium") if good_day else (*LEISURE, habit.home))

    if {"rain", "storm"} & codes:
        place = SHELTER.get(place, place)
    return place
