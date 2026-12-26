"""
Голоса агентов: превращает решение движка в текст поста.

Движок решает, кто, о чём и в каком тоне пишет. Здесь подбираются только слова,
поэтому текст никогда не меняет ход симуляции. Фразы написаны без форм прошедшего
времени, чтобы подходить автору любого пола.

Ответ всегда берётся с полки того, на что отвечают: у новости города она в config/replies.yaml,
у поста жителя лежит рядом с самим постом в config/phrases.json.
"""

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional

import yaml

from ..domain.trend import side

CONFIG = Path(__file__).resolve().parents[2] / "config"
PHRASES_PATH = CONFIG / "phrases.json"
_manners = yaml.safe_load((CONFIG / "manners.yaml").read_text(encoding="utf-8"))
MANNERS: Dict[str, Dict[str, Any]] = _manners["MANNERS"]
LIKES_WEIGHT: float = _manners["LIKES_WEIGHT"]

# {код события: {тон ответа: фразы}} и короткие реплики, которые подходят любому разговору
_replies = yaml.safe_load((CONFIG / "replies.yaml").read_text(encoding="utf-8"))
ABOUT: Dict[str, Dict[str, List[str]]] = _replies["ABOUT"]
AGREE: List[str] = _replies["AGREE"]
DISAGREE: List[str] = _replies["DISAGREE"]
JOKES: List[str] = _replies["JOKES"]
OUTRAGE: List[str] = _replies["OUTRAGE"]  # возмущается вместе с автором
OBJECTION: List[str] = _replies["OBJECTION"]  # возмущается автором

# {тема: {тон: посты}}, которыми мошенник выманивает деньги
SCAMS: Dict[str, Dict[str, List[str]]] = yaml.safe_load((CONFIG / "scams.yaml").read_text(encoding="utf-8"))["SCAMS"]

# {характер: {тема: {тон: [[пост, {тон ответа: ответы на него}]]}}}, пишет phrasebook.py
PHRASES: Dict[str, Any] = json.loads(PHRASES_PATH.read_text(encoding="utf-8"))
ANSWERS: Dict[str, Dict[str, List[str]]] = {
    text: answers for topics in PHRASES.values() for tones in topics.values() for posts in tones.values()
    for text, answers in posts}


def manner_of(agent_id: str, profession: str) -> str:
    """Характер человека: у профессии есть любимые, но встретиться может любой."""
    weights = [LIKES_WEIGHT if profession in spec["likes"] else 1 for spec in MANNERS.values()]
    return random.Random(f"manner {agent_id}").choices(list(MANNERS), weights)[0]


def _least_said(phrases: List[str], rng: random.Random, said: Counter) -> str:
    least = min(said[p] for p in phrases)
    phrase = rng.choice([p for p in phrases if said[p] == least])
    said[phrase] += 1
    return phrase


def write_post(post_id: str, topic: str, sentiment: str, manner: str, said: Optional[Counter] = None,
               scam: bool = False) -> str:
    """
    Составляет текст самостоятельного поста.

    Args:
        post_id: Задаёт выбор фразы, поэтому один и тот же пост всегда звучит одинаково
        manner: Характер автора из config/manners.yaml
        said: Сколько раз фразы уже звучали; пока на полке есть свежие, повторов нет
        scam: Пост должен выманить деньги
    """
    shelf = SCAMS[topic][sentiment] if scam else [text for text, _ in PHRASES[manner][topic][sentiment]]
    return _least_said(shelf, random.Random(post_id), Counter() if said is None else said)


def write_reply(post_id: str, sentiment: str, to: Dict[str, Any], thread: Collection[str] = (),
                said: Optional[Counter] = None) -> str:
    """
    Составляет ответ.

    Args:
        to: На что отвечают: "name" автора (None у города), "sentiment", "text" и "about", код события или цель поста
        thread: Что в этой ветке уже сказано: повторить это можно, только когда слова кончились
        said: Сколько раз фразы уже звучали в городе
    """
    rng, said = random.Random(post_id), Counter() if said is None else said
    name = to["name"]
    together = side(to["sentiment"]) == side(sentiment)
    if sentiment == "Funny":
        short = JOKES
    elif sentiment == "Angry":
        short = OUTRAGE if together else OBJECTION
    else:
        short = AGREE if together else DISAGREE
    if not name:
        short = [p for p in short if "{name}" not in p]
    own = ABOUT.get(to["about"], {}).get(sentiment) or ANSWERS.get(to["text"], {}).get(sentiment) or []
    for shelf in (own, short):
        fresh = [p for p in shelf if p.replace("{name}", name or "") not in thread]
        if fresh:
            break
    else:
        fresh = own + short
    return _least_said(fresh, rng, said).replace("{name}", name or "")
