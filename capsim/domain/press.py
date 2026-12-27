"""
Журналист: на смене выбирает, о чём город ещё не знает подробностей, и пишет репортаж.

Поводы: новости города, обманы за сутки и торговля. Цифры в репортаже настоящие, их считает
сама симуляция. Слова и числа лежат в config/press.yaml.
"""

import random
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Set, Tuple
from uuid import UUID

import yaml

from . import schedule
from .events import BaseEvent, EventPriority
from .market import START_HOUR
from .politics import SpeechEvent

if TYPE_CHECKING:
    from ..engine.simulation_engine import SimulationEngine
    from .person import Person
    from .trend import Trend

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "press.yaml"
PRESS: Dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
REPORTS: Dict[str, Dict[str, Any]] = PRESS["REPORTS"]
JOURNALIST = "Journalist"
REPORT = "report"
DAY = 24 * 60.0


class Lead(NamedTuple):
    """Повод для репортажа."""

    story: str
    news: Optional["Trend"] = None  # новость города, с которой всё началось


class Press:
    """Что уже описано и что стоит описать."""

    def __init__(self) -> None:
        self.victims: List[Tuple[float, float]] = []  # когда и сколько отдал обманутый
        self.covered: Set[UUID] = set()  # новости, о которых репортаж уже есть
        self.last: Dict[str, float] = {}  # повод -> когда о нём писали
        self.wrote: Dict[UUID, List[float]] = {}  # журналист -> когда он писал

    def cheated(self, now: float) -> List[float]:
        """Сколько отдал каждый, кого обманули за сутки."""
        self.victims = [v for v in self.victims if v[0] > now - DAY]
        return [loss for _, loss in self.victims]

    def free(self, person: "Person", now: float) -> bool:
        """Успеет ли журналист сделать ещё один репортаж сегодня."""
        recent = [t for t in self.wrote.get(person.id, ()) if t > now - DAY]
        return len(recent) < PRESS["a_day"] and all(now - t >= PRESS["gap"] for t in recent)

    def lead(self, engine: "SimulationEngine", now: float) -> Optional[Lead]:
        """Лучший повод: свежая новость города, потом обманы, торговля и погода."""
        news = [t for t in engine.active_trends.values()
                if t.originator_id is None and t.story in REPORTS and t.trend_id not in self.covered
                and t.posted_at is not None and now - PRESS["fresh"] <= t.posted_at <= now]
        weather = {t.trend_id for t in news if REPORTS[t.story].get("weather")}
        latest = max((t for t in news if t.trend_id not in weather), key=lambda t: t.posted_at, default=None)
        if latest:
            return Lead(latest.story, latest)
        if len(self.cheated(now)) >= PRESS["fraud_from"] and self._not_today("fraud", now):
            return Lead("fraud")
        afternoon = (now + START_HOUR * 60) % DAY >= PRESS["sales_hour"] * 60
        if afternoon and engine.market.sales_today() >= PRESS["sales_from"] and self._not_today("market", now):
            return Lead("market")
        latest = max(news, key=lambda t: t.posted_at, default=None)
        return Lead(latest.story, latest) if latest else None

    def _not_today(self, story: str, now: float) -> bool:
        return now - self.last.get(story, -DAY) >= DAY

    def take(self, author: "Person", lead: Lead, now: float) -> None:
        self.wrote.setdefault(author.id, []).append(now)
        self.last[lead.story] = now
        if lead.news:
            self.covered.add(lead.news.trend_id)

    @staticmethod
    def heard(reader: "Person", trend: "Trend") -> None:
        """Прочитав, как обманывают соседей, человек становится осторожнее."""
        if trend.purpose == REPORT and trend.story == "fraud":
            reader.wary = min(1.0, reader.wary + PRESS["warns"] * (1 - reader.wary))


def facts(engine: "SimulationEngine", now: float, news: Optional["Trend"] = None) -> Dict[str, str]:
    """Настоящие числа для репортажа."""
    people, lost = engine.agents, engine.press.cheated(now)
    count = lambda test: str(sum(map(test, people)))
    coins = lambda amount: f"{amount:.1f}".replace(".", ",")
    best = engine.market.best_today()
    return {
        "people": str(len(people)),
        "read": str(news.total_interactions if news else 0),
        "tired": count(lambda p: p.energy_level < 2),
        "gloomy": count(lambda p: p.feed_mood < -0.15),
        "poor": count(lambda p: p.financial_capability < 1),
        "trust": count(lambda p: p.trust >= 0),
        "treasury": coins(engine.hall.treasury),
        "victims": str(len(lost)),
        "lost": coins(sum(lost)),
        "sales": str(engine.market.sales_today()),
        "shop": f"«{best.title}»" if best else "",
    }


class ReportEvent(SpeechEvent):
    """Репортаж: текст собирается в минуту выхода, чтобы числа были свежими."""

    def __init__(self, timestamp: float, author_id: UUID, lead: Lead):
        spec = REPORTS[lead.story]
        topic = lead.news.topic if lead.news else spec["topic"]
        sentiment = spec.get("tone") or lead.news.sentiment
        super().__init__(author_id, topic, timestamp, "", REPORT, sentiment)
        self.story, self.news = lead.story, lead.news
        self.because = lead.news.trend_id if lead.news else None
        self.boost = PRESS["boost"]

    def process(self, engine: "SimulationEngine") -> None:
        self.speech = random.choice(REPORTS[self.story]["texts"]).format(**facts(engine, self.timestamp, self.news))
        super().process(engine)
        if self.created_trend:
            self.created_trend.story = self.story


class NewsroomEvent(BaseEvent):
    """Начало часа: свободные журналисты разбирают поводы."""

    def __init__(self, timestamp: float):
        super().__init__(EventPriority.SYSTEM, timestamp)

    def process(self, engine: "SimulationEngine") -> None:
        now, press = self.timestamp, engine.press
        staff = [p for p in engine.agents if p.profession == JOURNALIST and press.free(p, now)
                 and p.doing(now, engine.short_day()) == schedule.WORK]
        random.shuffle(staff)
        for author in staff:
            lead = press.lead(engine, now)
            if not lead:
                break
            report = ReportEvent(now + random.uniform(*PRESS["work"]), author.id, lead)
            if engine.should_schedule_future_event(report.timestamp):
                press.take(author, lead, now)
                engine.add_event(report, report.priority, report.timestamp)
        following = NewsroomEvent(now + 60)
        if engine.should_schedule_future_event(following.timestamp):
            engine.add_event(following, following.priority, following.timestamp)
