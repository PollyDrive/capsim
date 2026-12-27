"""
Сутки жителя: когда он спит, работает и свободен.

Это единственный источник расписания: по нему живёт движок, и по нему же карта
расставляет людей. Время везде в минутах симуляции, 0 это 08:00 первого дня.
Числа лежат в config/mechanics.yaml, разделы SLEEP, WORK, SHOPS и RHYTHM.
"""

import random
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional, Tuple, TYPE_CHECKING

from ..common.mechanics import MECHANICS

if TYPE_CHECKING:
    from .person import Person

DAY = 1440.0
START = 480.0  # симуляция начинается в 08:00
STEP = 10.0

SLEEP, WORK, LUNCH, FREE = "sleep", "work", "lunch", "free"
SHORT_DAY = "short_day"  # код закона, который укорачивает смену

Window = Tuple[float, float]


@dataclass(frozen=True)
class Routine:
    """Привычный режим. Все времена в минутах от полуночи."""

    seed: str
    chronotype: str  # lark, usual или owl
    nocturnal: bool  # живёт ночью
    bed: float  # отбой; отрицательный, если ложится до полуночи
    wake: float
    shift: Optional[Window] = None  # конец больше 1440, если смена кончается утром


def make_routine(person_id: str, profession: str, nocturnal: bool = False, number: int = 0) -> Routine:
    """
    Придумывает режим. При одинаковых аргументах ответ всегда одинаков.

    Args:
        nocturnal: Работает в ночь или просто живёт ночью
        number: Который он по счёту в своей профессии: коллеги делят смены по очереди
    """
    spec, luck = MECHANICS["SLEEP"], random.Random(f"routine|{person_id}")
    kinds = spec["chronotypes"]
    shifts = MECHANICS["WORK"]["night_shifts" if nocturnal else "shifts"].get(profession)
    start, end = shifts[number % len(shifts)] if shifts else (24, 24)
    # Кому на работу с утра, тот совой жить не может
    able = {name: kind["share"] for name, kind in kinds.items() if start >= kind.get("from", 0)}
    chronotype = luck.choices(list(able), weights=list(able.values()))[0]
    need = (spec["hours"] + luck.uniform(-0.5, 0.5)) * 60
    if nocturnal:
        chronotype, natural = "owl", spec["night_wake"] * 60 + luck.uniform(-30, 30)
    else:
        need += (kinds[chronotype].get("hours", spec["hours"]) - spec["hours"]) * 60
        natural = (spec["wake"] + kinds[chronotype]["shift"]) * 60 + luck.uniform(-20, 20)

    shift = None
    bed, wake = natural - need, natural
    if shifts:
        shift = (start * 60.0, end * 60.0)
        # Будильнику всё равно, кто как привык: отбой прежний, а сон короче
        wake = min(natural, shift[0] - spec["before_work"])
        if nocturnal:
            bed = max(bed, shift[1] - DAY + spec["before_work"])  # сначала доработать и дойти до дома
    return Routine(person_id, chronotype, nocturnal, round(bed, 1), round(wake, 1), shift)


def assign_routines(people: List["Person"]) -> None:
    """Раздаёт режимы. Ночных людей в каждой профессии ровно столько, сколько велит WORK.nocturnal."""
    seen: Dict[str, int] = {}
    owls: Dict[str, int] = {}
    for person in sorted(people, key=lambda p: str(p.id)):
        job = person.profession
        number = seen.get(job, 0)
        seen[job] = number + 1
        nights = int((number + 1) * MECHANICS["WORK"]["nocturnal"].get(job, 0.0) + 1e-9)
        nocturnal = nights > owls.get(job, 0)
        owls[job] = nights
        person.routine = make_routine(str(person.id), job, nocturnal, nights - 1 if nocturnal else number - nights)


@lru_cache(maxsize=20_000)
def sleep_window(routine: Routine, day: int) -> Window:
    """Сон, который кончается в этот календарный день. Ложатся каждый раз чуть по-разному."""
    luck = random.Random(f"{routine.seed}|{day}")
    late = luck.uniform(-20, 40)
    if luck.random() < MECHANICS["SLEEP"]["restless"]:
        late = luck.uniform(60, 150)
    late = min(late, routine.wake - routine.bed - MECHANICS["SLEEP"]["least"] * 60)
    base = day * DAY - START
    return base + routine.bed + late, base + routine.wake + luck.uniform(-10, 10)


