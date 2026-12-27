"""
Политика: казна, мэр, выборы, петиции и отставки.

Законы принимает город. Раз в день мэр смотрит на ленту и казну и решает, что нужно
людям. Если он не слышит, жители собирают подписи и голосуют сами, а если ему совсем
не верят, отправляют в отставку. Числа лежат в config/politics.yaml.
"""

import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING

import yaml

from ..common.mechanics import MECHANICS
from .trend import side
from .events import BaseEvent, EventPriority, PublishPostAction
from .world_events import CATALOG, CityNewsEvent, Condition, LawEvent

if TYPE_CHECKING:
    from uuid import UUID

    from ..engine.simulation_engine import SimulationEngine
    from .person import Person
    from .trend import Trend

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "politics.yaml"
POLITICS: Dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
CAMPS: Dict[str, Any] = POLITICS["CAMPS"]

DAY = 1440.0
START_HOUR = 8  # в этот час начинается симуляция
BROKE = 0.5  # с меньшими деньгами человек считается бедным


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def full_name(person: "Person") -> str:
    return f"{person.first_name} {person.last_name}"


def next_time(now: float, hour: float) -> float:
    """Ближайший момент после now, когда на часах будет hour."""
    minute = (hour - START_HOUR) * 60 % DAY
    return minute + math.floor((now - minute) / DAY + 1) * DAY


# --- взгляды ---------------------------------------------------------------

def views(person: "Person") -> Dict[str, float]:
    """
    Насколько человеку близка каждая партия, в сумме 1.

    Взгляды идут за жизнью: обедневший хочет помощи, обманутый порядка, успешный свободы.
    """
    wealth = _clamp(person.comfort / 4.0)
    fear = _clamp(-person.feed_mood)
    interest = lambda name: person.interests.get(name, 2.5) / 5.0
    raw = {
        "care": 0.21 + 0.7 * (1 - wealth) ** 2 + 0.35 * interest("Wellbeing"),
        "growth": 0.05 + 0.45 * wealth + 0.35 * interest("Economics"),
        "order": 0.25 + 0.5 * fear + 0.4 * interest("Society") + 0.6 * person.cheated,
    }
    for code, camp in CAMPS.items():
        if person.profession in camp["professions"]:
            raw[code] += 0.25
    whole = sum(raw.values())
    return {code: value / whole for code, value in raw.items()}


def main_camp(person: "Person") -> str:
    mine = views(person)
    return max(mine, key=mine.get)


def likes(person: "Person", law: str) -> float:
    """Насколько закон человеку по душе: больше 0 за, меньше 0 против."""
    return sum(share * CAMPS[code]["laws"][law] for code, share in views(person).items()) - 1.0


def indifference(person: "Person") -> Optional[str]:
    """Почему человек никогда не голосует, или None. Решено раз и навсегда, поэтому нигде не хранится."""
    spec, luck = POLITICS["APOLITICAL"], random.Random(f"apolitical|{person.id}")
    if person.profession in spec["except"] or luck.random() >= spec["share"]:
        return None
    return luck.choice(spec["reasons"])


# --- состояние -------------------------------------------------------------

@dataclass
class Mayor:
    id: "UUID"
    camp: str
    since: float
    stolen: float = 0.0
    terms: int = 1


@dataclass
class Campaign:
    candidates: Dict["UUID", str]  # кто и от какой партии
    vote_at: float


@dataclass
class Petition:
    law: str
    author: "UUID"
    vote_at: float
    signed: set = field(default_factory=set)
    why: str = ""


