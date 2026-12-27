"""Журналист пишет о событиях города настоящими числами."""

import random

import pytest

from capsim.common.mechanics import MECHANICS
from capsim.domain.events import TrendInfluenceEvent
from capsim.domain.politics import HallNewsEvent
from capsim.domain.press import PRESS, REPORTS, NewsroomEvent, ReportEvent, facts
from capsim.domain.schedule import make_routine
from capsim.domain.trend import TONES
from capsim.domain.world_events import CATALOG, CityNewsEvent, LawEvent, WeatherEvent
from capsim.live.voice import ABOUT
from capsim.live.world import World
from tests.test_mechanics import person, world
from tests.test_town import person as resident

NOON = 240.0


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(6)


def journalist(**changes):
    author = person("Journalist", **changes)
    author.routine = make_routine(str(author.id), "Journalist")
    return author


def reports(engine, now=NOON):
    """Что запланировали за один час."""
    before = {id(e.event) for e in engine.event_queue}
    NewsroomEvent(now).process(engine)
    return [e.event for e in engine.event_queue if isinstance(e.event, ReportEvent) and id(e.event) not in before]


def test_every_city_event_can_become_a_report_and_be_answered():
    codes = {event.code for event in HallNewsEvent.__subclasses__()}
    assert {*codes, *CATALOG["WEATHER"], *CATALOG["LAWS"], "news", "fraud", "market"} == set(REPORTS)
    known = facts(world(person()), 0.0)
    for story, spec in REPORTS.items():
        assert spec.get("tone", "Positive") in TONES and set(ABOUT[story]) == set(TONES)
        for text in spec["texts"]:
            assert 0 < len(text.format(**known)) <= 200


def test_law_is_covered_once_with_real_numbers():
    author, poor = journalist(), person(financial_capability=0.2)
    engine = world(author, poor)
    LawEvent(NOON - 60, "tax").process(engine)
    first, = reports(engine)
    assert not reports(engine, NOON + PRESS["gap"])  # об этом уже написано, других поводов нет
    first.process(engine)
    post = first.created_trend
    assert (post.purpose, post.story, post.topic, post.sentiment) == ("report", "tax", first.news.topic, "Negative")
    assert first.because == first.news.trend_id
    assert facts(engine, NOON)["treasury"] in post.speech


def test_important_news_comes_before_weather_and_days_have_a_limit():
    engine = world(journalist())
    LawEvent(NOON - 90, "raise").process(engine)
    WeatherEvent(NOON - 30, "rain").process(engine)
    CityNewsEvent(NOON - 100, "В парке открыли каток.", "SPORT", "Positive").process(engine)
    order = [reports(engine, NOON + hour * PRESS["gap"]) for hour in range(3)]
    assert [r[0].story for r in order if r] == ["raise", "news"] and PRESS["a_day"] == 2


def test_nobody_reports_off_duty_or_without_a_reason():
    engine = world(journalist(), person("Teacher"))
    assert not reports(engine)
    LawEvent(NOON - 60, "tax").process(engine)
    assert not reports(engine, 900.0)  # 23:00
    assert not reports(world(person("Teacher")))


def test_fraud_report_counts_victims_and_warns_readers():
    author, reader = journalist(social_status=4.5), person(trend_receptivity=4.0)
    engine = world(author, reader)
    engine.press.victims = [(NOON - 2000, 9.0), (NOON - 50, 0.5), (NOON - 20, 0.7)]
    report, = reports(engine)
    report.process(engine)
    assert report.story == "fraud" and "1,2" in report.speech and "2" in report.speech
    assert not reports(engine, NOON + PRESS["gap"])  # о мошенниках пишут раз в сутки
    TrendInfluenceEvent(report.timestamp + 5, report.created_trend.trend_id, only=reader.id).process(engine)
    seen = str(report.created_trend.trend_id) in reader.exposure_history
    assert reader.wary == pytest.approx(PRESS["warns"] if seen else 0.0)
    engine.press.heard(reader, report.created_trend)
    assert reader.wary > 0


def test_busy_market_is_news():
    engine = world(journalist())
    shop = next(iter(engine.market.shops.values()))
    shop.sales_today = PRESS["sales_from"]
    assert not reports(engine)  # в полдень итогов ещё нет
    report, = reports(engine, NOON + 180)
    report.process(engine)
    assert str(PRESS["sales_from"]) in report.speech and shop.title in report.speech


def test_quiet_law_silences_bad_reports():
    engine = world(journalist())
    LawEvent(NOON - 60, "tax").process(engine)
    report, = reports(engine)
    LawEvent(NOON - 10, "quiet").process(engine)
    report.process(engine)
    assert report.created_trend is None


def test_viewer_sees_what_the_report_is_about():
    live = World(agents=1)
    base = {"t": NOON, "day": 0, "clock": "12:00", "changes": {}}
    live._on_record({**base, "seq": 1, "type": "start", "agents": [{**resident(0), "profession": "Journalist"}]})
    live._on_record({**base, "seq": 2, "type": "ReportEvent", "agent_id": "agent-0", "post": {
        "id": "p", "topic": "ECONOMIC", "sentiment": "Negative", "coverage": "High", "parent_id": None,
        "text": "Налог собран.", "purpose": "report", "story": "tax"}})
    assert (live.posts["p"]["purpose"], live.posts["p"]["about"], live.posts["p"]["text"]) == ("report", "tax", "Налог собран.")


def test_city_has_a_journalist():
    assert MECHANICS["POPULATION"]["Journalist"] > 0
