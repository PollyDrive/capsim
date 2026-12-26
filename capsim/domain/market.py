"""
Рынок: кто что продаёт, кому достаются деньги покупателя и кто платит за рекламу.

Предприниматели и ремесленники держат лавки. Из каждой покупки часть уходит заводу за товар,
остальное ложится в кассу, а из неё платят продавцам, авторам рекламы и хозяину.
Местным лавкам мешает сетевой магазин: его выручка уходит из города. Числа в config/market.yaml.
"""

import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, TYPE_CHECKING

import yaml

from ..common.mechanics import MECHANICS
from .events import BaseEvent, EventPriority, PublishPostAction

if TYPE_CHECKING:
    from uuid import UUID

    from ..engine.simulation_engine import SimulationEngine
    from .person import Person

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "market.yaml"
MARKET: Dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))

DAY = 1440.0
START_HOUR = 8  # в этот час начинается симуляция
CHAIN = "chain"
FULL_PURSE = 5.0  # больше денег на руках человек не держит


class Wish(NamedTuple):
    """Чего человеку захотелось после рекламы."""

    shop: str
    item: str
    level: str
    trend_id: "UUID"


class Offer(NamedTuple):
    """Что и где человек решил купить."""

    good: Dict[str, Any]
    shop: "Shop"
    because: Optional["UUID"]  # реклама, которая его привела


@dataclass
class Shop:
    id: str
    title: str
    item: Optional[str]  # None: торгует всем
    owner: Optional["UUID"] = None
    price: float = 1.0
    till: float = 0.0
    staff: List["UUID"] = field(default_factory=list)
    sales_today: int = 0
    income_today: float = 0.0
    sales: int = 0
    income: float = 0.0
    ads: int = 0
    ads_cost: float = 0.0
    ads_sales: int = 0
    ads_income: float = 0.0
    debt: float = 0.0  # сколько зарплаты сегодня не хватило
    payroll: Dict["UUID", float] = field(default_factory=dict)  # кому сколько полагалось в прошлый раз

    def pay(self, amount: float) -> float:
        """Берёт из кассы сколько есть, но не больше, чем просят."""
        paid = min(max(0.0, amount), max(0.0, self.till))
        self.till -= paid
        return paid


def level_of(item: str) -> str:
    return next(level for level, goods in MECHANICS["GOODS"].items() if any(g["item"] == item for g in goods))


def _bonus(money: float, enough: float) -> float:
    """Во сколько раз щедрее платит тот, у кого много денег."""
    return 1 + MARKET["SHOPS"]["bonus"] * min(1.0, max(0.0, money) / enough) if enough else 1.0