class CityHall:
    """Мэрия: казна, мэр и всё, что вокруг власти происходит."""

    def __init__(self) -> None:
        self.treasury = 0.0
        self.mayor: Optional[Mayor] = None
        self.campaign: Optional[Campaign] = None
        self.petition: Optional[Petition] = None
        self.opposition: Optional["UUID"] = None
        self.next_election: Optional[float] = None
        self.elected_at: Optional[float] = None
        self.victims_today = 0
        self.law_ended: Dict[str, float] = {}  # когда закон кончится или кончился
        self.changed = True  # есть ли о чём рассказать журналу
        self.last_vote: Optional[Dict[str, Any]] = None

    def open(self, engine: "SimulationEngine") -> None:
        """Начало мира: деньги в казне и первые даты в календаре."""
        self.treasury = POLITICS["TREASURY"]["start"] * len(engine.agents)
        if len(engine.agents) < 2:
            return
        _plan(engine, CampaignEvent(next_time(0.0, POLITICS["ELECTION"]["campaign"])))
        _plan(engine, CouncilEvent(next_time(0.0, POLITICS["COUNCIL"]["hour"])))

    # --- казна

    def tax_rate(self, engine: "SimulationEngine") -> float:
        spec = POLITICS["TREASURY"]
        return _clamp(spec["income_tax"] + sum(c.tax for c in engine.active_conditions()), 0.0, spec["max_tax"])

    def spend(self, amount: float) -> float:
        """Берёт из казны сколько есть, но не больше, чем просят."""
        paid = _clamp(amount, 0.0, max(0.0, self.treasury))
        self.treasury -= paid
        return paid

    # --- доверие

    def is_mayor(self, person_id: Any) -> bool:
        return bool(self.mayor and self.mayor.id == person_id)

    def shake_trust(self, engine: "SimulationEngine", delta: float) -> None:
        for person in engine.agents:
            person.trust = _clamp(person.trust + delta, -1.0, 1.0)

    def judge_law(self, law: str, engine: "SimulationEngine") -> None:
        """Любой закон записывают на счёт мэра."""
        self.changed = True
        self.law_ended[law] = engine.conditions[f"law-{law}"].until
        if not self.mayor:
            return
        for person in engine.agents:
            person.trust = _clamp(person.trust + POLITICS["TRUST"]["law"] * likes(person, law), -1.0, 1.0)

    def approval(self, engine: "SimulationEngine") -> float:
        """Какая доля жителей доверяет мэру."""
        return sum(p.trust >= 0 for p in engine.agents) / max(1, len(engine.agents))

    def heard(self, reader: "Person", trend: "Trend") -> None:
        """Человек прочитал пост политика."""
        author = trend.originator_id
        self.changed |= bool(trend.purpose and trend.purpose not in ("ad", "scam", "report"))
        if trend.purpose == "critic" and self.mayor:
            weight = views(reader)[self.camp_of(author) or main_camp(reader)] * 2
            reader.trust = _clamp(reader.trust - POLITICS["TRUST"]["critic"] * weight, -1.0, 1.0)
        elif trend.purpose == "petition" and self.petition and self.petition.author == author:
            if not self.abstains(reader) and likes(reader, self.petition.law) > 0 and random.random() < POLITICS["PETITION"]["sign"]:
                self.petition.signed.add(reader.id)
        elif self.campaign and author in self.campaign.candidates:
            gain = 0.3 if trend.purpose == "campaign" else 0.05
            gain *= views(reader)[self.campaign.candidates[author]] * 2
            reader.sympathy[author] = min(1.0, reader.sympathy.get(author, 0.0) + gain)

    def camp_of(self, person_id: Any) -> Optional[str]:
        if self.is_mayor(person_id):
            return self.mayor.camp
        if self.campaign and person_id in self.campaign.candidates:
            return self.campaign.candidates[person_id]
        if self.last_vote and self.last_vote["camps"].get(person_id):
            return self.last_vote["camps"][person_id]
        return None

    # --- голосование

    def abstains(self, person: "Person") -> Optional[str]:
        """Почему человек не голосует. Тот, кто сам пошёл во власть, голосует всегда."""
        return None if self.camp_of(person.id) else indifference(person)

    def appeal(self, voter: "Person", candidate: "Person", camp: str) -> float:
        """Насколько избирателю нравится кандидат."""
        spec = POLITICS["ELECTION"]["weights"]
        score = spec["views"] * views(voter)[camp]
        score += spec["sympathy"] * voter.sympathy.get(candidate.id, 0.0)
        score += spec["acquaintance"] * (candidate.id in voter.circle)
        score += spec["fame"] * float(candidate.social_status) / 5.0
        if self.is_mayor(candidate.id):
            score += spec["record"] * voter.trust - spec["fatigue"] * self.mayor.terms
        return score

    def choice(self, voter: "Person", engine: "SimulationEngine", luck: float = 0.0) -> Optional["UUID"]:
        """За кого человек отдаст голос."""
        candidates = self.campaign.candidates
        if voter.id in candidates:
            return voter.id
        scores = {
            who: self.appeal(voter, engine.find_agent(who), camp) + luck * random.gauss(0.0, 1.0)
            for who, camp in candidates.items()
        }
        return max(scores, key=scores.get)

    def poll(self, engine: "SimulationEngine") -> Dict["UUID", float]:
        """Кто за кого проголосовал бы прямо сейчас."""
        votes = [self.choice(p, engine) for p in engine.agents if not self.abstains(p)]
        return {who: votes.count(who) / len(votes) for who in self.campaign.candidates}

    # --- для журнала и страницы

    def describe(self, engine: "SimulationEngine") -> Dict[str, Any]:
        people = max(1, len(engine.agents))
        mood = [main_camp(p) for p in engine.agents]
        state: Dict[str, Any] = {
            "treasury": round(self.treasury, 1),
            "per_head": round(self.treasury / people, 2),
            "tax": round(self.tax_rate(engine), 2),
            "camps": {code: round(mood.count(code) / people, 2) for code in CAMPS},
            "mayor": None, "campaign": None, "petition": None,
            "opposition": str(self.opposition) if self.opposition else None,
            "next_election": self.next_election,
        }
        if self.mayor:
            state["mayor"] = {"id": str(self.mayor.id), "camp": self.mayor.camp, "since": self.mayor.since,
                              "approval": round(self.approval(engine), 2)}
        if self.campaign:
            poll = self.poll(engine)
            state["campaign"] = {"vote_at": self.campaign.vote_at, "candidates": [
                {"id": str(who), "camp": camp, "poll": round(poll[who], 2)}
                for who, camp in self.campaign.candidates.items()]}
        if self.petition:
            state["petition"] = {
                "law": self.petition.law, "title": CATALOG["LAWS"][self.petition.law]["title"],
                "why": self.petition.why,
                "author": str(self.petition.author), "signed": len(self.petition.signed),
                "need": signatures_needed(engine), "vote_at": self.petition.vote_at,
            }
        return state


