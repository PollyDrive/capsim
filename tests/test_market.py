"""Рынок: лавки, круговорот денег, реклама и следы, которые оставляют новости."""

import asyncio
import random
from uuid import uuid4

import pytest

from capsim.common.mechanics import MECHANICS
from capsim.common.topic_mapping import get_all_topic_codes
from capsim.db.memory_repository import InMemoryRepository
from capsim.domain.events import PaydayEvent, PurchaseAction, SelfDevAction, TrendInfluenceEvent, WakeUpEvent
from capsim.domain.market import CHAIN, MARKET, AdPostAction, MarketDayEvent, Shop, Wish, level_of
from capsim.domain.person import Person
from capsim.domain.politics import CouncilEvent, Mayor, agenda
from capsim.domain.world_events import LawEvent
from capsim.engine.journal import Journal
from capsim.engine.simulation_engine import SimulationEngine
from capsim.live.world import World

SIMULATION = uuid4()
INTERESTS = {n: 3.5 for n in ("Economics", "Wellbeing", "Spirituality", "Knowledge", "Creativity", "Society")}


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(5)


def person(profession="Teacher", **changes):
    values = dict(profession=profession, simulation_id=SIMULATION, interests=dict(INTERESTS), energy_level=4.0,
                  time_budget=3.0, social_status=3.0, trend_receptivity=3.0, financial_capability=3.0)
    return Person(**{**values, **changes})


def city(*agents):
    engine = SimulationEngine(InMemoryRepository())
    engine.agents, engine.end_time = list(agents), 10_000.0
    engine.market.open(engine)
    return engine


def local(engine):
    return [s for s in engine.market.shops.values() if s.owner]


def advertise(engine, shop):
    ad = AdPostAction(shop.id, 60.0)
    ad.process(engine)
    return ad


def test_config_covers_every_good():
    items = {good["item"] for goods in MECHANICS["GOODS"].values() for good in goods}
    assert set(MARKET["GOODS"]) == items and set(MARKET["BASKET"]) <= items
    for good in MARKET["GOODS"].values():
        assert good["topic"] in get_all_topic_codes()
        assert all("{shop}" in ad for ad in good["ads"])


def test_owners_get_shops_and_clerks_get_jobs():
    owners = [person("Businessman") for _ in range(30)]
    clerks = [person("ShopClerk") for _ in range(40)]
    engine = city(*owners, *clerks)
    assert [s.owner for s in local(engine)] == [o.id for o in owners]
    assert len({s.title for s in local(engine)}) == 30
    assert all(engine.market.employer(c) for c in clerks)


def test_purchase_money_goes_round():
    owner, buyer = person("Businessman"), person()
    engine = city(owner, buyer)
    engine.market.shops.pop(CHAIN)
    shop = local(engine)[0]
    level, till = level_of(shop.item), shop.till
    engine.market._choose_shop = lambda *_: shop
    event = PurchaseAction(buyer.id, level, 10.0)
    event.process(engine)
    paid = 3.0 - buyer.financial_capability
    assert paid == pytest.approx(event.price, abs=0.01) and event.shop == shop.title
    assert (shop.till - till) + engine.market.factory == pytest.approx(paid)
    assert shop.sales_today == 1 and shop.income == pytest.approx(paid)


def test_nobody_pays_more_than_they_have():
    buyer = person(financial_capability=0.2)
    engine = city(buyer)
    PurchaseAction(buyer.id, "L1", 10.0).process(engine)
    assert buyer.financial_capability >= 0
    assert engine.market.shops[CHAIN].income <= 0.2


def test_city_without_owners_buys_from_the_chain():
    buyer = person(financial_capability=5.0)
    engine = city(buyer)
    event = PurchaseAction(buyer.id, "L2", 10.0)
    event.process(engine)
    assert event.shop == MARKET["CHAIN"]["title"]


