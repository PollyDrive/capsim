"""
Где сейчас каждый житель.

Движок не знает о местах: он считает только события. Здесь по расписанию человека
(capsim/domain/schedule.py), погоде, законам и последним делам выбирается место,
где его показать на карте. На саму симуляцию это не влияет.
"""

import random
from typing import Any, Dict, NamedTuple, Optional, Set

from ..common.mechanics import MECHANICS
from ..domain.schedule import SHORT_DAY, SLEEP, WORK as ON_SHIFT, Routine, activity, clock_hour, next_bed

HOMES = 5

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
    "Journalist": "office",
}

PURCHASES = {"L1": "shop", "L2": "mall", "L3": "showroom"}
ITEMS = {"одежда": "mall", "жильё": "office"}  # остальное продают там, где велит уровень покупки
VIRTUES = {"education": "library", "sport": "stadium", "spiritual": "temple", "art": "theatre"}
CARE = {profession: WORK[profession] for profession in ("Doctor", "Teacher", "SpiritualMentor")}
LEISURE = ("park", "park", "square", "cafe", "stadium", "theatre", "mall")
SHELTER = {"park": "cafe", "square": "hall", "stadium": "mall"}

NIGHT_PLACES = {"cafe", "square", "park", "hospital", "factory"}  # остальное ночью закрыто
NIGHT_OUT = ("cafe", "cafe", "square", "park")

ERRAND_MIN = 45
OUTING_MIN = 100
BEFORE_BED_MIN = 40
TIRED = 1.0


class Habits(NamedTuple):
    home: str
    work: Optional[str]
    routine: Routine


class Errand(NamedTuple):
    place: str
    until: float


def habits(number: int, agent: Dict[str, Any]) -> Habits:
    routine = Routine(**{**agent["routine"], "shift": tuple(agent["routine"]["shift"] or ()) or None})
    work = WORK[agent["profession"]] if routine.shift else None
    if routine.nocturnal and work and work not in NIGHT_PLACES:
        work = "cafe"
    return Habits(f"home{number % HOMES}", work, routine)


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
    doing = activity(habit.routine, now, SHORT_DAY in codes)
    if doing == SLEEP:
        return habit.home

    energy, hour = agent["state"]["energy_level"], clock_hour(now)
    night = not 7 <= hour < 23
    if errand and now < errand.until:
        place = errand.place
    elif doing == ON_SHIFT and energy >= MECHANICS["WORK"]["min_energy"]:
        place = habit.work
    elif energy < TIRED or "storm" in codes or next_bed(habit.routine, now) - now < BEFORE_BED_MIN:
        return habit.home
    else:
        outing = random.Random(f"{agent['id']}|{int(now // OUTING_MIN)}")
        good_day = {"sun", "heat"} & codes and hour < 22
        choice = NIGHT_OUT if night else ("park", "square", "stadium") if good_day else LEISURE
        place = outing.choice((*choice, habit.home) if night or not good_day else choice)
    if night and place not in NIGHT_PLACES:
        return habit.home

    if {"rain", "storm"} & codes:
        place = SHELTER.get(place, place)
    return place
