"""Тренды: какая тема сейчас звучит заметно чаще обычного, растёт она или остывает и с чего началась."""

import math
from typing import Any, Dict, List, Optional

HALF_LIFE_MIN = 120.0    # за два часа мира старые посты теряют половину веса
USUAL_HALF_LIFE_MIN = 1440.0  # к новой доле темы город привыкает за сутки
USUAL_POSTS = 40.0       # во сколько постов оценивается ожидание, с которым мир начинается
START_SURGE = 2.0        # с такого всплеска тема может стать трендом
END_SURGE = 0.8          # а с такого перестаёт им быть
MIN_CAUGHT = 3           # сколько людей должны подхватить тему у одного поста: без этого всплеск случаен
TURN = 0.06              # на какую долю должен измениться размах, чтобы рост сменился спадом
MEMORY_MIN = 720.0       # начало тренда ищут не дальше, чем за столько минут
MAX_WAVES = 3


def _fade(minutes: float, half_life: float) -> float:
    return 0.5 ** (max(0.0, minutes) / half_life)


class Waves:
    """Считает посты по темам; всё остальное выводится из их доли."""

    def __init__(self, usual: Optional[Dict[str, float]] = None) -> None:
        """
        Args:
            usual: Доли тем, каких стоит ждать от этих жителей, в сумме 1
        """
        self.now = 0.0
        self._fresh: Dict[str, float] = {topic: 0.0 for topic in usual or {}}
        self._usual: Dict[str, float] = {topic: share * USUAL_POSTS for topic, share in (usual or {}).items()}
        self._links: Dict[str, Dict[str, Any]] = {}  # пост -> его тема, минута и пост, с которого он подхвачен
        self.waves: Dict[str, Dict[str, Any]] = {}

    def _age(self, now: float) -> None:
        passed, self.now = now - self.now, max(now, self.now)
        for counts, half_life in ((self._fresh, HALF_LIFE_MIN), (self._usual, USUAL_HALF_LIFE_MIN)):
            fade = _fade(passed, half_life)
            for topic in counts:
                counts[topic] *= fade

    def note(self, post_id: str, topic: str, now: float, source: Optional[str] = None,
             reply: bool = False) -> None:
        """
        Вышел пост.

        Args:
            source: Пост, которому он отвечает или у которого подхватил тему
            reply: Это ответ: ветка разговора ещё не значит, что тема разошлась
        """
        self._age(now)
        for counts in (self._fresh, self._usual):
            counts[topic] = counts.get(topic, 0.0) + 1.0
        self._links[post_id] = {"topic": topic, "t": now, "source": source, "reply": reply}

    def lift(self, topic: str) -> float:
        """Во сколько раз чаще обычного сейчас звучит тема."""
        usual = self._usual.get(topic, 0.0) / max(sum(self._usual.values()), 1e-9)
        if not usual:
            return 1.0
        return self._fresh[topic] / max(sum(self._fresh.values()), 1e-9) / usual

    def surge(self, topic: str) -> float:
        """
        Насколько постов на тему больше ожидаемого, в единицах обычного случайного разброса.

        Так редкая тема не становится трендом из-за двух постов, а частой хватает меньшей прибавки в разах.
        """
        usual = self._usual.get(topic, 0.0) / max(sum(self._usual.values()), 1e-9)
        expected = usual * sum(self._fresh.values())
        return (self._fresh[topic] - expected) / math.sqrt(expected + 1.0)

    def _origin(self, topic: str, since: float) -> Dict[str, Any]:
        """Пост, от которого тему подхватили больше всего людей, прямо или по цепочке."""
        caught: Dict[str, int] = {}
        for link in self._links.values():
            if link["topic"] != topic or link["t"] < since or link["reply"]:
                continue
            seen, source = set(), link["source"]
            root = None
            while source in self._links and source not in seen and self._links[source]["topic"] == topic:
                seen.add(source)
                root, source = source, self._links[source]["source"]
            if root:
                caught[root] = caught.get(root, 0) + 1
        best = max(caught, key=caught.get, default=None)
        return {"origin": best, "caught": caught.get(best, 0)}

    def refresh(self, now: float) -> bool:
        """
        Пересматривает тренды.

        Returns:
            Изменилось ли то, что видит зритель
        """
        self._age(now)
        self._links = {i: link for i, link in self._links.items() if now - link["t"] < MEMORY_MIN}
        before = self.describe()
        for topic in self._fresh:
            lift, surge = self.lift(topic), self.surge(topic)
            wave = self.waves.get(topic)
            if wave and surge < END_SURGE:
                del self.waves[topic]
            elif not wave and surge >= START_SURGE and len(self.waves) < MAX_WAVES:
                source = self._origin(topic, now - 2 * HALF_LIFE_MIN)
                if source["caught"] >= MIN_CAUGHT:
                    self.waves[topic] = {"topic": topic, "since": now, "growing": True, "turn": lift, "lift": lift, **source}
            elif wave:
                wave["lift"] = lift
                wave.update(self._origin(topic, wave["since"] - 2 * HALF_LIFE_MIN))
                # turn это край размаха: вершина, пока тема растёт, и дно, пока остывает
                if wave["growing"] and lift < wave["turn"] * (1 - TURN) or not wave["growing"] and lift > wave["turn"] * (1 + TURN):
                    wave["growing"], wave["turn"] = not wave["growing"], lift
                else:
                    wave["turn"] = (max if wave["growing"] else min)(wave["turn"], lift)
        return self.describe() != before

    def describe(self) -> List[Dict[str, Any]]:
        """Тренды от самого громкого к самому тихому."""
        return [{"topic": w["topic"], "lift": round(w["lift"], 1), "growing": w["growing"],
                 "origin": w["origin"], "caught": w["caught"]}
                for w in sorted(self.waves.values(), key=lambda w: -w["lift"])]