def test_wages_come_from_the_till(monkeypatch):
    owner, clerk, worker = person("Businessman"), person("ShopClerk"), person("Worker")
    engine = city(owner, clerk, worker)
    shop, factory = local(engine)[0], engine.market.factory
    till = shop.till
    monkeypatch.setattr("capsim.domain.events.schedule.paid_minutes", lambda *_: 60)
    for p in (owner, clerk, worker):
        p.worked, p.financial_capability = 60.0, 0.0

    PaydayEvent(600.0, clerk.id).process(engine)
    earned = clerk.financial_capability + engine.hall.treasury
    assert 0 < earned == pytest.approx(till - shop.till)

    PaydayEvent(600.0, worker.id).process(engine)
    assert engine.market.factory < factory

    shop.till, shop.debt = 0.5, 0.0
    clerk.worked, clerk.financial_capability = 60.0, 0.0
    late = PaydayEvent(700.0, clerk.id)
    late.process(engine)
    assert late.short > 0 and shop.till == 0 and shop.debt == pytest.approx(late.short, abs=0.01)

    broke = PaydayEvent(700.0, owner.id)
    broke.process(engine)
    assert owner.financial_capability == 0 and shop.till == 0


def test_morning_expenses_feed_the_shops():
    agents = [person("Businessman") for _ in range(6)] + [person("Doctor") for _ in range(5)]
    engine = city(*agents)
    for p in agents:
        p.routine = None
    before = sum(s.income for s in engine.market.shops.values())
    engine.market.feed(agents[-1], 2.0)
    engine.market.feed(agents[-1], 0.0)
    assert sum(s.income for s in engine.market.shops.values()) - before == pytest.approx(2.0 * sum(MARKET["BASKET"].values()))
    assert WakeUpEvent  # деньги из кошелька списывает пробуждение


def test_shop_pays_the_author_of_an_ad():
    owner, blogger = person("Businessman"), person("Blogger", financial_capability=1.0)
    engine = city(owner, blogger)
    shop = local(engine)[0]
    till, ad = shop.till, advertise(engine, shop)
    assert ad.agent_id == blogger.id and ad.fee > 0
    assert shop.till == pytest.approx(till - ad.fee)
    assert blogger.financial_capability == pytest.approx(1.0 + ad.fee)
    assert ad.created_trend.ad == shop.id and shop.title in ad.created_trend.speech


def test_owner_advertises_alone_when_there_is_no_one_to_hire():
    owner = person("Businessman")
    engine = city(owner)
    ad = advertise(engine, local(engine)[0])
    assert ad.agent_id == owner.id and ad.fee == 0 and ad.created_trend


def test_ad_wakes_a_wish_and_leads_to_the_shop(monkeypatch):
    monkeypatch.setitem(MECHANICS["ADVERTISING"], "pull", 1e6)
    owner, blogger, reader = person("Businessman"), person("Blogger", social_status=4.5), person(financial_capability=5.0)
    engine = city(owner, blogger, reader)
    shop = local(engine)[0]
    trend = advertise(engine, shop).created_trend
    mood = reader.feed_mood
    monkeypatch.setattr("capsim.domain.events.notices", lambda *_: True)
    TrendInfluenceEvent(65.0, trend.trend_id).process(engine)
    assert reader.desire > 0 and reader.wish == Wish(shop.id, shop.item, level_of(shop.item), trend.trend_id)
    assert reader.feed_mood == mood and reader.trend_receptivity < 3.0  # реклама не радует, а утомляет

    event = PurchaseAction(reader.id, reader.wish.level, 80.0)
    event.process(engine)
    assert event.because == trend.trend_id and event.shop == shop.title
    assert shop.ads_sales == 1 and shop.ads_income > 0
    assert reader.desire == 0 and reader.wish is None


