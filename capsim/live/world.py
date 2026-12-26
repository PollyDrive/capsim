"""Живой мир: запускает движок, управляет его темпом и рассказывает о нём зрителям."""

import asyncio
import logging
import time
from collections import Counter, deque
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, Iterator, List, Optional, Set

from ..common.topic_mapping import get_all_topic_codes
from ..common.time_utils import convert_sim_time_to_human, get_simulation_day
from ..db.memory_repository import InMemoryRepository
from ..domain.person import Person
from ..domain.politics import CAMPS, agenda, main_camp
from ..domain.schedule import SHORT_DAY, SLEEP, activity
from ..domain.trend import side
from ..domain.world_events import CATALOG, CityNewsEvent, ConditionEndEvent, LawEvent, WeatherEvent
from ..engine.journal import Journal
from ..engine.simulation_engine import SimulationEngine
from . import save
from .gods import OWNER, Gods, Refusal, Visitor
from .pins import REPLY_HEAT, Pins
from .season import BREAK_SEC, DAY_MIN, KARMA, Chronicle, Seasons
from .storyteller import MAX_BATCH, Storyteller
from .town import CARE, ERRAND_MIN, PLACES, Errand, Habits, errand_place, habits, whereabouts
from .tuning import Tuning
from .voice import MANNERS, manner_of, write_post, write_reply
from .waves import Waves

logger = logging.getLogger(__name__)

# Минут симуляции за одну реальную секунду
SPEEDS = (0.25, 1.0, 5.0, 30.0)
MAX_SLEEP_SEC = 0.1
CLOCK_PERIOD_SEC = 0.25
SNAPSHOT_POSTS = 200
SNAPSHOT_PURCHASES = 60
TIMELINE_LENGTH = 300
VIEWER_QUEUE_SIZE = 5000
MAX_NEWS_LENGTH = 280
HOOKED, WEARY = 0.3, 0.6  # с какой силы увлечение и усталость видны в карточке
FELT = 0.25  # с этого уровня помощь учителя и наставника ещё заметна
ECHO_MIN = 240.0  # за сколько минут до и после новости сравнивают тон ленты
KEEPER_PERIOD_SEC = 1.0
SAVE_PERIOD_SEC = 30.0
SAVE_SHARE = 0.005  # на время сохранения мир замирает: большие миры сохраняются реже
# Из чего состоит мир: всё это переживает перезапуск сервера вместе с движком
SAVED = ("agents", "posts", "timelines", "where", "asleep", "_habits", "_errands", "authors", "_slots", "hall", "market", "purchases",
         "now", "status", "_waiting", "chronicle", "break_left", "speed", "said", "pins", "waves")
REMOVED_TEXT = "Хозяин мира убрал эту новость."

# Claude не успевает за быстрым временем: что не влезло в очередь, говорит готовыми фразами
MAX_WAITING_POSTS = 2 * MAX_BATCH
ABOUT_VOTING = {"campaign", "elected", "speech", "critic", "petition", "referendum"}
THREAD_FOR_CLAUDE = 10
# Страница подтверждает, что перед ней живой человек; замолчала, значит, никого нет
WATCH_SEC = 90.0

TOPIC_NAMES = {
    "ECONOMIC": "экономика", "HEALTH": "здоровье", "SPIRITUAL": "духовное", "CONSPIRACY": "заговоры и странности",
    "SCIENCE": "наука", "CULTURE": "культура", "SPORT": "спорт",
}
REPLY_TONES = {
    "Positive": "поддерживает или обнадёживает",
    "Funny": "шутит по-доброму, сухо и по делу, без каламбуров",
    "Negative": "сомневается, возражает или тревожится",
    "Angry": "возмущается тем, что произошло или что написали, без ругательств и угроз",
}
TONE_NAMES = {"Positive": "вдохновляет", "Funny": "развлекает", "Negative": "тревожит", "Angry": "возмущает"}
JOB_NAMES = {
    "ShopClerk": "продавец", "Worker": "рабочий", "Developer": "разработчик", "Politician": "политик",
    "Blogger": "блогер", "Businessman": "предприниматель", "SpiritualMentor": "духовный наставник",
    "Philosopher": "философ", "Unemployed": "без работы", "Teacher": "учитель", "Artist": "художник", "Doctor": "врач",
    "Student": "студент", "Artisan": "ремесленник", "Marketer": "маркетолог", "Athlete": "спортсмен",
    "Fraudster": "мошенник", "Journalist": "журналист",
}

ACTION_LABELS = {"PurchaseAction": "purchase", "SelfDevAction": "selfdev"}
DAY_LABELS = {"WakeUpEvent": "wake", "PaydayEvent": "payday"}
READ_LABELS = {"touched", "read", "scammed"}

Message = Dict[str, Any]