def signatures_needed(engine: "SimulationEngine") -> int:
    return max(1, math.ceil(POLITICS["PETITION"]["need"] * len(engine.agents)))


def _plan(engine: "SimulationEngine", event: BaseEvent) -> None:
    if engine.should_schedule_future_event(event.timestamp):
        engine.add_event(event, event.priority, event.timestamp)


# --- чего хочет город ------------------------------------------------------

def signals(engine: "SimulationEngine") -> Dict[str, float]:
    """Что мэрия видит в городе: лента за сутки, кошельки, усталость и казна. Доли от 0 до 1."""
    now, people = engine.current_time, max(1, len(engine.agents))
    fresh = [t for t in engine.active_trends.values()
             if t.originator_id and not t.purpose and t.posted_at is not None and now - t.posted_at < DAY]
    worried = [t.topic.upper() for t in fresh if side(t.sentiment) == "Negative"]
    worry = lambda topic: worried.count(topic) / max(1, len(fresh))
    return {
        "poor": sum(float(p.financial_capability) < BROKE for p in engine.agents) / people,
        "tired": _clamp(1.0 - sum(float(p.energy_level) for p in engine.agents) / people / 2.5),
        "rich": engine.hall.treasury / people,
        "money_worry": worry("ECONOMIC"),
        "health_worry": worry("HEALTH"),
        "worry": len(worried) / max(1, len(fresh)),
        "victims": engine.hall.victims_today,
        "cheated": engine.hall.victims_today / people,
        "tempted": sum(p.desire for p in engine.agents) / people,
    }