def shift_window(routine: Routine, day: int, short: bool = False) -> Optional[Window]:
    """Смена, которая начинается в этот календарный день."""
    if not routine.shift:
        return None
    base = day * DAY - START
    start, end = routine.shift
    if short:
        end -= MECHANICS["WORK"]["short_day"] * 60
    return base + start, base + end


def _day(t: float) -> int:
    return int((t + START) // DAY)


def activity(routine: Optional[Routine], t: float, short: bool = False) -> str:
    """Чем занят человек: sleep, work, lunch или free."""
    if routine is None:
        return FREE
    today = _day(t)
    if any(start <= t < end for start, end in (sleep_window(routine, d) for d in (today, today + 1))):
        return SLEEP
    for day in (today - 1, today):
        shift = shift_window(routine, day, short)
        if shift and shift[0] <= t < shift[1]:
            half = MECHANICS["WORK"]["lunch"] / 2
            return LUNCH if abs(t - sum(shift) / 2) < half else WORK
    return FREE


def paid_minutes(routine: Routine, short: bool = False) -> float:
    """Сколько минут в полной смене без обеда."""
    start, end = shift_window(routine, 0, short) or (0.0, 0.0)
    return max(0.0, end - start - MECHANICS["WORK"]["lunch"])


def next_wake(routine: Routine, t: float) -> float:
    return min(end for end in (sleep_window(routine, _day(t) + i)[1] for i in range(3)) if end > t)


def next_bed(routine: Routine, t: float) -> float:
    return min(start for start in (sleep_window(routine, _day(t) + i)[0] for i in range(3)) if start > t)


def last_bed(routine: Routine, t: float) -> float:
    return max(start for start in (sleep_window(routine, _day(t) + i)[0] for i in range(-1, 2)) if start <= t)


def day_left(routine: Optional[Routine], t: float) -> float:
    """Какая доля бодрствования ещё впереди (0..1)."""
    if routine is None:
        return 1.0 - min(t % DAY, 960.0) / 960.0  # без режима день длится с 08:00 до полуночи
    if activity(routine, t) == SLEEP:
        return 0.0
    bed = next_bed(routine, t)
    woke = max(end for end in (sleep_window(routine, _day(t) + i)[1] for i in range(-1, 1)) if end <= t)
    return (bed - t) / (bed - woke)


def clock_hour(t: float) -> int:
    return int((t + START) % DAY // 60)


def shops_open(t: float) -> bool:
    return MECHANICS["SHOPS"]["open"] <= clock_hour(t) < MECHANICS["SHOPS"]["close"]


def eagerness(profession: str, routine: Routine, t: float, short: bool = False) -> float:
    """Насколько в эту минуту тянет заняться чем-то в ленте или в городе."""
    doing = activity(routine, t, short)
    if doing == SLEEP:
        return 0.0
    work = MECHANICS["WORK"]
    factor = {WORK: 1.0 if profession in work["online"] else work["posting"], LUNCH: work["lunch_posting"]}
    return MECHANICS["RHYTHM"]["hours"][clock_hour(t)] * factor.get(doing, 1.0)


def first_action(routine: Routine, t: float) -> float:
    """Когда человек возьмётся за первое дело после ближайшего подъёма."""
    return next_wake(routine, t) + random.uniform(20.0, 150.0)


def next_action(profession: str, routine: Routine, t: float, actions_left: float, pause: float,
                short: bool = False) -> float:
    """
    Когда человек займётся следующим делом.

    Дела распределяются до отбоя пропорционально тяге: вечером гуще, на смене реже.
    Что не влезло, переносится на время после подъёма.
    """
    bed = next_bed(routine, t)
    moments = []
    moment = t + pause
    while moment < bed:
        moments.append((moment, eagerness(profession, routine, moment, short)))
        moment += STEP
    goal = sum(w for _, w in moments) / max(actions_left, 1.0) * random.uniform(0.5, 1.5)
    for moment, weight in moments:
        goal -= weight
        if goal <= 0:
            return moment + random.uniform(0.0, STEP)
    return first_action(routine, t)