def test_ad_ban_stops_new_and_old_ads(monkeypatch):
    owner, blogger, reader = person("Businessman"), person("Blogger", social_status=4.5), person()
    engine = city(owner, blogger, reader)
    trend = advertise(engine, local(engine)[0]).created_trend
    LawEvent(0.0, "ad_ban").process(engine)
    monkeypatch.setattr("capsim.domain.events.notices", lambda *_: True)
    TrendInfluenceEvent(65.0, trend.trend_id).process(engine)
    assert reader.desire == 0 and reader.wish is None
    assert advertise(engine, local(engine)[0]).created_trend is None


def test_poor_shops_do_not_advertise():
    engine = city(person("Businessman"), person("Artisan"))
    rich, poor = local(engine)
    rich.till, poor.till, rich.sales_today = 20.0, 0.1, 4
    MarketDayEvent(120.0).process(engine)
    planned = [e.event.shop_id for e in engine.event_queue if isinstance(e.event, AdPostAction)]
    assert planned == [rich.id] * MARKET["ADS"]["a_day"]
    assert rich.sales_today == 0


def test_journal_tells_only_about_changed_shops():
    engine = city(person("Businessman"), person("Artisan"))
    market = engine.market
    assert len([k for k in market.news() if k.startswith("shop")]) == 2
    assert market.news() is None
    market.sell(local(engine)[1], 1.0)
    assert set(market.news()) == {"factory", local(engine)[1].id}
    assert isinstance(local(engine)[0], Shop)


def test_self_development_remembers_the_post_that_inspired_it():
    reader, post_id = person(), uuid4()
    reader.absorb_post("CULTURE", "Positive", True, post_id)
    event = SelfDevAction(reader.id, 10.0)
    event.process(city(reader))
    assert event.because == post_id and reader.inspired_post is None


def test_mayor_explains_the_law():
    agents = [person(financial_capability=0.1) for _ in range(10)]
    engine = city(*agents)
    engine.hall.treasury = 20.0
    engine.hall.mayor = Mayor(agents[0].id, "care", 0.0)
    for p in agents:
        p.trust = 1.0
    top = agenda(engine)[0]
    assert top["law"] == "payout" and top["level"] >= 1 and "100%" in top["why"]
    CouncilEvent(240.0).process(engine)
    law = next(e.event for e in engine.event_queue if isinstance(e.event, LawEvent))
    assert law.why.startswith("без денег 100% жителей")


@pytest.mark.asyncio
async def test_world_shows_market_purchases_and_traces():
    world = World(agents=40, days=2)

    async def at_once(minutes):
        world.now += minutes
    world._pace = at_once
    await world.start()
    viewer = world.join()
    await asyncio.wait_for(world._tasks[1], 60)
    assert world.status == "finished"

    shot = world.snapshot()
    assert shot["purchases"] and any(k.startswith("shop") for k in shot["market"])
    assert viewer
    ads = [p for p in world.posts.values() if p["purpose"] == "ad"]
    assert ads and sum(p["sold"] for p in ads) == sum(
        1 for items in world.timelines.values() for i in items if i["what"] == "purchase" and i.get("because"))

    read = max((p for p in world.posts.values() if not p["purpose"]), key=lambda p: p["read"])
    trace = world.trace(read["id"])
    assert len(trace["people"]) == read["read"]
    assert any(p["changes"].get("feed_mood") for p in trace["people"])
    bought = next(p for p in ads if p["sold"])
    assert any(d["what"] == "purchase" for p in world.trace(bought["id"])["people"] for d in p["deeds"])
    assert world.trace("unknown") is None

    profile = world.profile(shot["purchases"][-1]["agent_id"])
    assert {"feed_mood", "inspiration", "desire"} <= set(profile["state"])
    assert any(i["what"] == "purchase" and i["price"] for i in profile["timeline"])
    assert all(a["why"] for a in world.agenda())
    await world.stop()


def test_journal_changes_include_feelings():
    reader = person()
    before = Journal.snapshot([reader])
    reader.absorb_post("CULTURE", "Negative", True)
    assert before != Journal.snapshot([reader])