class Market:
    def __init__(self) -> None:
        self.shops: Dict[str, Shop] = {CHAIN: Shop(CHAIN, MARKET["CHAIN"]["title"], None)}
        self.factory = 0.0
        self.workers = 0
        self._told: Dict[str, Any] = {}

    def open(self, engine: "SimulationEngine") -> None:
        """Начало мира: лавки достаются хозяевам, продавцы нанимаются, завод получает запас."""
        spec, items = MARKET["SHOPS"], list(MARKET["GOODS"])
        owners = [p for p in engine.agents if p.profession in spec["owners"]]
        for number, owner in enumerate(owners):
            item = items[number % len(items)]
            titles, turn = MARKET["GOODS"][item]["shops"], number // len(items)
            title = titles[turn % len(titles)] + (f" {turn // len(titles) + 1}" if turn >= len(titles) else "")
            shop = Shop(f"shop{number}", title, item, owner.id, round(random.uniform(*spec["prices"]), 2), spec["start"])
            self.shops[shop.id] = shop

        clerks = [p for p in engine.agents if p.profession in spec["staff"]]
        jobs = [s for s in self.shops.values() if s.owner] + [self.shops[CHAIN]]
        for number, clerk in enumerate(clerks):
            jobs[number % len(jobs)].staff.append(clerk.id)

        self.workers = sum(p.profession in MARKET["FACTORY"]["staff"] for p in engine.agents)
        self.factory = MARKET["FACTORY"]["start"] * self.workers
        opening = MarketDayEvent((MARKET["ADS"]["hours"][0] - START_HOUR) * 60 % DAY)
        if engine.should_schedule_future_event(opening.timestamp):
            engine.add_event(opening, opening.priority, opening.timestamp)

    # --- покупатели

    def _choose_shop(self, buyer: "Person", item: str, pull: float = 0.0, wished: Optional[str] = None) -> Shop:
        spec = MARKET["SHOPS"]
        shops = [s for s in self.shops.values() if s.item in (None, item)]
        weights = [
            (MARKET["CHAIN"]["appeal"] if shop.owner is None else shop.price ** -spec["thrift"])
            * (spec["loyalty"] if shop.owner in buyer.circle else 1.0)
            * (1 + pull if shop.id == wished else 1.0)
            for shop in shops
        ]
        return random.choices(shops, weights)[0]

    def offer(self, buyer: "Person", level: str) -> Offer:
        """Что человек выберет: реклама тянет к своему товару и в свою лавку."""
        goods, wish = MECHANICS["GOODS"][level], buyer.wish
        pull = MECHANICS["ADVERTISING"]["pull"] * buyer.desire if wish else 0.0
        good = random.choices(goods, [1 + pull if wish and g["item"] == wish.item else 1.0 for g in goods])[0]
        shop = self._choose_shop(buyer, good["item"], pull, wish.shop if wish else None)
        led = wish and wish.item == good["item"] and wish.shop == shop.id
        return Offer(good, shop, wish.trend_id if led else None)

    def sell(self, shop: Shop, paid: float, because: Optional["UUID"] = None, count: int = 1) -> None:
        """Деньги покупателя делятся между заводом и кассой."""
        supply = paid * MARKET["FACTORY"]["supply"]
        self.factory += supply
        shop.sales_today += count
        shop.sales += count
        shop.income_today += paid
        shop.income += paid
        if shop.owner:
            shop.till += paid - supply
        if because:
            shop.ads_sales += 1
            shop.ads_income += paid

    def feed(self, buyer: "Person", expenses: float) -> None:
        """Часть обязательных трат каждого утра достаётся лавкам: еда, аренда, мелочи."""
        for item, share in MARKET["BASKET"].items() if expenses > 0 else ():
            self.sell(self._choose_shop(buyer, item), expenses * share, count=0)

    # --- итоги дня

    def sales_today(self) -> int:
        return sum(shop.sales_today for shop in self.shops.values())

    def best_today(self) -> Optional[Shop]:
        """Лавка, где сегодня покупали чаще всего."""
        best = max(self.shops.values(), key=lambda shop: shop.sales_today)
        return best if best.sales_today else None

    # --- зарплаты

    def employer(self, person: "Person") -> Optional[Shop]:
        return next((s for s in self.shops.values() if person.id in s.staff), None)

    def shop_of(self, person: "Person") -> Optional[Shop]:
        return next((s for s in self.shops.values() if s.owner == person.id), None)

    def profit(self, owner: "Person", shop: Shop, tax: float) -> float:
        """Сколько хозяин забирает из кассы: не последнее и не больше, чем поместится в кошелёк."""
        spec = MARKET["SHOPS"]
        spare = max(0.0, shop.till - spec["reserve"] * sum(shop.payroll.values())) * spec["profit"]
        room = max(0.0, FULL_PURSE - float(owner.financial_capability)) / max(0.1, 1 - tax)
        return shop.pay(min(spare, room))

    def pay_clerk(self, clerk: "Person", shop: Shop, wage: float) -> float:
        """Продавец получает зарплату, а в богатой лавке и премию. Сетевой магазин платит чужими деньгами."""
        shop.payroll[clerk.id] = wage
        if not shop.owner:
            return wage
        enough = MARKET["SHOPS"]["bonus_from"] * sum(shop.payroll.values())
        paid = shop.pay(wage * _bonus(shop.till, enough))
        shop.debt += max(0.0, wage - paid)
        return paid

    def pay_worker(self, wage: float) -> float:
        paid = min(wage * _bonus(self.factory, MARKET["FACTORY"]["bonus_from"] * self.workers), max(0.0, self.factory))
        self.factory -= paid
        return paid

    # --- для журнала и страницы

    def news(self) -> Optional[Dict[str, Any]]:
        """Что изменилось на рынке с прошлой записи журнала: только затронутые лавки."""
        now: Dict[str, Any] = {"factory": round(self.factory, 1)}
        for shop in self.shops.values():
            now[shop.id] = {
                **{k: round(v, 2) if isinstance(v, float) else v for k, v in asdict(shop).items() if k != "payroll"},
                "owner": str(shop.owner) if shop.owner else None, "staff": [str(who) for who in shop.staff],
            }
        changed = {key: value for key, value in now.items() if self._told.get(key) != value}
        self._told = now
        return changed or None


class MarketDayEvent(BaseEvent):
    """Утро на рынке: счётчики с нуля, лавки решают, сколько рекламы им по карману."""

    def __init__(self, timestamp: float):
        super().__init__(EventPriority.SYSTEM, timestamp)

    def process(self, engine: "SimulationEngine") -> None:
        market, spec = engine.market, MARKET["ADS"]
        for shop in market.shops.values():
            shop.sales_today, shop.income_today, shop.debt = 0, 0.0, 0.0
            if not shop.owner:
                continue
            ads = min(spec["a_day"], int(shop.till * spec["budget"] / spec["fee"]))
            for _ in range(ads):
                self._plan(engine, AdPostAction(shop.id, self.timestamp + random.uniform(0, spec["hours"][1] - spec["hours"][0]) * 60))
        self._plan(engine, MarketDayEvent(self.timestamp + DAY))

    @staticmethod
    def _plan(engine: "SimulationEngine", event: BaseEvent) -> None:
        if engine.should_schedule_future_event(event.timestamp):
            engine.add_event(event, event.priority, event.timestamp)


class AdPostAction(PublishPostAction):
    """Реклама лавки. Её пишет блогер или маркетолог за деньги, а если никого нет, сам хозяин."""

    def __init__(self, shop_id: str, timestamp: float):
        super().__init__(None, "ECONOMIC", timestamp)
        self.shop_id = shop_id
        self.sentiment, self.purpose = "Positive", "ad"
        self.fee = 0.0

    def process(self, engine: "SimulationEngine") -> None:
        shop, spec = engine.market.shops[self.shop_id], MARKET["ADS"]
        if engine.advertising_banned():
            return
        good = MARKET["GOODS"][shop.item]
        self.topic, self.speech = good["topic"], random.choice(good["ads"]).format(shop=f"«{shop.title}»")
        self.boost, self.ad = spec["virality"], shop.id

        free = [p for p in engine.agents if p.profession in spec["authors"] and p.id != shop.owner
                and p.awake(self.timestamp) and p.can_post(self.timestamp) and self._price(p) <= shop.till]
        author = random.choice(free) if free else engine.find_agent(shop.owner)
        self.agent_id = author.id
        super().process(engine)
        if self.created_trend:
            shop.ads += 1
            if author.id != shop.owner:
                self.fee = shop.pay(self._price(author))
                shop.ads_cost += self.fee
                author.apply_effects({"financial_capability": self.fee})

    @staticmethod
    def _price(author: "Person") -> float:
        return MARKET["ADS"]["fee"] + MARKET["ADS"]["fame"] * float(author.social_status)