class World:
    """Один запуск симуляции, за которым можно наблюдать."""

    def __init__(self, agents: int = 50, days: int = 7, journal_dir: Optional[Path] = None,
                 storyteller: Optional[Storyteller] = None, settings_path: Optional[Path] = None,
                 keep_journals: Optional[int] = None, gods_path: Optional[Path] = None,
                 save_path: Optional[Path] = None, seasons_path: Optional[Path] = None):
        self.tuning = Tuning(agents, days, settings_path)
        self.journal_dir = journal_dir
        self.keep_journals = keep_journals  # None: старые записи не удаляются
        self.storyteller = storyteller
        self.gods = Gods(gods_path)
        self.seasons = Seasons(seasons_path)
        self.save_path = save_path  # None: мир живёт, пока работает сервер
        self.speed = SPEEDS[1]
        self._playing = asyncio.Event()
        self._playing.set()
        self._viewers: Dict[asyncio.Queue, Visitor] = {}
        self._watching: Dict[asyncio.Queue, float] = {}  # до какого времени зритель считается живым
        self._restarting = asyncio.Lock()
        self._tasks: List[asyncio.Task] = []
        self._keeper: Optional[asyncio.Task] = None
        self._stamp = save.shape(extra=(World._reset, World._on_record, World._on_post), names=PLACES)
        self._reset()

    def _reset(self) -> None:
        self.agents: Dict[str, Dict[str, Any]] = {}
        self.posts: Dict[str, Dict[str, Any]] = {}
        self.timelines: Dict[str, Deque[Dict[str, Any]]] = {}
        self.where: Dict[str, str] = {}
        self.asleep: Set[str] = set()
        self._habits: Dict[str, Habits] = {}
        self._errands: Dict[str, Errand] = {}
        self.authors: Dict[str, Dict[str, str]] = {}  # условие -> бог, который его вызвал
        self._slots: Dict[str, str] = {}  # новость -> её условие
        self.hall: Optional[Dict[str, Any]] = None  # казна, мэр, выборы
        self.market: Dict[str, Any] = {}  # лавки и завод
        self.purchases: Deque[Dict[str, Any]] = deque(maxlen=SNAPSHOT_PURCHASES)
        self.now = 0.0
        self.status = "running"
        self.chronicle = Chronicle()
        self.said: Counter = Counter()  # какие готовые фразы уже звучали
        self.pins = Pins()
        self.waves = Waves()
        self.break_left = BREAK_SEC  # сколько секунд до нового мира, когда этот закончится
        self._sleep_debt = 0.0
        self._journal: Optional[Journal] = None
        self._journal_path: Optional[Path] = None
        self._engine: Optional[SimulationEngine] = None
        # Посты, которым ещё не досталось слов; в ленту они выходят строго по порядку
        self._waiting: Deque[Dict[str, Any]] = deque()
        self._has_waiting = asyncio.Event()

    # --- жизненный цикл -------------------------------------------------

    async def open(self) -> None:
        """Сервер запустился: мир продолжается с места остановки или начинается новый."""
        if not self._restore():
            await self.start()
        self._keeper = asyncio.create_task(self._keep())

    async def close(self) -> None:
        """Сервер останавливается: мир сохраняется и ждёт следующего запуска."""
        if self._keeper:
            self._keeper.cancel()
            await asyncio.gather(self._keeper, return_exceptions=True)
        await self._halt()
        self._save()
        self._journal.close()

    async def start(self) -> None:
        self._reset()
        if self.journal_dir:
            self._drop_old_journals()
            self._journal_path = self.journal_dir / f"{datetime.now():%Y-%m-%d_%H-%M-%S}.jsonl"
        self._journal = Journal(path=self._journal_path, listener=self._on_record)

        legacy = self.seasons.legacy
        repo = InMemoryRepository()
        self.tuning.enrich(repo.config["professions"], legacy.money)
        engine = SimulationEngine(repo, journal=self._journal, pacer=self._pace)
        await engine.initialize(self.tuning.agents, self.tuning.days, repo.config)
        engine.gullibility = legacy.gullibility
        for person in engine.agents:
            person.feed_mood = legacy.mood
        self._engine = engine
        self.waves = Waves(engine.usual_topics())
        self._live()

    def _live(self) -> None:
        self._tasks = [asyncio.create_task(self._tick())]
        if self.status == "running":
            self._tasks.append(asyncio.create_task(self._run(self._engine)))
        if self.storyteller:
            self.storyteller.begin(self._season_number())
            self._tasks.append(asyncio.create_task(self._tell()))

    async def _halt(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []

    async def stop(self) -> None:
        await self._halt()
        if self._journal:
            self._journal.close()

    # --- сохранение и смена сезонов ---------------------------------------

    def _save(self) -> None:
        if not self.save_path or not self._engine:
            return
        if self.status == "failed":  # сломанный мир продолжать незачем
            self.save_path.unlink(missing_ok=True)
            return
        save.write(self.save_path, self._stamp, {
            "world": {name: getattr(self, name) for name in SAVED},
            "playing": self._playing.is_set(),
            "engine": self._engine,
            "journal": (self._journal_path, self._journal.mark()),
        })

    def _restore(self) -> bool:
        """Поднимает сохранённый мир. Всё, что он прожил после сохранения, забывается и в журнале."""
        state = save.read(self.save_path, self._stamp) if self.save_path else None
        if not state:
            return False
        self._reset()
        for name in SAVED:
            setattr(self, name, state["world"][name])
        if not state["playing"]:
            self._playing.clear()

        self._journal_path, mark = state["journal"]
        self._journal = Journal(self._journal_path, self._on_record, after=mark)
        engine = self._engine = state["engine"]
        engine.journal, engine.pacer = self._journal, self._pace
        if engine.event_queue:
            # Часть ожидания до следующего события уже прошла
            engine.current_time = max(engine.current_time, min(self.now, engine.event_queue[0].timestamp))
        if self._waiting:
            self._has_waiting.set()
            if not self.storyteller:  # Claude больше не пишет: ждать слов не от кого
                self._waiting.clear()
        self._live()
        return True

    async def _keep(self) -> None:
        """Сохраняет мир и, когда сезон закончился, после перерыва начинает новый."""
        next_save = time.monotonic() + SAVE_PERIOD_SEC
        while True:
            await asyncio.sleep(KEEPER_PERIOD_SEC)
            try:
                if self.status != "running" and self._playing.is_set():
                    self.break_left = max(0.0, self.break_left - KEEPER_PERIOD_SEC)
                    if not self.break_left and self._viewers:  # без зрителей новый мир подождёт
                        await self.restart()
                started = time.monotonic()
                if started >= next_save and not self._restarting.locked():
                    next_save = started + SAVE_PERIOD_SEC
                    self._save()
                    next_save += (time.monotonic() - started) / SAVE_SHARE
            except Exception:
                logger.exception("the world keeper stumbled")

    def _finish_season(self) -> None:
        results = self.chronicle.results(self.agents, self.posts.values(), self.now)
        self.seasons.finish(results, self._days())
        self.status = "finished"

    def _days(self) -> int:
        return round(self._engine.end_time / DAY_MIN) if self._engine else self.tuning.days

    def _season_number(self) -> int:
        """Номер мира на экране: законченный сезон остаётся собой, пока не начнётся новый."""
        return self.seasons.number - (self.status == "finished")

    def season(self) -> Dict[str, Any]:
        """Всё о сезонах для отдельной панели."""
        past = self.seasons.describe(self.gods.banned)
        finished = self.status == "finished"
        before = past[1:] if finished else past
        story = past[0] if finished else self.chronicle.results(self.agents, self.posts.values(), self.now)
        if not finished:
            del story["karma"], story["gods"]  # судить рано: деньги и настроение сильнее всего скачут в первые дни
        return {
            "number": self._season_number(),
            "karma": {code: spec["title"] for code, spec in KARMA.items()},
            "legacy": before[0]["legacy"] if before else [],
            "story": story,
            "past": before,
        }

    async def restart(self) -> None:
        if self._restarting.locked():
            return  # новый мир уже создаётся по просьбе другого зрителя
        async with self._restarting:
            await self.stop()
            self._playing.set()
            await self.start()
            self.gods.new_world(v.id for v in self._viewers.values())
            self._broadcast(self.snapshot())
            self._show_gods()

    def _drop_old_journals(self) -> None:
        """Освобождает место на диске: остаются последние записи, считая ту, что сейчас начнётся."""
        if self.keep_journals is None:
            return
        journals = sorted(self.journal_dir.glob("????-??-??_??-??-??.jsonl"), reverse=True)
        for old in journals[max(0, self.keep_journals - 1):]:
            old.unlink(missing_ok=True)

    async def _run(self, engine: SimulationEngine) -> None:
        try:
            await engine.run_simulation()
            self._finish_season()
        except Exception:
            self.status = "failed"
            logger.exception("simulation failed")
        finally:
            if not self.storyteller:
                self._journal.close()

    # --- пульт ----------------------------------------------------------

    def pause(self) -> None:
        self._playing.clear()

    def play(self) -> None:
        self._playing.set()

    def set_speed(self, speed: float) -> None:
        if speed not in SPEEDS:
            raise ValueError(f"speed must be one of {SPEEDS}")
        self.speed = speed

    def tune(self, changes: Any) -> None:
        """Меняет настройки и показывает итог всем зрителям."""
        if not isinstance(changes, dict):
            raise ValueError("bad settings")
        self.tuning.apply(changes)
        self._broadcast({"kind": "settings", "settings": self.tuning.describe()})

    def untune(self) -> None:
        self.tuning.reset()
        self._broadcast({"kind": "settings", "settings": self.tuning.describe()})

    def change_weather(self, code: Any, visitor: Visitor = OWNER) -> None:
        self._act(WeatherEvent(self.now, code), visitor)

    def pass_law(self, code: Any, visitor: Visitor = OWNER) -> None:
        self._act(LawEvent(self.now, code), visitor)

    def publish_news(self, text: Any, topic: Any, sentiment: Any, visitor: Visitor = OWNER) -> None:
        if topic not in get_all_topic_codes() or sentiment not in TONE_NAMES or not isinstance(text, str):
            raise ValueError("bad news")
        text = " ".join(text.split())[:MAX_NEWS_LENGTH]
        if text:
            self._act(CityNewsEvent(self.now, text, topic, sentiment), visitor)

    def end_condition(self, slot: Any, visitor: Visitor = OWNER) -> None:
        if self._engine and slot in self._engine.conditions:
            self._yield_to_author(slot, visitor)
            self._intervene(ConditionEndEvent(self.now, slot))

    def _yield_to_author(self, slot: str, visitor: Visitor) -> None:
        """Чужое вмешательство может прервать только хозяин."""
        author = self.authors.get(slot)
        if not visitor.owner and (author is None or author["id"] != visitor.id):
            raise Refusal(f"Это сделал другой бог: {author['name']}. Подождите, пока закончится." if author
                          else "Это может прекратить только хозяин мира.")

    def _act(self, event: Any, visitor: Visitor) -> None:
        """Вмешательство бога: подписанное и не чаще, чем позволяет перезарядка."""
        if not self._engine or self.status != "running":
            return
        self.gods.check(visitor)
        slot = event.condition().slot
        if any(c.slot == slot for c in self._engine.active_conditions()):
            self._yield_to_author(slot, visitor)
        event.god = self.authors[slot] = {"id": visitor.id, "name": self.gods.name(visitor)}
        self.chronicle.act(visitor.id, self.gods.name(visitor))
        self.gods.spend(visitor)
        self._intervene(event)
        self._tell_you(visitor)

    # --- боги -------------------------------------------------------------

    def name_god(self, name: Any, visitor: Visitor) -> None:
        self.gods.call(visitor, name)
        self._show_gods()
        self._tell_you(visitor)

    def ban(self, visitor_id: Any) -> None:
        """Закрывает посетителю вход и сразу отключает его страницы."""
        self.gods.ban(visitor_id)
        for viewer in [v for v, who in self._viewers.items() if who.id == visitor_id]:
            while not viewer.empty():
                viewer.get_nowait()
            viewer.put_nowait(None)
            del self._viewers[viewer]
        self._show_gods()

    def remove_news(self, post_id: Any) -> None:
        """Прячет слова бога из ленты и прекращает действие новости. В журнале они остаются."""
        post = self.posts.get(post_id)
        if not post or not post["god"] or post["city"] != "news":
            return
        for shown in self.posts.values():
            if shown is post:
                shown.update(text=REMOVED_TEXT, removed=True)
            elif shown["parent"] and shown["parent"]["id"] == post_id:
                shown["parent"]["text"] = REMOVED_TEXT
        self.pins.drop(post_id)
        self.end_condition(self._slots.get(post_id))
        self._broadcast({"kind": "removed", "id": post_id, "text": REMOVED_TEXT})

    def _show_gods(self, but: Optional[asyncio.Queue] = None) -> None:
        message = {"kind": "gods", **self.gods.describe(self._viewers.values())}
        for viewer in list(self._viewers):
            if viewer is not but:
                self.tell(viewer, message)

    def _you(self, visitor: Visitor) -> Message:
        return {"kind": "you", "id": visitor.id, "owner": visitor.owner, "named": visitor.id in self.gods.names,
                "name": self.gods.name(visitor), "wait": self.gods.wait(visitor)}

    def _tell_you(self, visitor: Visitor) -> None:
        for viewer in [v for v, who in self._viewers.items() if who.id == visitor.id]:
            self.tell(viewer, self._you(visitor))

    def _intervene(self, event: Any) -> None:
        if self._engine and self.status == "running":
            self._engine.intervene(event)

    def _interrupted(self) -> bool:
        return bool(self._engine and self._engine.interventions)

    async def _pace(self, minutes: float) -> Optional[float]:
        """
        Растягивает минуты симуляции в реальное время. Пауза и скорость действуют сразу.

        Returns:
            Сколько минут прошло, если ожидание прервало вмешательство, иначе None
        """
        passed = 0.0
        while True:
            # Вмешаться можно и на паузе, поэтому она не ждёт вслепую
            while not self._playing.is_set() and not self._interrupted():
                await asyncio.sleep(0.05)
            if self._interrupted():
                return passed
            step = min(minutes, MAX_SLEEP_SEC * self.speed)
            minutes -= step
            passed += step
            self.now += step
            # Короткие ожидания копятся: сон в доли миллисекунды неточен
            self._sleep_debt += step / self.speed
            if self._sleep_debt >= 0.01:
                debt, self._sleep_debt = self._sleep_debt, 0.0
                await asyncio.sleep(debt)
            else:
                await asyncio.sleep(0)
            if minutes <= 0:
                return None

    # --- журнал -> состояние --------------------------------------------

    def _on_record(self, record: Dict[str, Any]) -> None:
        if record.get("hall"):
            self.hall = record["hall"]
            self._broadcast({"kind": "hall", "hall": self.hall})
        if record.get("market"):
            self.market.update(record["market"])
            self._broadcast({"kind": "market", "market": record["market"]})
        if record["type"] == "start":
            for number, agent in enumerate(record["agents"]):
                self.agents[agent["id"]] = {**agent, "posts": 0, "manner": manner_of(agent["id"], agent["profession"])}
                self.timelines[agent["id"]] = deque(maxlen=TIMELINE_LENGTH)
                self._habits[agent["id"]] = habits(number, agent)
                self.where[agent["id"]] = self._habits[agent["id"]].home
                if self._doing(agent["id"]) == SLEEP:
                    self.asleep.add(agent["id"])
            self.chronicle.begin(self.agents)
            return

        self.now = record["t"]
        self.chronicle.note(record)
        for agent_id, changes in record["changes"].items():
            state = self.agents[agent_id]["state"]
            for name, (_, new) in changes.items():
                state[name] = new

        if "post" in record:
            self._on_post(record)
        elif "readers" in record:
            self._on_read(record)
        elif "care" in record:
            self._on_care(record)
        elif record["type"] in DAY_LABELS:
            self._remember(record["agent_id"], record, DAY_LABELS[record["type"]],
                           payer=record.get("payer"), short=record.get("short"))
        elif record["type"] in ACTION_LABELS and record["agent_id"] in record["changes"]:
            self._remember(record["agent_id"], record, ACTION_LABELS[record["type"]],
                           level=record.get("purchase_level"), item=record.get("item"), virtue=record.get("virtue"),
                           price=record.get("price"), shop=record.get("shop"), because=record.get("because"))
            self._send_to(record["agent_id"], errand_place(record))
            if "item" in record:
                self._on_purchase(record)

    def _on_purchase(self, record: Dict[str, Any]) -> None:
        advert = self.posts.get(record.get("because"))
        if advert:
            advert["sold"] += 1
        purchase = {key: record.get(key) for key in ("seq", "t", "clock", "agent_id", "item", "price", "shop", "because")}
        self.purchases.append(purchase)
        self._broadcast({"kind": "purchase", "purchase": purchase, "sold": advert["sold"] if advert else 0})

    def _on_care(self, record: Dict[str, Any]) -> None:
        """Врач, учитель или наставник кому-то помог."""
        person, helper, care = record["agent_id"], record["helper_id"], record["care"]
        self._remember(person, record, "cared", care=care, other=helper)
        self._remember(helper, record, "helps", care=care, other=person)
        self._send_to(person, CARE[care])
        visit = {"seq": record["seq"], "t": record["t"], "clock": record["clock"], "agent_id": person, "helper_id": helper, "care": care}
        self.purchases.append(visit)
        self._broadcast({"kind": "care", "visit": visit})

    def _on_post(self, record: Dict[str, Any]) -> None:
        raw = record["post"]
        city = record.get("city")
        author = None if city else self.agents[record["agent_id"]]
        parent = self.posts.get(raw["parent_id"]) if raw["parent_id"] else None
        if parent:
            parent["replies"] += 1

        post = {
            "id": raw["id"],
            "seq": record["seq"],
            "t": record["t"],
            "day": record["day"],
            "clock": record["clock"],
            "author_id": author["id"] if author else None,
            "city": city["kind"] if city else None,
            "god": city.get("god") if city else None,
            "topic": raw["topic"],
            "sentiment": raw["sentiment"],
            "text": city["text"] if city else raw.get("text") or (
                self._ready_reply(raw, parent) if parent else
                write_post(raw["id"], raw["topic"], raw["sentiment"], author["manner"], self.said,
                           scam=raw.get("purpose") == "scam")),
            # О чём разговор: код события у города, цель у речи, петиции, рекламы и обмана
            "about": city["code"] if city else raw.get("story") or {"campaign": "speech"}.get(raw.get("purpose"), raw.get("purpose")),
            "purpose": raw.get("purpose"),
            "coverage": raw.get("coverage"),
            "because": self._cited(record.get("because")) if not parent else None,
            "why": city.get("why") if city else None,
            "fee": record.get("fee"),
            "sold": 0,
            "by_claude": False,
            "parent": {
                "id": parent["id"],
                "author_id": parent["author_id"],
                "text": parent["text"],
            } if parent else None,
            "read": 0,
            "touched": 0,
            "replies": 0,
            "root": parent["root"] if parent else raw["id"],
            "thread": 0,  # сколько ответов во всей ветке под постом
        }
        self.posts[post["id"]] = post
        if post["purpose"] != "ad":
            self.waves.note(post["id"], post["topic"], self.now, raw["parent_id"] or record.get("because"),
                            reply=bool(parent))
        if parent:
            for above in self._above(post):
                above["thread"] += 1
            self.pins.warm(post["root"], REPLY_HEAT, self.now)
        if city:
            self._slots[post["id"]] = city["slot"]
        if author:
            author["posts"] += 1
            self._remember(author["id"], record, "reply" if parent else "post", post_id=post["id"],
                           because=None if parent else record.get("because"))
        if self._waiting or (self._worth_claude(post) and self._claude_writes()):
            self._waiting.append(post)
            self._has_waiting.set()
        else:
            self._release(post)

    def _cited(self, post_id: Optional[str]) -> Optional[Dict[str, Any]]:
        post = self.posts.get(post_id)
        return {key: post[key] for key in ("id", "author_id", "text")} if post else None

    def _waves(self) -> List[Dict[str, Any]]:
        """Тренды вместе с постами, с которых они начались."""
        return [{**wave, "origin": self._cited(wave["origin"])} for wave in self.waves.describe()]

    def _ready_reply(self, raw: Dict[str, Any], parent: Dict[str, Any]) -> str:
        author = self.agents.get(parent["author_id"])
        to = {"name": author["name"].split()[0] if author else None,
              **{key: parent[key] for key in ("sentiment", "text", "about")}}
        return write_reply(raw["id"], raw["sentiment"], to, self._said_in(parent["root"]), self.said)

    def _said_in(self, root: str) -> List[str]:
        """Что уже сказано в ветке, по порядку."""
        return [p["text"] for p in self.posts.values() if p["root"] == root]

    def _claude_writes(self) -> bool:
        """Запросы к Claude платные, поэтому без живых зрителей посты остаются с готовыми фразами."""
        return bool(self.storyteller and self.storyteller.active and self._watched())

    def _watched(self) -> bool:
        now = time.monotonic()
        return any(until > now for until in self._watching.values())

    @staticmethod
    def _worth_claude(post: Dict[str, Any]) -> bool:
        """Ответу важно, на что он отвечает, а самостоятельный пост хорошо звучит и готовой фразой."""
        return bool(post["parent"] and not post["city"] and not post["purpose"])

    def _above(self, post: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
        """Все посты, под которыми стоит этот, от ближайшего до начала ветки."""
        while post["parent"]:
            post = self.posts[post["parent"]["id"]]
            yield post

    def _release(self, post: Dict[str, Any]) -> None:
        """Слова готовы: пост выходит в ленту."""
        if post["parent"]:
            parent = self.posts[post["parent"]["id"]]
            post["parent"].update(text=parent["text"], replies=parent["replies"])
        self._broadcast({"kind": "post", "post": post.copy(), "above": [
            {key: p[key] for key in ("id", "replies", "thread")} for p in self._above(post)]})

    async def _tell(self) -> None:
        """Раздаёт слова ожидающим постам: от Claude, а если он не успевает или занят, готовые."""
        while True:
            await self._has_waiting.wait()
            while len(self._waiting) > (MAX_WAITING_POSTS if self._claude_writes() else 0):
                self._release(self._waiting.popleft())
            if not self._waiting:
                self._has_waiting.clear()
                continue

            batch: List[Dict[str, Any]] = []
            for post in list(self._waiting)[:MAX_BATCH]:
                # Ответ ждёт, пока у исходного поста появятся окончательные слова
                if post["parent"] and any(p["id"] == post["parent"]["id"] for p in batch):
                    break
                batch.append(post)

            asked = [p for p in batch if self._worth_claude(p)]
            texts = await self.storyteller.write([self._brief(p) for p in asked])
            for post, text in zip(asked, texts):
                if text and text not in self._said_in(post["root"]):
                    post["text"], post["by_claude"] = text, True
                    self._journal.text(post["id"], post["t"], text)
            for post in batch:
                self._waiting.popleft()
                self._release(post)
            if not self._waiting:
                self._has_waiting.clear()

    def _brief(self, post: Dict[str, Any]) -> Dict[str, Any]:
        """
        Что Claude знает об ответе: только его ветку.

        Другие посты города сюда не попадают: иначе разговор о выборах съезжает на чужие темы.
        """
        author, parent = self.agents[post["author_id"]], self.posts[post["parent"]["id"]]
        parent_author = self.agents.get(parent["author_id"])
        root = self.posts[post["root"]]
        hidden = {p["id"] for p in self._waiting}
        said = [p["text"] for p in self.posts.values()
                if p["root"] == root["id"] and p["id"] not in {*hidden, root["id"], parent["id"]}]
        brief = {
            "пол": "женский" if author["gender"] == "female" else "мужской",
            "профессия": JOB_NAMES[author["profession"]],
            "характер": MANNERS[author["manner"]]["speech"],
            "тон": REPLY_TONES[post["sentiment"]],
            "начало_ветки": root["text"],
        }
        person = next((p for p in self._engine.agents if str(p.id) == author["id"]), None) if self._engine else None
        if person and root["about"] in ABOUT_VOTING and self._engine.hall.abstains(person):
            brief["выборы"] = f"Сам никогда не голосует и подписей не ставит. {self._engine.hall.abstains(person)}"
        if parent is not root:
            brief["отвечает_на"] = {"автор": parent_author["name"].split()[0], "текст": parent["text"]}
        if said:
            brief["уже_сказали"] = said[-THREAD_FOR_CLAUDE:]
        return brief

    def _on_read(self, record: Dict[str, Any]) -> None:
        post = self.posts[record["trend_id"]]
        post["read"] += len(record["readers"])
        touched_now = sum(record["readers"].values())
        post["touched"] += touched_now
        self.chronicle.read(post, touched_now)
        if touched_now:
            self.pins.warm(post["root"], touched_now, self.now)
        for reader_id, touched in record["readers"].items():
            what = "scammed" if reader_id in record.get("victims", {}) else "touched" if touched else "read"
            self._remember(reader_id, record, what, post_id=post["id"])
            if touched and post["city"]:
                self._send_to(reader_id, "square")
        self._broadcast({
            "kind": "reach", "id": post["id"], "read": post["read"], "touched": post["touched"],
            "who": [reader_id for reader_id, touched in record["readers"].items() if touched],
        })

    def _send_to(self, agent_id: str, place: str) -> None:
        self._errands[agent_id] = Errand(place, self.now + ERRAND_MIN)

    def _doing(self, agent_id: str) -> str:
        short_day = any(c["code"] == SHORT_DAY for c in self.conditions())
        return activity(self._habits[agent_id].routine, self.now, short_day)

    def _move(self) -> None:
        """Рассылает только тех, кто сменил место, уснул или проснулся."""
        codes = {c["code"] for c in self.conditions()}
        moved = {}
        for agent_id, agent in self.agents.items():
            place = whereabouts(agent, self._habits[agent_id], self.now, codes, self._errands.get(agent_id))
            if place != self.where[agent_id]:
                self.where[agent_id] = moved[agent_id] = place
        if moved:
            self._broadcast({"kind": "move", "to": moved})
        asleep = {agent_id for agent_id, habit in self._habits.items() if activity(habit.routine, self.now) == SLEEP}
        if asleep != self.asleep:
            self.asleep = asleep
            self._broadcast({"kind": "sleep", "asleep": sorted(asleep)})

    def _remember(self, agent_id: str, record: Dict[str, Any], what: str, **details: Any) -> None:
        self.timelines[agent_id].append({
            "what": what,
            "day": record["day"],
            "clock": record["clock"],
            "changes": record["changes"].get(agent_id, {}),
            **details,
        })

    # --- зрители --------------------------------------------------------

    def join(self, visitor: Visitor = OWNER) -> asyncio.Queue:
        viewer: asyncio.Queue = asyncio.Queue(maxsize=VIEWER_QUEUE_SIZE)
        self._viewers[viewer] = visitor
        self._introduce(viewer)
        self._show_gods(but=viewer)
        return viewer

    def watch(self, viewer: asyncio.Queue, alive: bool) -> None:
        """Страница сообщает, открыта ли она на экране и есть ли перед ней человек."""
        if alive and viewer in self._viewers:
            self._watching[viewer] = time.monotonic() + WATCH_SEC
        else:
            self._watching.pop(viewer, None)

    def leave(self, viewer: asyncio.Queue) -> None:
        self._watching.pop(viewer, None)
        if self._viewers.pop(viewer, None):
            self._show_gods()

    def _introduce(self, viewer: asyncio.Queue) -> None:
        """Всё, что нужно странице, чтобы нарисовать мир с нуля."""
        visitor = self._viewers[viewer]
        viewer.put_nowait(self.snapshot())
        viewer.put_nowait(self._you(visitor))
        viewer.put_nowait({"kind": "gods", **self.gods.describe(self._viewers.values())})

    def tell(self, viewer: asyncio.Queue, message: Message) -> None:
        if viewer not in self._viewers:
            return
        if viewer.full():
            # Отставший зритель получит свежий снимок вместо бесконечной очереди
            while not viewer.empty():
                viewer.get_nowait()
            self._introduce(viewer)
        else:
            viewer.put_nowait(message)

    def _broadcast(self, message: Message) -> None:
        for viewer in list(self._viewers):
            self.tell(viewer, message)

    async def _tick(self) -> None:
        while True:
            self._move()
            if self.pins.refresh(self.now, len(self.agents)):
                self._broadcast({"kind": "pins", "posts": self._pinned()})
            if self.waves.refresh(self.now):
                self._broadcast({"kind": "waves", "waves": self._waves()})
            self._broadcast({"kind": "clock", **self.clock()})
            await asyncio.sleep(CLOCK_PERIOD_SEC)

    def conditions(self) -> List[Dict[str, Any]]:
        if not self._engine:
            return []
        return [
            {
                "slot": c.slot, "kind": c.kind, "code": c.code, "title": c.title,
                "until": convert_sim_time_to_human(c.until), "until_day": get_simulation_day(c.until),
                "god": self.authors.get(c.slot),
            }
            for c in self._engine.active_conditions()
        ]

    def writer(self) -> str:
        """Кто сейчас пишет тексты, одной фразой для зрителя."""
        if not self.storyteller:
            return "Тексты собраны из готовых фраз."
        if self.storyteller.problem:
            return f"Тексты собраны из готовых фраз: {self.storyteller.problem}."
        money = self.storyteller.bill
        if self.storyteller.spent_out:
            return f"Предел на Claude в этом сезоне достигнут, дальше готовые фразы. {money}"
        return f"Ответы в ветках пишет Claude, остальное собрано из готовых фраз. {money}"

    def clock(self) -> Dict[str, Any]:
        return {
            "t": round(self.now, 2),
            "day": get_simulation_day(self.now),
            "clock": convert_sim_time_to_human(self.now),
            "paused": not self._playing.is_set(),
            "speed": self.speed,
            "status": self.status,
            "season": {"number": self._season_number(), "days": self._days(),
                       "left": None if self.status == "running" else round(self.break_left)},
            "conditions": self.conditions(),
            "writer": self.writer(),
        }

    def snapshot(self) -> Message:
        hidden = {post["id"] for post in self._waiting}
        return {
            "kind": "snapshot",
            "weather": {code: spec["title"] for code, spec in CATALOG["WEATHER"].items()},
            "laws": {code: spec["title"] for code, spec in CATALOG["LAWS"].items()},
            "camps": {code: camp["title"] for code, camp in CAMPS.items()},
            "hall": self.hall,
            "market": self.market,
            "purchases": list(self.purchases),
            "speeds": SPEEDS,
            "settings": self.tuning.describe(),
            "places": PLACES,
            "where": self.where.copy(),
            "asleep": sorted(self.asleep),
            "clock": self.clock(),
            "pins": self._pinned(),
            "waves": self._waves(),
            "agents": [
                {key: agent[key] for key in ("id", "name", "gender", "profession")}
                for agent in self.agents.values()
            ],
            "posts": [p.copy() for p in list(self.posts.values())[-SNAPSHOT_POSTS:] if p["id"] not in hidden],
        }

    def profile(self, agent_id: str) -> Optional[Dict[str, Any]]:
        agent = self.agents.get(agent_id)
        if not agent:
            return None
        timeline = []
        for item in reversed(self.timelines[agent_id]):
            post = self.posts.get(item.get("post_id"))
            cause = self.posts.get(item.get("because"))
            timeline.append({
                **item,
                "text": post["text"] if post else None,
                "author_id": post["author_id"] if post else None,
                "purpose": post["purpose"] if post else None,
                "cause": {"text": cause["text"], "author_id": cause["author_id"]} if cause else None,
            })
        person = next((p for p in self._engine.agents if str(p.id) == agent_id), None)
        camp = main_camp(person) if person else None
        politics = {"camp": camp, "hint": CAMPS[camp]["hint"], "trust": round(person.trust, 2),
                    "abstains": self._engine.hall.abstains(person)} if person else None
        wish = person.wish if person else None
        return {**agent, "manner": MANNERS[agent["manner"]]["title"], "manner_hint": MANNERS[agent["manner"]]["hint"], "doing": self._doing(agent_id), "politics": politics, "mind": self._mind(person), "care": self._care(person), "timeline": timeline,
                "wish": {"item": wish.item, "shop": self.market[wish.shop]["title"]} if wish else None}

    def _care(self, person: Optional[Person]) -> Optional[Dict[str, Any]]:
        """Скольким человек помог за сезон и что ему самому дали занятие и беседа."""
        if not person:
            return None
        return {"helped": self.chronicle.helped.get(str(person.id), 0) if person.profession in CARE else None,
                "wary": person.wary >= FELT, "calm": person.calm >= FELT}

    def _mind(self, person: Optional[Person]) -> Optional[Dict[str, Any]]:
        """Какая тема зацепила человека в ленте и какие ему надоели."""
        if not person:
            return None
        topic = max(person.hooked, key=person.hooked.get, default=None)
        caught = topic if topic and person.hooked[topic] >= HOOKED else None
        return {"topic": caught, "by": self._cited(str(person.hooked_by.get(caught))) if caught else None,
                "weary": [t for t, level in person.weary.items() if level >= WEARY]}

    def trace(self, post_id: str) -> Optional[Dict[str, Any]]:
        """След поста: что он изменил в каждом читателе и что они после этого сделали."""
        post = self.posts.get(post_id)
        if not post or any(waiting["id"] == post_id for waiting in self._waiting):
            return None
        hidden = {p["id"] for p in self._waiting}
        answered = {p["author_id"] for p in self.posts.values()
                    if p["parent"] and p["parent"]["id"] == post_id and p["id"] not in hidden}
        people = []
        for agent_id, timeline in self.timelines.items():
            read = next((item for item in timeline if item.get("post_id") == post_id and item["what"] in READ_LABELS), None)
            deeds = [{key: item.get(key) for key in ("what", "day", "clock", "item", "virtue", "shop", "price")}
                     for item in timeline if item.get("because") == post_id]
            if read or deeds:
                people.append({"id": agent_id, "what": read["what"] if read else "read", "changes": read["changes"] if read else {},
                               "answered": agent_id in answered, "deeds": deeds})
        people.sort(key=lambda p: (-len(p["deeds"]) - p["answered"], p["what"] == "read"))
        return {"id": post_id, "people": people, "echo": self._echo(post) if post["city"] else None}

    def _echo(self, post: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Как новость города сдвинула тон ленты: доля тревожных и возмущённых постов на её тему до и после."""
        def worried(start: float, end: float) -> Optional[float]:
            tones = [side(p["sentiment"]) for p in self.posts.values()
                     if p["author_id"] and not p["purpose"] and p["topic"] == post["topic"] and start < p["t"] <= end]
            return round(tones.count("Negative") / len(tones), 2) if len(tones) >= 3 else None

        before, after = worried(post["t"] - ECHO_MIN, post["t"]), worried(post["t"], post["t"] + ECHO_MIN)
        return {"before": before, "after": after} if before is not None and after is not None else None

    def agenda(self) -> List[Dict[str, Any]]:
        """Какие законы город просит сейчас и насколько сильно."""
        return agenda(self._engine) if self._engine else []

    def _pinned(self) -> List[Dict[str, Any]]:
        hidden = {post["id"] for post in self._waiting}
        return [self.posts[root].copy() for root in self.pins.pinned if root not in hidden]

    def thread(self, post_id: str) -> List[Dict[str, Any]]:
        """Вся ветка, в которой стоит пост: по порядку разговора, с глубиной каждого ответа."""
        post = self.posts.get(post_id)
        if not post:
            return []
        hidden = {p["id"] for p in self._waiting}
        answers: Dict[str, List[Dict[str, Any]]] = {}
        for p in self.posts.values():
            if p["parent"] and p["root"] == post["root"] and p["id"] not in hidden:
                answers.setdefault(p["parent"]["id"], []).append(p)
        found, ahead = [], [(self.posts[post["root"]], 0)]
        while ahead:
            p, depth = ahead.pop()
            found.append({**p, "depth": depth})
            ahead.extend((answer, depth + 1) for answer in reversed(answers.get(p["id"], [])))
        return found
