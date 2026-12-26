"""Четыре тона: у хорошего и плохого есть оттенки, и действуют они по-разному."""

import random
from collections import Counter

import pytest

from capsim.common.mechanics import MECHANICS
from capsim.domain.events import PublishPostAction, TrendInfluenceEvent
from capsim.domain.politics import SpeechEvent, signals
from capsim.domain.trend import TONES, Trend, side
from capsim.domain.world_events import LawEvent
from capsim.live.voice import ABOUT, AGREE, JOKES, OBJECTION, OUTRAGE, PHRASES, write_reply
from tests.test_mechanics import SIMULATION, person, publish, world

effects = TrendInfluenceEvent._calculate_reader_effects


@pytest.fixture(autouse=True)
def fixed_seed():
    random.seed(3)


def tones(engine, *args, tries=1500):
    return Counter(engine.choose_sentiment(*args) for _ in range(tries))


def test_posts_and_replies_come_in_four_tones():
    author = person()
    engine = world(author)
    assert set(tones(engine, "CULTURE", author)) == set(TONES)
    for tone in TONES:
        assert set(tones(engine, "CULTURE", author, publish(engine, author, sentiment=tone))) == set(TONES)


def test_jokes_and_anger_are_catching_in_a_thread():
    author = person()
    engine = world(author)
    under = {tone: tones(engine, "CULTURE", author, publish(engine, author, sentiment=tone)) for tone in TONES}
    share = lambda tone, plain, parent: under[parent][tone] / (under[parent][tone] + under[parent][plain])
    assert share("Funny", "Positive", "Funny") > 1.5 * share("Funny", "Positive", "Positive")
    assert share("Angry", "Negative", "Angry") > 1.5 * share("Angry", "Negative", "Negative")


def test_shade_does_not_change_the_side(monkeypatch):
    engine, author = world(), person()
    good = lambda: sum(n for tone, n in tones(engine, "SCIENCE", author).items() if side(tone) == "Positive") / 1500
    usual = good()
    monkeypatch.setitem(MECHANICS["TONE"], "funny", 0.0)
    monkeypatch.setitem(MECHANICS["TONE"], "angry", 0.0)
    assert set(tones(engine, "SCIENCE", author)) == {"Positive", "Negative"}
    assert good() == pytest.approx(usual, abs=0.06)


def test_cheated_people_are_angry_more_often():
    engine = world()
    angry = lambda who: tones(engine, "HEALTH", who)["Angry"]
    assert angry(person(cheated=1.0)) > 1.2 * angry(person())


def test_funny_cheers_up_more_but_does_not_inspire():
    reader = person()
    assert effects("Funny", True, reader)["energy_level"] > effects("Positive", True, reader)["energy_level"]
    assert effects("Angry", True, reader)["energy_level"] < effects("Negative", True, reader)["energy_level"]
    for _ in range(10):
        reader.absorb_post("CULTURE", "Funny", aligned=True)
    assert reader.feed_mood > 0.5 and reader.inspiration == 0 and reader.inspired_post is None


def test_anger_spoils_the_mood_but_leaves_the_will_to_act():
    angry, worried = person(inspiration=0.5), person(inspiration=0.5)
    angry.absorb_post("CULTURE", "Angry", aligned=True)
    worried.absorb_post("CULTURE", "Negative", aligned=True)
    assert angry.feed_mood == worried.feed_mood < 0
    assert angry.inspiration == 0.5 > worried.inspiration


def test_angry_posts_are_answered_more_and_spark_more(monkeypatch):
    monkeypatch.setitem(MECHANICS["TRENDS"], "hit", 0.1)
    author = person()
    engine = world(author)
    sparked, boost = Counter(), {}
    for tone in ("Negative", "Angry"):
        for _ in range(400):
            trend = Trend.create_from_action("SPORT", author.id, SIMULATION, 3.0, "High", sentiment=tone)
            sparked[tone] += PublishPostAction(author.id, "SPORT", 5.0)._spark(engine, trend) == 1.0
        author.last_post_ts, author.energy_level, author.time_budget = None, 5.0, 5.0
        post = PublishPostAction(author.id, "SPORT", 5.0)
        post.sentiment = tone
        post.process(engine)
        boost[tone] = post.created_trend.reply_boost
    assert sparked["Angry"] > 1.4 * sparked["Negative"] and boost["Angry"] > boost["Negative"] == 1.0


def test_bait_only_promises_or_scares():
    cheat = person("Fraudster", energy_level=5.0, time_budget=5.0)
    engine = world(cheat)
    for tone, plain in (("Funny", "Positive"), ("Angry", "Negative")):
        cheat.last_post_ts, cheat.energy_level, cheat.time_budget = None, 5.0, 5.0
        post = PublishPostAction(cheat.id, "HEALTH", 10.0)
        post.sentiment = tone
        post.process(engine)
        assert post.created_trend.purpose == "scam" and post.created_trend.sentiment == plain


def test_mayor_hears_anger_and_can_ban_it():
    author = person()
    engine = world(author)
    engine.current_time = 100.0
    publish(engine, author, "ECONOMIC", "Angry").posted_at = 50.0
    assert signals(engine)["money_worry"] == 1.0

    LawEvent(100.0, "quiet").process(engine)
    assert set(tones(engine, "ECONOMIC", author)) == {"Positive", "Funny"}
    speech = SpeechEvent(author.id, "HEALTH", 200.0, "Плохо", "critic", "Angry")
    speech.process(engine)
    assert speech.created_trend is None


def test_support_under_a_funny_post_counts_as_agreement():
    to = {"name": "Анна", "sentiment": "Funny", "text": "", "about": None}
    assert write_reply("a", "Positive", to).replace("Анна", "{name}") in AGREE


def test_reply_words_match_its_tone():
    joke = {"name": "Анна", "sentiment": "Funny", "text": "", "about": None}
    said = lambda tone, to: write_reply("a", tone, to).replace("Анна", "{name}")
    assert said("Funny", joke) in JOKES
    assert said("Angry", joke) in OBJECTION
    assert said("Angry", {**joke, "sentiment": "Negative"}) in OUTRAGE
    assert said("Angry", {**joke, "about": "scandal"}) in ABOUT["scandal"]["Angry"]


def test_almost_every_post_has_its_own_jokes_and_outrage():
    answers = [a for topics in PHRASES.values() for tones in topics.values() for shelf in tones.values() for _, a in shelf]
    ready = sum(min(len(a.get("Funny", ())), len(a.get("Angry", ()))) >= 2 for a in answers)
    assert ready > 0.97 * len(answers)
