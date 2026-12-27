"""
Лента: кому алгоритм покажет пост и кто потратит на него внимание.

Охват решает, скольким людям пост покажут, алгоритм выбирает, кому именно,
а прочитает ли его человек, зависит от интереса, знакомства с автором
и того, осталось ли у него свободное время. Числа лежат в config/mechanics.yaml, раздел FEED.
"""

import math
import random
from typing import TYPE_CHECKING, Iterable, List

from ..common.mechanics import MECHANICS
from ..common.topic_mapping import topic_to_interest_category
from .schedule import WORK, day_left
from .trend import CoverageLevel, Trend

if TYPE_CHECKING:
    from .person import Person

CANDIDATES = 300  # в большом мире знакомых ищут среди случайной части жителей


def form_circles(agents: List["Person"]) -> None:
    """Знакомит людей: чаще с похожими интересами, иногда с совсем другими. Знакомство взаимно."""
    # Каждый выбирает половину круга, вторая половина выбирает его сама
    picks = MECHANICS["FEED"]["circle"] // 2
    newcomers = [agent for agent in agents if not agent.circle]
    for person in newcomers:
        others = [a for a in random.sample(agents, min(len(agents), CANDIDATES)) if a is not person]
        closeness = [1.0 / (1.0 + _distance(person, other)) ** 2 for other in others]
        for friend in _pick(others, closeness, picks):
            person.follow(friend.id)
            friend.follow(person.id)


def _distance(one: "Person", other: "Person") -> float:
    names = one.interests.keys() | other.interests.keys()
    return math.sqrt(sum((one.interests.get(n, 2.5) - other.interests.get(n, 2.5)) ** 2 for n in names))


def _pick(items: list, weights: List[float], count: int) -> list:
    """Случайный выбор без повторов: чем больше вес, тем вероятнее."""
    lots = sorted(zip(items, weights), key=lambda pair: random.random() ** (1.0 / max(pair[1], 1e-6)), reverse=True)
    return [item for item, _ in lots[:count]]


def relevance(reader: "Person", trend: Trend) -> float:
    """Насколько пост интересен человеку: своя тема и знакомый автор."""
    spec = MECHANICS["FEED"]
    try:
        interest = reader.interests.get(topic_to_interest_category(trend.topic), 0.0)
    except KeyError:
        interest = 0.0
    score = (max(interest, 0.0) / 5.0) ** spec["interest_power"]
    return score * spec["circle_boost"] if trend.originator_id in reader.circle else score


def show(agents: List["Person"], trend: Trend) -> List["Person"]:
    """Кому алгоритм показывает пост."""
    others = [a for a in agents if a.id != trend.originator_id]
    if trend.coverage_level == CoverageLevel.HIGH.value:
        return others
    # Ответ всегда доходит до того, кому он написан
    addressee = [a for a in others if a.id == trend.answers_to]
    others = [a for a in others if a.id != trend.answers_to]
    if trend.coverage_level == CoverageLevel.LOW.value:
        return addressee + [a for a in others if trend.originator_id in a.circle]
    size = int(len(agents) * trend.get_coverage_factor())
    return addressee + _pick(others, [relevance(a, trend) for a in others], size)


def leisure(reader: "Person", timestamp: float) -> float:
    """
    Доля внимания, которую человек готов отдать ленте (0..1).

    Пока свободного времени хватает до отбоя, она равна 1; у того, кто уже истратил
    больше положенного к этому часу, она падает до нуля.
    """
    due = float(reader.day_time or 0.0) * max(0.1, day_left(reader.routine, timestamp))
    return min(1.0, float(reader.time_budget) / due) if due else 0.0


def reading_cost(reader: "Person", trend: Trend) -> float:
    """Сколько свободного времени забирает пост. Тревожный не отпускает дольше, если читателя не успокоил наставник."""
    spec = MECHANICS["FEED"]
    worry = spec["worry"] * (1 - reader.calm) if trend.sentiment == "Negative" else 0.0
    return spec["read_cost"] + worry


def notices(reader: "Person", trend: Trend, timestamp: float) -> bool:
    """Остановится ли человек на посте или пролистает его."""
    spec = MECHANICS["FEED"]
    if reader.time_budget < spec["read_cost"]:
        return False
    if trend.originator_id is None or trend.answers_to == reader.id:
        return True  # новость города и ответ себе не пропускают
    appeal = spec["appeal"] * (0.5 + trend.calculate_current_virality() / 5.0)
    if reader.doing(timestamp) == WORK and reader.profession not in MECHANICS["WORK"]["online"]:
        appeal *= MECHANICS["WORK"]["posting"]
    return random.random() < relevance(reader, trend) * appeal * leisure(reader, timestamp)


def missed(reader: "Person", trends: Iterable[Trend], since: float) -> List[Trend]:
    """Что из опубликованного с этого времени человек увидит, когда проснётся: новости города и самое близкое."""
    fresh = [
        t for t in trends
        if t.posted_at is not None and t.posted_at >= since and t.originator_id != reader.id
        and str(t.trend_id) not in reader.exposure_history
        and (t.coverage_level != CoverageLevel.LOW.value or t.originator_id in reader.circle)
    ]
    news = [t for t in fresh if t.originator_id is None]
    posts = [t for t in fresh if t.originator_id is not None]
    room = max(0, int(MECHANICS["SLEEP"]["catch_up"]) - len(news))
    return news + _pick(posts, [relevance(reader, t) for t in posts], room)