def reason(law: str, seen: Dict[str, float]) -> str:
    """Почему городу понадобился закон, словами и числами."""
    share = lambda name: f"{round(100 * seen[name])}%"
    purse = f"в казне {seen['rich']:.1f} на жителя".replace(".", ",")
    return {
        "payout": f"без денег {share('poor')} жителей, тревожных постов об экономике {share('money_worry')}, {purse}",
        "tax": f"{purse}, этого мало",
        "tax_break": f"{purse}, этого с запасом",
        "raise": f"тревожных постов об экономике {share('money_worry')}, {purse}",
        "short_day": f"тревожных постов о здоровье {share('health_worry')}, усталость {share('tired')}",
        "patrol": f"мошенники за сутки обманули жителей: {round(seen['victims'])}",
        "ad_ban": f"реклама слишком разожгла желание покупать: в среднем {share('tempted')}",
        "quiet": f"тревожных постов в ленте {share('worry')}",
    }[law]


def needs(engine: "SimulationEngine", seen: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    """Насколько городу сейчас нужен каждый закон. Недоступные и недавние сюда не попадают."""
    now, seen = engine.current_time, seen or signals(engine)
    rich = seen["rich"]
    want = {
        "payout": 2.0 * seen["poor"] + 1.5 * seen["money_worry"] + 0.4 * (rich - 0.9) if rich >= 0.9 else 0.0,
        "tax": 2.5 * (0.6 - rich),
        "tax_break": 1.0 * (rich - 0.9),
        "raise": 4.5 * seen["money_worry"] if rich >= 1.2 else 0.0,
        "short_day": 8.0 * seen["health_worry"] + seen["tired"],
        "patrol": 3.5 * seen["cheated"] if rich >= 0.3 else 0.0,
        "ad_ban": 8.0 * (seen["tempted"] - 0.15),  # столько манит и обычный рынок
        "quiet": 4.0 * (seen["worry"] - 0.35),
    }
    pause = POLITICS["COUNCIL"]["pause_hours"] * 60
    ended = engine.hall.law_ended
    busy = {law for law in want if law in ended and now < ended[law] + pause}
    # Налог и каникулы отменяют друг друга
    if {"tax", "tax_break"} & {c.code for c in engine.active_conditions()}:
        busy |= {"tax", "tax_break"}
    return {law: max(0.0, score) for law, score in want.items() if law not in busy}


def agenda(engine: "SimulationEngine") -> List[Dict[str, Any]]:
    """Чего город просит прямо сейчас: насколько каждый закон близок к подписи (1 значит, что пора)."""
    seen, mayor = signals(engine), engine.hall.mayor
    taste = CAMPS[mayor.camp]["laws"] if mayor else {}
    ranked = [(score * taste.get(law, 1.0) / POLITICS["COUNCIL"]["threshold"], law)
              for law, score in needs(engine, seen).items()]
    return [{"law": law, "title": CATALOG["LAWS"][law]["title"], "level": round(level, 2), "why": reason(law, seen)}
            for level, law in sorted(ranked, reverse=True)]


# --- события ---------------------------------------------------------------

class HallNewsEvent(CityNewsEvent):
    """Новость о власти. Сама по себе на мир не действует."""

    kind = "politics"
    title = "Политика"
    code = "politics"

    def __init__(self, timestamp: float, text: str = "", topic: str = "ECONOMIC", sentiment: str = "Positive"):
        super().__init__(timestamp, text, topic, sentiment)

    def condition(self) -> Condition:
        return Condition(slot=f"politics-{self.event_id}", kind=self.kind, code=self.code, title=self.title,
                         until=self.timestamp)

    def _publish(self, engine: "SimulationEngine") -> None:
        engine.hall.changed = True
        super()._publish(engine)


class DirtyCityEvent(HallNewsEvent):
    """В казне нет денег даже на уборку."""

    title = "Город не убирают"
    code = "dirty"

    def __init__(self, timestamp: float):
        super().__init__(timestamp, "Казна пуста. Мусор не вывозят, фонари гаснут один за другим.", "HEALTH", "Negative")

    def condition(self) -> Condition:
        return Condition(slot="politics-dirty", kind=self.kind, code=self.code, title=self.title,
                         until=self.timestamp + DAY, recovery=0.9, mood={"HEALTH": -0.2, "ECONOMIC": -0.1})

    def process(self, engine: "SimulationEngine") -> None:
        super().process(engine)
        engine.hall.shake_trust(engine, POLITICS["TRUST"]["dirty_city"])


class CampaignEvent(HallNewsEvent):
    """Объявлены кандидаты."""

    title = "Выборы"
    code = "campaign"

    def process(self, engine: "SimulationEngine") -> None:
        hall, spec = engine.hall, POLITICS["ELECTION"]
        chosen = pick_candidates(engine)
        vote_at = next_time(self.timestamp, spec["vote"])
        hall.campaign, hall.next_election = Campaign(chosen, vote_at), vote_at
        for person in engine.agents:
            person.sympathy = {}

        listed = ", ".join(f"{full_name(engine.find_agent(who))} («{CAMPS[camp]['title']}»)" for who, camp in chosen.items())
        self.text = f"Город выбирает мэра. Кандидаты: {listed}. Голосуем сегодня до {spec['vote']}:00."
        super().process(engine)

        for who, camp in chosen.items():
            words = random.sample(CAMPS[camp]["speeches"], min(spec["speeches"], len(CAMPS[camp]["speeches"])))
            step = (vote_at - self.timestamp - 60) / len(words)
            for number, text in enumerate(words):
                when = self.timestamp + 20 + step * (number + random.random() * 0.8)
                _plan(engine, SpeechEvent(who, CAMPS[camp]["topic"], when, text, "campaign", "Positive"))
        _plan(engine, ElectionEvent(vote_at))


def pick_candidates(engine: "SimulationEngine") -> Dict["UUID", str]:
    """Самые заметные и честолюбивые, по возможности от разных партий. Мэр идёт на новый срок сам."""
    followers: Dict[Any, int] = {}
    for person in engine.agents:
        for author in person.circle:
            followers[author] = followers.get(author, 0) + 1
    room = MECHANICS["FEED"]["circle_max"]

    def drive(person: "Person") -> float:
        return (POLITICS["AMBITION"].get(person.profession, 0.0) + float(person.social_status) / 5.0
                + followers.get(person.id, 0) / room + random.uniform(0.0, 0.5))

    # Уснувший до самого вечера не сможет ни выступить, ни победить
    awake = [p for p in engine.agents if p.awake(engine.current_time)] or engine.agents
    awake = [p for p in awake if not engine.hall.abstains(p)] or awake
    ranked = sorted(awake, key=drive, reverse=True)
    chosen: Dict["UUID", str] = {}
    mayor = engine.hall.mayor
    if mayor:
        chosen[mayor.id] = mayor.camp
    size = min(POLITICS["ELECTION"]["candidates"], len(engine.agents))
    for distinct in (True, False):
        for person in ranked:
            if len(chosen) >= size:
                return chosen
            camp = main_camp(person)
            if person.id not in chosen and not (distinct and camp in chosen.values()):
                chosen[person.id] = camp
    return chosen


class ElectionEvent(HallNewsEvent):
    """Подсчёт голосов."""

    title = "Выборы"
    code = "elected"

    def process(self, engine: "SimulationEngine") -> None:
        hall, spec = engine.hall, POLITICS["ELECTION"]
        if not hall.campaign:
            return
        votes = {p.id: hall.choice(p, engine, spec["weights"]["luck"]) for p in engine.agents
                 if p.id in hall.campaign.candidates
                 or not hall.abstains(p) and random.random() < spec["turnout"]}
        count = {who: list(votes.values()).count(who) for who in hall.campaign.candidates}
        # При равенстве решает жребий
        order = sorted(count, key=lambda who: (count[who], random.random()), reverse=True)
        winner = order[0]
        again = hall.is_mayor(winner)
        hall.last_vote = {"count": count, "camps": dict(hall.campaign.candidates)}
        if again:
            hall.mayor.terms += 1
        else:
            hall.mayor = Mayor(winner, hall.campaign.candidates[winner], self.timestamp)
        for person in engine.agents:
            voted = votes.get(person.id)
            bonus = 0.0 if voted is None else POLITICS["TRUST"]["voted_for" if voted == winner else "voted_against"]
            person.trust = _clamp((person.trust if again else 0.0) + bonus, -1.0, 1.0)
        hall.opposition = order[1] if len(order) > 1 else None
        hall.campaign = None

        name, share = full_name(engine.find_agent(winner)), round(100 * count[winner] / len(votes))
        self.text = (f"Голоса подсчитаны. {name} остаётся мэром: {share}% голосов." if again
                     else f"Голоса подсчитаны. Новый мэр: {name}, {share}% голосов. Партия «{CAMPS[hall.mayor.camp]['title']}».")
        if hall.opposition:
            self.text += f" На втором месте {full_name(engine.find_agent(hall.opposition))}."
        super().process(engine)

        hall.next_election = next_time(self.timestamp + (spec["term_days"] - 1) * DAY, spec["campaign"])
        hall.elected_at = self.timestamp
        _plan(engine, _TermEvent(hall.next_election, winner, self.timestamp))


class _TermEvent(BaseEvent):
    """Срок мэра вышел. Если его успели сменить, событие ничего не делает."""

    def __init__(self, timestamp: float, mayor: "UUID", elected_at: float):
        super().__init__(EventPriority.SYSTEM, timestamp)
        self.mayor, self.elected_at = mayor, elected_at

    def process(self, engine: "SimulationEngine") -> None:
        if engine.hall.is_mayor(self.mayor) and engine.hall.elected_at == self.elected_at and not engine.hall.campaign:
            _plan(engine, CampaignEvent(self.timestamp))


class SpeechEvent(PublishPostAction):
    """Пост политика: слова и тон известны заранее."""

    def __init__(self, agent_id: "UUID", topic: str, timestamp: float, speech: str, purpose: str, sentiment: str):
        super().__init__(agent_id, topic, timestamp)
        self.speech, self.purpose, self.sentiment = speech, purpose, sentiment

    def process(self, engine: "SimulationEngine") -> None:
        if side(self.sentiment) == "Negative" and any(c.only_positive for c in engine.active_conditions()):
            return  # критика под запретом
        author = engine.find_agent(self.agent_id)
        if author:
            author.last_post_ts = None  # ради речи обычный перерыв между постами не выдерживают
        super().process(engine)


class CouncilEvent(BaseEvent):
    """Полдень в мэрии: расходы, доверие, воровство, законы и петиции."""

    def __init__(self, timestamp: float):
        super().__init__(EventPriority.LAW, timestamp)

    def process(self, engine: "SimulationEngine") -> None:
        hall = engine.hall
        hall.changed = True
        upkeep = POLITICS["TREASURY"]["upkeep"] * len(engine.agents)
        if hall.spend(upkeep) < upkeep - 1e-6:
            _plan(engine, DirtyCityEvent(self.timestamp))
        if hall.mayor:
            self._weigh_trust(engine)
            self._steal(engine)
            if not self._recall(engine):
                self._govern(engine)
                self._oppose(engine)
        for person in engine.agents:
            person.cheated *= 0.8
        hall.victims_today = 0
        _plan(engine, CouncilEvent(self.timestamp + DAY))

    @staticmethod
    def _weigh_trust(engine: "SimulationEngine") -> None:
        spec = POLITICS["TRUST"]
        for person in engine.agents:
            usual = max(float(person.baseline_finance or 0.0), 0.5)
            money = _clamp((float(person.financial_capability) - usual) / usual + 0.15, -1.0, 1.0)
            drift = spec["mood"] * person.feed_mood + spec["money"] * money
            person.trust = _clamp(person.trust * spec["daily_memory"] + drift, -1.0, 1.0)

    def _steal(self, engine: "SimulationEngine") -> None:
        spec, hall = POLITICS["GREED"], engine.hall
        mayor = engine.find_agent(hall.mayor.id)
        if mayor.greed is None:
            mayor.greed = spec["professions"].get(
                mayor.profession, _clamp(random.gauss(spec["usual"], spec["spread"])))
        if mayor.greed >= spec["steals_from"]:
            hall.mayor.stolen += hall.spend(hall.treasury * spec["share"] * mayor.greed)
        if hall.mayor.stolen and random.random() < spec["exposed"]:
            _plan(engine, ScandalEvent(self.timestamp + random.uniform(60, 300), mayor.id))

    def _recall(self, engine: "SimulationEngine") -> bool:
        spec, hall = POLITICS["TRUST"], engine.hall
        angry = sum(p.trust < spec["recall_below"] for p in engine.agents)
        if hall.campaign or self.timestamp - hall.mayor.since < DAY / 2 or angry <= spec["recall_share"] * len(engine.agents):
            return False
        _plan(engine, ResignationEvent(self.timestamp))
        return True

    def _govern(self, engine: "SimulationEngine") -> None:
        hall, limit = engine.hall, POLITICS["COUNCIL"]["threshold"]
        seen = signals(engine)
        wanted = needs(engine, seen)
        taste = CAMPS[hall.mayor.camp]["laws"]
        law = max(wanted, key=lambda code: wanted[code] * taste[code], default=None)
        if law and wanted[law] * taste[law] >= limit:
            mayor = full_name(engine.find_agent(hall.mayor.id))
            _plan(engine, LawEvent(self.timestamp, law, signed=f"Подпись: мэр {mayor}.", why=reason(law, seen)))
            return
        # Мэр промолчал: если людям всё-таки нужен закон, они соберут подписи сами
        if not hall.petition and wanted:
            joy = {code: sum(likes(p, code) for p in engine.agents) / len(engine.agents) for code in wanted}
            law = max(wanted, key=lambda code: wanted[code] * (1 + joy[code]))
            if joy[law] > 0 and wanted[law] * (1 + joy[law]) >= POLITICS["PETITION"]["threshold"]:
                _plan(engine, PetitionEvent(self.timestamp + random.uniform(30, 90), law, reason(law, seen)))

    def _oppose(self, engine: "SimulationEngine") -> None:
        hall = engine.hall
        camp = hall.camp_of(hall.opposition) if hall.opposition else None
        if camp and not hall.campaign:
            _plan(engine, SpeechEvent(hall.opposition, CAMPS[camp]["topic"], self.timestamp + random.uniform(120, 540),
                                      random.choice(CAMPS[camp]["critic"]), "critic", "Angry"))


class PetitionEvent(SpeechEvent):
    """Кто-то из жителей начинает сбор подписей."""

    def __init__(self, timestamp: float, law: str, why: str = ""):
        title = CATALOG["LAWS"][law]["title"]
        super().__init__(None, CATALOG["LAWS"][law]["topic"], timestamp,
                         POLITICS["PETITION_TEXT"].format(law=f"«{title}»"), "petition", "Positive")
        self.law, self.why = law, why

    def process(self, engine: "SimulationEngine") -> None:
        hall = engine.hall
        fans = [p for p in engine.agents if likes(p, self.law) > 0 and p.awake(self.timestamp) and not hall.abstains(p)
                and not hall.is_mayor(p.id) and p.energy_level >= 0.3 and p.time_budget >= 0.5]
        if hall.petition or not fans:
            return
        author = max(fans, key=lambda p: float(p.social_status))
        self.agent_id = author.id
        super().process(engine)
        if self.created_trend:
            vote_at = next_time(self.timestamp, POLITICS["ELECTION"]["vote"])
            hall.changed = True
            hall.petition = Petition(self.law, author.id, vote_at, {author.id}, self.why)
            _plan(engine, ReferendumEvent(vote_at, self.law))


class ReferendumEvent(HallNewsEvent):
    """Вечером решают судьбу петиции: хватило ли подписей и что скажет город."""

    title = "Голосование"
    code = "referendum"

    def __init__(self, timestamp: float, law: str):
        super().__init__(timestamp, "", CATALOG["LAWS"][law]["topic"])
        self.law = law

    def process(self, engine: "SimulationEngine") -> None:
        hall, title = engine.hall, CATALOG["LAWS"][self.law]["title"]
        petition, hall.petition = hall.petition, None
        signed, need = len(petition.signed), signatures_needed(engine)
        if signed < need:
            self.sentiment = "Negative"
            self.text = f"Петиция «{title}» не набрала подписей: {signed} из {need}."
        else:
            votes = [likes(p, self.law) + random.gauss(0.0, 0.1) > 0 for p in engine.agents
                     if not hall.abstains(p) and random.random() < POLITICS["ELECTION"]["turnout"]]
            share = sum(votes) / max(1, len(votes))
            if share > 0.5:
                self.text = f"Город проголосовал за закон «{title}»: {round(100 * share)}% за. Мэрию не спросили."
                _plan(engine, LawEvent(self.timestamp + 1, self.law, signed="Так решили жители.", why=petition.why))
            else:
                self.sentiment = "Negative"
                self.text = f"Петицию «{title}» отклонили на голосовании: {round(100 * share)}% за."
        super().process(engine)


class ScandalEvent(HallNewsEvent):
    """Вскрылось, что мэр брал из казны."""

    title = "Скандал"
    code = "scandal"

    def __init__(self, timestamp: float, mayor: "UUID"):
        super().__init__(timestamp, "", "CONSPIRACY", "Angry")
        self.mayor = mayor

    def process(self, engine: "SimulationEngine") -> None:
        hall = engine.hall
        if not hall.is_mayor(self.mayor) or not hall.mayor.stolen:
            return
        person = engine.find_agent(self.mayor)
        back = hall.mayor.stolen * POLITICS["GREED"]["returned"]
        self.text = f"Скандал в мэрии. {full_name(person)} берёт деньги из казны. Часть вернули, вопросов стало больше."
        hall.treasury += back
        hall.mayor.stolen = 0.0
        person.apply_effects({"social_status": -1.0})
        hall.shake_trust(engine, POLITICS["TRUST"]["scandal"])
        super().process(engine)


class ResignationEvent(HallNewsEvent):
    """Жители отправляют мэра в отставку."""

    title = "Отставка"
    code = "resign"

    def __init__(self, timestamp: float):
        super().__init__(timestamp, "", "CONSPIRACY", "Negative")

    def process(self, engine: "SimulationEngine") -> None:
        hall = engine.hall
        if not hall.mayor:
            return
        self.text = f"Доверие кончилось. {full_name(engine.find_agent(hall.mayor.id))} покидает пост мэра. Новые выборы завтра."
        hall.mayor = hall.opposition = None
        hall.next_election = next_time(self.timestamp, POLITICS["ELECTION"]["campaign"])
        super().process(engine)
        _plan(engine, CampaignEvent(hall.next_election))
