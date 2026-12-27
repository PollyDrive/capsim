"""
Person - класс агента симуляции с атрибутами и поведением.
"""

from typing import Any, ClassVar, Dict, List, Optional, TYPE_CHECKING
from uuid import UUID, uuid4
from datetime import datetime, date
from dataclasses import dataclass, field
import random
import os
import math

from ..common.mechanics import MECHANICS
from .trend import side
from . import schedule

if TYPE_CHECKING:
    from ..engine.simulation_engine import SimulationContext


@dataclass
class Person:
    """
    Агент симуляции с динамическими атрибутами и поведением.
    
    Represents an agent with:
    - 12 profession types (ShopClerk, Worker, Developer, etc.)
    - Dynamic attributes (energy, social status, trend receptivity)
    - Social interaction capabilities
    """
    
    # Core attributes
    id: UUID = field(default_factory=uuid4)
    profession: str = ""
    
    # Personal information (REQUIRED for DB)
    first_name: str = ""
    last_name: str = ""
    gender: str = ""
    date_of_birth: Optional[date] = None
    
    # Dynamic attributes (0.0-5.0 scale)
    financial_capability: float = 0.0
    trend_receptivity: float = 0.0
    social_status: float = 0.0
    energy_level: float = 5.0  # Унифицировано с DB: дефолт 5.0
    
    # Time and interaction tracking
    time_budget: float = 2.5  # Унифицировано с DB: дефолт 2.5, NUMERIC(2,1)
    exposure_history: Dict[str, datetime] = field(default_factory=dict)
    interests: Dict[str, float] = field(default_factory=dict)
    circle: List[UUID] = field(default_factory=list)  # чьи посты человек видит чаще, от давних к недавним
    
    # v1.8: Action tracking and cooldowns
    purchases_today: int = 0  # Daily purchase counter
    actions_today: int = 0  # ИСПРАВЛЕНИЕ: Счетчик всех действий в день (лимит 43 согласно ТЗ)
    last_post_ts: Optional[float] = None  # Last post timestamp
    last_selfdev_ts: Optional[float] = None  # Last self-development timestamp
    last_purchase_ts: Dict[str, Optional[float]] = field(default_factory=dict)  # {L1: timestamp, L2: timestamp, L3: timestamp}
    last_attribute_change_ts: Dict[str, Optional[float]] = field(default_factory=dict)  # {attribute_name: timestamp}
    
    # Simulation metadata
    simulation_id: Optional[UUID] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    
    # Восприимчивость, к которой агент возвращается, когда отдыхает от ленты
    baseline_receptivity: Optional[float] = None
    # Привычный достаток: от него считается доход и желание тратить
    baseline_finance: Optional[float] = None
    # Привычный статус: к нему медленно возвращает время
    baseline_status: Optional[float] = None

    # Сколько свободного времени бывает за день: по нему человек решает, есть ли время листать ленту
    day_time: Optional[float] = None

    # Режим сна и работы; без него человек всегда бодр и свободен
    routine: Optional[schedule.Routine] = None
    worked: float = 0.0  # минут с начала смены

    # Что у человека на душе (config/mechanics.yaml)
    feed_mood: float = 0.0  # -1 начитался тревожного, 1 вдохновляющего
    inspiration: float = 0.0  # 0..1, тяга к саморазвитию
    inspired_by: Optional[str] = None  # тема, которая вдохновила
    inspired_post: Optional[UUID] = None  # пост, который вдохновил
    desire: float = 0.0  # 0..1, желание покупать, разбуженное рекламой
    wish: Optional[Any] = None  # чего именно захотелось (capsim.domain.market.Wish)
    greed: Optional[float] = None  # тяга к чужим деньгам; узнаётся, когда человек получает власть
    comfort: Optional[float] = None  # каким достатком человек живёт последние дни: взгляды меняет он, а не зарплата за вечер
    cheated: float = 0.0  # 0..1, обида на мошенников
    wary: float = 0.0  # 0..1, научился распознавать обман
    calm: float = 0.0  # 0..1, плохие посты задевают слабее
    cared: Dict[str, float] = field(default_factory=dict)  # профессия -> когда этот человек помогал в последний раз
    trust: float = 0.0  # доверие мэру, от -1 до 1
    sympathy: Dict[UUID, float] = field(default_factory=dict)  # к кандидатам, за время кампании
    on_mind: Optional[str] = None  # тема, о которой хочется написать
    hooked: Dict[str, float] = field(default_factory=dict)  # 0..1, насколько тема зацепила в ленте
    hooked_by: Dict[str, UUID] = field(default_factory=dict)  # какой пост зацепил последним
    weary: Dict[str, float] = field(default_factory=dict)  # 0..1, насколько тема надоела

    # Склонность профессий к темам; запасной вариант, если карты из БД нет.
    # Синхронизировано с bootstrap.py:affinity_data
    BASE_AFFINITIES: ClassVar[Dict[str, Dict[str, float]]] = {
        "ShopClerk": {"Economic": 3, "Health": 2, "Spiritual": 2, "Conspiracy": 3, "Science": 1, "Culture": 2, "Sport": 2},
        "Worker": {"Economic": 3, "Health": 3, "Spiritual": 2, "Conspiracy": 3, "Science": 1, "Culture": 2, "Sport": 3},
        "Developer": {"Economic": 3, "Health": 2, "Spiritual": 1, "Conspiracy": 2, "Science": 5, "Culture": 3, "Sport": 2},
        "Politician": {"Economic": 5, "Health": 4, "Spiritual": 2, "Conspiracy": 2, "Science": 3, "Culture": 3, "Sport": 2},
        "Blogger": {"Economic": 4, "Health": 4, "Spiritual": 3, "Conspiracy": 4, "Science": 3, "Culture": 5, "Sport": 4},
        "Businessman": {"Economic": 5, "Health": 3, "Spiritual": 2, "Conspiracy": 2, "Science": 3, "Culture": 3, "Sport": 3},
        "Doctor": {"Economic": 3, "Health": 5, "Spiritual": 2, "Conspiracy": 1, "Science": 5, "Culture": 2, "Sport": 3},
        "Teacher": {"Economic": 3, "Health": 4, "Spiritual": 3, "Conspiracy": 2, "Science": 4, "Culture": 4, "Sport": 3},
        "Unemployed": {"Economic": 4, "Health": 3, "Spiritual": 3, "Conspiracy": 4, "Science": 2, "Culture": 3, "Sport": 3},
        "Artist": {"Economic": 2, "Health": 2, "Spiritual": 4, "Conspiracy": 2, "Science": 2, "Culture": 5, "Sport": 2},
        "SpiritualMentor": {"Economic": 2, "Health": 3, "Spiritual": 5, "Conspiracy": 3, "Science": 2, "Culture": 3, "Sport": 2},
        "Philosopher": {"Economic": 3, "Health": 3, "Spiritual": 5, "Conspiracy": 3, "Science": 4, "Culture": 4, "Sport": 1},
        "Student": {"Economic": 2, "Health": 3, "Spiritual": 2, "Conspiracy": 3, "Science": 5, "Culture": 4, "Sport": 4},
        "Artisan": {"Economic": 4, "Health": 2, "Spiritual": 3, "Conspiracy": 2, "Science": 2, "Culture": 5, "Sport": 2},
        "Marketer": {"Economic": 5, "Health": 3, "Spiritual": 1, "Conspiracy": 2, "Science": 3, "Culture": 4, "Sport": 3},
        "Athlete": {"Economic": 2, "Health": 5, "Spiritual": 2, "Conspiracy": 1, "Science": 2, "Culture": 2, "Sport": 5},
        "Fraudster": {"Economic": 4, "Health": 3, "Spiritual": 3, "Conspiracy": 5, "Science": 1, "Culture": 1, "Sport": 1},
        "Journalist": {"Economic": 4, "Health": 3, "Spiritual": 1, "Conspiracy": 4, "Science": 3, "Culture": 4, "Sport": 3},
    }

    def __post_init__(self) -> None:
        if self.baseline_receptivity is None:
            self.baseline_receptivity = float(self.trend_receptivity or 0.0)
        if self.baseline_finance is None:
            self.baseline_finance = float(self.financial_capability or 0.0)
        if self.comfort is None:
            self.comfort = float(self.financial_capability or 0.0)
        if self.baseline_status is None:
            self.baseline_status = float(self.social_status or 0.0)
        if self.day_time is None:
            self.day_time = float(self.time_budget or 0.0)

    # Backward compatibility alias expected by old tests
    @property
    def person_id(self) -> UUID:  # noqa: D401
        return self.id
    
    def doing(self, t: float, short_day: bool = False) -> str:
        """Чем занят: sleep, work, lunch или free (см. schedule)."""
        return schedule.activity(self.routine, t, short_day)

    def awake(self, t: float) -> bool:
        return self.doing(t) != schedule.SLEEP

    def decide_action(self, context: "SimulationContext") -> Optional[str]:
        """
        Принимает решение о следующем действии агента.
        
        Использует формулу:
        score = 0.5 * interest + 0.3 * social_status/5 + 0.2 * random(0-1)
        
        Args:
            context: Контекст симуляции с доступными трендами
            
        Returns:
            Тип действия или None если агент не активен
        """
        if not self.can_perform_action("any", current_time=context.current_time):
            return None
            
        # Получаем threshold из ENV (снижен для более активных агентов)
        threshold = float(os.getenv("DECIDE_SCORE_THRESHOLD", "0.15"))  # Снижен с 0.4 до 0.15
        
        # Проверяем доступные действия и их приоритеты
        possible_actions = ["PublishPostAction"]
        
        for action_type in possible_actions:
            if not self.can_perform_action(action_type, current_time=context.current_time):
                continue
                
            # Выбираем тему на основе интересов и склонностей
            best_topic = self._select_best_topic(context)
            if not best_topic:
                continue
                
            interest_score = self.get_interest_in_topic(best_topic)
            affinity_score = self.get_affinity_for_topic(best_topic)
            
            # Формула принятия решения (улучшенная)
            score = (
                0.4 * interest_score / 5.0 +        # Интерес к теме
                0.3 * self.social_status / 5.0 +    # Социальный статус
                0.2 * self.trend_receptivity / 5.0 + # Восприимчивость к трендам
                0.1 * random.random()                # Случайность
            ) * (affinity_score / 5.0) + 0.1         # Бонус за склонность + базовый бонус
            
            if score >= threshold:
                return action_type
                
        return None
        
    def own_topics(self, affinity_map: Optional[Dict[str, Dict[str, float]]] = None) -> Dict[str, float]:
        """Насколько каждая тема близка человеку самому, без влияния ленты."""
        from capsim.common.topic_mapping import interest_category_to_topics, lookup_by_topic

        profession_affinity = (affinity_map or {}).get(self.profession) or self.BASE_AFFINITIES.get(self.profession, {})
        weights: Dict[str, float] = {}
        for category, interest in self.interests.items():
            for topic in interest_category_to_topics(category):
                # Куб усиливает главный интерес, но оставляет шанс остальным темам
                weights[topic] = max(interest, 0.0) ** 3 * lookup_by_topic(profession_affinity, topic, 2.5)
        return weights

    def choose_topic(self, affinity_map: Optional[Dict[str, Dict[str, float]]] = None) -> str:
        """
        Выбирает тему поста: своя, та, что зацепила в ленте, и реже та, что надоела.

        Returns:
            Код темы из topic_mapping (ECONOMIC, HEALTH, ...)
        """
        weights = {topic: weight * (1 + self._pull(topic)) * (1 - self.weary.get(topic, 0.0) / 2)
                   for topic, weight in self.own_topics(affinity_map).items()}
        if not any(weights.values()):
            return "ECONOMIC"
        if self.on_mind in weights:
            weights[self.on_mind] *= MECHANICS["ON_MIND"]
        return random.choices(list(weights), weights=list(weights.values()))[0]

    def _pull(self, topic: str) -> float:
        """Насколько лента подталкивает писать на эту тему: 0 никак."""
        # Квадрат: пара постов почти не действует, а волна захватывает
        return MECHANICS["TRENDS"]["pull"] * self.hooked.get(topic, 0.0) ** 2 * (1 - self.weary.get(topic, 0.0))

    def lured_by(self, topic: str) -> Optional[UUID]:
        """Какой пост подсказал тему. None, если человек написал бы о ней и сам."""
        pull = self._pull(topic)
        return self.hooked_by.get(topic) if random.random() < pull / (1 + pull) else None

    def tone_shift(self, topic: str) -> float:
        """Насколько состояние человека склоняет его к вдохновляющему (+) или тревожному (-) посту."""
        tone = MECHANICS["TONE"]
        energy = max(-1.0, (float(self.energy_level) - 2.5) / 2.5 - tone["energy_center"])
        usual = max(float(self.baseline_finance or 0.0), 0.5)
        money = (float(self.financial_capability) - usual) / usual - tone["money_center"]
        money_weight = tone["money"] * (2 if topic.upper() == "ECONOMIC" else 1)
        return (
            tone["energy"] * energy
            + money_weight * max(-1.0, min(1.0, money))
            + tone["feed"] * self.feed_mood
        )

    def absorb_ad(self, wish: Any, aligned: bool) -> None:
        """Реклама не радует и не вдохновляет, зато хочется купить."""
        spec = MECHANICS["ADVERTISING"]
        self.desire = min(1.0, self.desire + spec["aligned" if aligned else "other"])
        self.wish = wish

    def absorb_post(self, topic: str, sentiment: str, aligned: bool, post_id: Optional[UUID] = None,
                    spark: float = 0.0) -> None:
        """
        Чужой пост оставляет след: настроение, вдохновение и тему, которая цепляет или уже надоела.

        Args:
            spark: Насколько пост заражает своей темой (0..1)
        """
        self._catch(topic.upper(), aligned, post_id, spark)
        positive = side(sentiment) == "Positive"
        memory = MECHANICS["TONE"]["feed_memory"]
        self.feed_mood = self.feed_mood * memory + (1 - memory) * (1 if positive else self.calm - 1)

        if sentiment in MECHANICS["SHADES"]:  # смешное и возмутительное на охоту к делам не влияют
            return
        spec = MECHANICS["INSPIRATION"]
        push = spec["negative"] if not positive else spec["aligned"] if aligned else spec["other"]
        self.inspiration = max(0.0, min(1.0, self.inspiration + push))
        if positive and aligned:
            self.inspired_by, self.inspired_post = topic.upper(), post_id

    def _catch(self, topic: str, aligned: bool, post_id: Optional[UUID], spark: float) -> None:
        spec, held, weary = MECHANICS["TRENDS"], self.hooked.get(topic, 0.0), self.weary.get(topic, 0.0)
        push = spec["catch" if aligned else "catch_other"] * spark * (1 - weary)
        self.hooked[topic] = held + push * (1 - held)
        self.weary[topic] = min(1.0, weary + spec["tires"] * (1 - weary))
        if post_id and (push >= held or topic not in self.hooked_by):  # запоминается то, что зацепило сильнее
            self.hooked_by[topic] = post_id

    def vent(self, topic: str) -> None:
        """Человек высказался, и тема отпускает."""
        if topic in self.hooked:
            self.hooked[topic] *= MECHANICS["TRENDS"]["vented"]

    def follow(self, author_id: UUID) -> None:
        """Автор попадает в круг; если места нет, забывается самый давний."""
        if author_id == self.id:
            return
        self.unfollow(author_id)
        self.circle.append(author_id)
        del self.circle[:-MECHANICS["FEED"]["circle_max"]]

    def unfollow(self, author_id: UUID) -> None:
        if author_id in self.circle:
            self.circle.remove(author_id)

    def calm_down(self) -> None:
        """Вдохновение и желание покупать со временем проходят, к новому достатку привыкают."""
        self.comfort += (float(self.financial_capability) - self.comfort) * MECHANICS["TONE"]["comfort_pace"]
        self.inspiration *= MECHANICS["INSPIRATION"]["fading"]
        self.desire *= MECHANICS["ADVERTISING"]["fading"]
        self.wary *= MECHANICS["CARE"]["Teacher"]["fades"]
        self.calm *= MECHANICS["CARE"]["SpiritualMentor"]["fades"]
        for feelings, left in ((self.hooked, "holds"), (self.weary, "rest")):
            for topic in feelings:
                feelings[topic] *= MECHANICS["TRENDS"][left]

    def choose_virtue(self) -> str:
        """Выбирает вид саморазвития: education, sport, spiritual или art."""
        habits = MECHANICS["VIRTUE_HABITS"].get(self.profession, {})
        weights = {
            name: max(self.interests.get(spec["interest"], 2.5), 0.1) ** 2
            * habits.get(name, 1.0)
            * (MECHANICS["VIRTUE_INSPIRED"] if self.inspired_by in spec["topics"] else 1.0)
            for name, spec in MECHANICS["VIRTUES"].items()
        }
        return random.choices(list(weights), weights=list(weights.values()))[0]

    def _select_best_topic(self, context: "SimulationContext") -> Optional[str]:
        """Выбирает тему для поста на основе интересов."""
        return self.choose_topic(getattr(context, "affinity_map", None))
        
    def update_state(self, changes: Dict[str, float]) -> None:
        """
        Обновляет состояние агента на основе внешних воздействий.
        
        Args:
            changes: Словарь изменений {attribute: delta}
        """
        for attribute, delta in changes.items():
            if hasattr(self, attribute):
                raw_value = getattr(self, attribute)
                if raw_value is None:
                    continue  # Пропускаем None значения
                current_value = float(raw_value)  # Конвертируем Decimal в float
                
                # Применяем ограничения по диапазону
                if attribute in ["energy_level", "financial_capability", 
                               "trend_receptivity", "social_status"]:
                    new_value = max(0.0, min(5.0, current_value + delta))
                    # ИСПРАВЛЕНИЕ: Защита от NaN
                    if math.isnan(new_value) or math.isinf(new_value):
                        new_value = current_value
                elif attribute == "time_budget":
                    # Без шага 0.5: иначе пост (-0.15) и покупка (-0.10) не тратят время вовсе
                    new_value = round(max(0.0, min(5.0, current_value + delta)), 2)
                    # ИСПРАВЛЕНИЕ: Защита от NaN
                    if math.isnan(new_value) or math.isinf(new_value):
                        new_value = current_value
                else:
                    new_value = current_value + delta
                    # ИСПРАВЛЕНИЕ: Защита от NaN
                    if math.isnan(new_value) or math.isinf(new_value):
                        new_value = current_value
                    
                setattr(self, attribute, new_value)
        
    def can_perform_action(self, action_type: str, current_time: float | None = None) -> bool:
        """
        Проверяет возможность выполнения действия согласно ТЗ v1.9.
        
        Args:
            action_type: Тип действия для проверки
            current_time: Текущее время симуляции
            
        Returns:
            True если действие возможно
        """
        # ИСПРАВЛЕНИЕ: Проверка лимита действий в день (20 для более реалистичной активности)
        if self.actions_today >= 20:
            return False
            
        if current_time is not None and not self.awake(current_time):
            return False
        
        # Базовые проверки для любого действия
        if action_type == "any":
            return self.energy_level > 0 and self.time_budget > 0
            
        # Проверки для конкретных действий
        if action_type == "PublishPostAction":
            return (
                self.energy_level >= 0.5 and
                self.time_budget >= 0.5 and  # Снижено с 1 до 0.5
                self.trend_receptivity >= 0.01
            )
            
        return False
    
    def apply_effects(self, effects: Dict[str, float]) -> None:
        """
        Применяет эффекты действия к атрибутам агента.
        
        Args:
            effects: Словарь эффектов {attribute: delta}
        """
        for attribute, delta in effects.items():
            if hasattr(self, attribute):
                raw_value = getattr(self, attribute)
                if raw_value is None:
                    continue  # Пропускаем None значения
                current_value = float(raw_value)  # Конвертируем Decimal в float
                
                # ИСПРАВЛЕНИЕ: Защита от NaN в входных данных
                if math.isnan(current_value) or math.isnan(delta):
                    continue
                
                # Применяем ограничения по диапазону
                if attribute in ["energy_level", "financial_capability", 
                               "trend_receptivity", "social_status"]:
                    new_value = max(0.0, min(5.0, current_value + delta))
                    # ИСПРАВЛЕНИЕ: Защита от NaN
                    if math.isnan(new_value) or math.isinf(new_value):
                        new_value = current_value
                elif attribute == "time_budget":
                    # Без шага 0.5: иначе пост (-0.15) и покупка (-0.10) не тратят время вовсе
                    new_value = round(max(0.0, min(5.0, current_value + delta)), 2)
                    # ИСПРАВЛЕНИЕ: Защита от NaN
                    if math.isnan(new_value) or math.isinf(new_value):
                        new_value = current_value
                else:
                    new_value = current_value + delta
                    # ИСПРАВЛЕНИЕ: Защита от NaN
                    if math.isnan(new_value) or math.isinf(new_value):
                        new_value = current_value
                    
                setattr(self, attribute, new_value)
    
    def next_action_time(self, t: float, short_day: bool = False) -> float:
        """Когда заняться следующим делом, чтобы свободного времени хватило до отбоя."""
        from capsim.common.settings import action_config

        pace = action_config.day_pace
        actions_left = max(0.0, self.time_budget - pace["time_reserve"]) / pace["average_action_time"]
        return schedule.next_action(self.profession, self.routine, t, actions_left, pace["min_interval"], short_day)

    def can_post(self, current_time: float) -> bool:
        """Проверяет возможность публикации поста (cooldown + ресурсы) согласно ТЗ v1.9."""
        from capsim.common.settings import action_config

        # Проверка cooldown согласно ТЗ v1.9
        if self.last_post_ts is not None:
            cooldown_passed = current_time - self.last_post_ts >= action_config.cooldowns["POST_MIN"]
            if not cooldown_passed:
                return False
        
        # Проверки ресурсов согласно ТЗ v1.9
        return (
            self.energy_level >= 0.3 and
            self.time_budget >= 0.5 and
            self.trend_receptivity > 0
        )
    
    def can_self_dev(self, current_time: float) -> bool:
        """Проверяет возможность саморазвития (cooldown + ресурсы) согласно ТЗ v1.9."""
        from capsim.common.settings import action_config

        # Проверка cooldown согласно ТЗ v1.9
        if self.last_selfdev_ts is not None:
            cooldown_passed = current_time - self.last_selfdev_ts >= action_config.cooldowns["SELF_DEV_MIN"]
            if not cooldown_passed:
                return False
        
        # Проверки ресурсов согласно ТЗ v1.9
        return self.time_budget >= 0.8  # Согласно ТЗ v1.9 (time_cost = -0.80)
    
    def can_purchase(self, current_time: float, level: str) -> bool:
        """Проверяет возможность покупки определенного уровня согласно ТЗ v1.9."""
        from capsim.common.settings import action_config

        # ИСПРАВЛЕНИЕ: Добавляем cooldown для покупок (30 минут между покупками)
        if level in self.last_purchase_ts and self.last_purchase_ts[level] is not None:
            cooldown_passed = current_time - self.last_purchase_ts[level] >= 30.0  # 30 минут cooldown
            if not cooldown_passed:
                return False

        # Проверка дневного лимита согласно ТЗ v1.8
        max_purchases = action_config.limits["MAX_PURCHASES_DAY"]
        if self.purchases_today >= max_purchases:
            return False
        
        # Проверка финансовых порогов согласно ТЗ v1.9
        effects = action_config.effects["PURCHASE"][level]
        cost_range = effects["cost_range"]
        # ИСПРАВЛЕНИЕ: Используем минимальную стоимость как порог - агент может попробовать купить, если может позволить минимум
        min_cost = cost_range[0]
        
        return self.financial_capability >= min_cost
        
    def get_interest_in_topic(self, topic: str) -> float:
        """
        Возвращает уровень интереса к теме.
        
        Args:
            topic: Тема для проверки (Economic, Health, etc.)
            
        Returns:
            Уровень интереса (0.0-5.0)
        """
        # Используем централизованный маппинг
        from capsim.common.topic_mapping import topic_to_interest_category
        
        try:
            interest_category = topic_to_interest_category(topic)
        except KeyError:
            interest_category = "Economics"  # Fallback
        return self.interests.get(interest_category, 2.5)  # Дефолт средний интерес
        
    def get_affinity_for_topic(self, topic: str, context: "SimulationContext" = None) -> float:
        """
        Возвращает коэффициент склонности к теме на основе профессии.
        
        Args:
            topic: Тема (Economic, Health, Spiritual, etc.)
            context: Контекст симуляции с данными из БД (приоритет)
            
        Returns:
            Коэффициент склонности (1-5)
        """
        from capsim.common.topic_mapping import lookup_by_topic

        # ПРИОРИТЕТ 1: Использовать данные из БД через контекст
        if context and hasattr(context, 'affinity_map') and context.affinity_map:
            profession_affinities = context.affinity_map.get(self.profession, {})
            if profession_affinities:
                affinity_value = lookup_by_topic(profession_affinities, topic, 2.5)
                # Логируем использование БД данных для отладки
                import logging
                logger = logging.getLogger(__name__)
                logger.debug(f"Using DB affinity: {self.profession}-{topic} = {affinity_value}")
                return affinity_value
        # ПРИОРИТЕТ 2: Fallback - hardcoded данные (синхронизированы с bootstrap.py)
        profession_affinities = self.BASE_AFFINITIES.get(self.profession, {})
        fallback_value = lookup_by_topic(profession_affinities, topic, 2.5)
        
        # Логируем использование fallback данных для отладки
        import logging
        logger = logging.getLogger(__name__)
        logger.debug(f"Using fallback affinity: {self.profession}-{topic} = {fallback_value}")
        return fallback_value
        
    @classmethod
    def create_random_agent(
        cls,
        profession: str,
        simulation_id: UUID,
        ranges_map: Optional[Dict[str, Dict[str, tuple]]] = None,
    ) -> "Person":
        """
        Создает случайного агента с заданной профессией СТРОГО СОГЛАСНО ТЗ.
        
        Args:
            profession: Профессия агента (один из 12 из ТЗ)
            simulation_id: ID симуляции
            ranges_map: Карта диапазонов атрибутов, загруженная из БД (agents_profession)
            
        Returns:
            Новый экземпляр Person с русскими именами и правильными атрибутами
        """
        # РУССКИЕ ИМЕНА согласно полу
        russian_names = {
            "male": {
                "first_names": ["Александр", "Алексей", "Андрей", "Антон", "Артём", "Владимир", "Дмитрий", 
                               "Евгений", "Игорь", "Иван", "Максим", "Михаил", "Николай", "Павел", "Сергей"],
                "last_names": ["Иванов", "Петров", "Сидоров", "Смирнов", "Кузнецов", "Попов", "Волков", 
                              "Соколов", "Лебедев", "Козлов", "Новиков", "Морозов", "Борисов", "Романов"]
            },
            "female": {
                "first_names": ["Анна", "Елена", "Мария", "Наталья", "Ольга", "Светлана", "Татьяна", 
                               "Ирина", "Екатерина", "Юлия", "Людмила", "Галина", "Марина", "Дарья", "Алла"],
                "last_names": ["Иванова", "Петрова", "Сидорова", "Смирнова", "Кузнецова", "Попова", "Волкова", 
                              "Соколова", "Лебедева", "Козлова", "Новикова", "Морозова", "Борисова", "Романова"]
            }
        }
        
        # Генерируем пол и соответствующие имена
        gender = random.choice(["male", "female"])
        first_name = random.choice(russian_names[gender]["first_names"])
        last_name = random.choice(russian_names[gender]["last_names"])
        
        # Генерируем дату рождения (возраст 18-65 лет согласно ТЗ)
        current_year = datetime.now().year
        birth_year = random.randint(current_year - 65, current_year - 18)
        birth_month = random.randint(1, 12)
        birth_day = random.randint(1, 28)  # Безопасный день для всех месяцев
        birth_date = date(birth_year, birth_month, birth_day)

        # Берём диапазоны из БД (agents_profession) если переданы
        if ranges_map is None or profession not in ranges_map:
            raise ValueError(
                f"Диапазоны для профессии '{profession}' не найдены. Убедитесь, что таблица agents_profession заполнена."
            )
        ranges = ranges_map[profession]

        # ИНТЕРЕСЫ ПО ПРОФЕССИЯМ из ТЗ (таблица интересов)
        interest_ranges = {
            "ShopClerk": {
                "Economics": (4.59, 5.0), "Wellbeing": (0.74, 1.34), "Spirituality": (0.64, 1.24),
                "Knowledge": (1.15, 1.75), "Creativity": (1.93, 2.53), "Society": (2.70, 3.30)
            },
            "Worker": {
                "Economics": (3.97, 4.57), "Wellbeing": (1.05, 1.65), "Spirituality": (1.86, 2.46),
                "Knowledge": (1.83, 2.43), "Creativity": (0.87, 1.47), "Society": (0.69, 1.29)
            },
            "Developer": {
                "Economics": (1.82, 2.42), "Wellbeing": (1.15, 1.75), "Spirituality": (0.72, 1.32),
                "Knowledge": (4.05, 4.65), "Creativity": (2.31, 2.91), "Society": (1.59, 2.19)
            },
            "Politician": {
                "Economics": (0.51, 1.11), "Wellbeing": (1.63, 2.23), "Spirituality": (0.32, 0.92),
                "Knowledge": (2.07, 2.67), "Creativity": (1.73, 2.33), "Society": (3.57, 4.17)
            },
            "Blogger": {
                "Economics": (1.32, 1.92), "Wellbeing": (1.01, 1.61), "Spirituality": (1.20, 1.80),
                "Knowledge": (1.23, 1.83), "Creativity": (3.27, 3.87), "Society": (2.43, 3.03)
            },
            "Businessman": {
                "Economics": (4.01, 4.61), "Wellbeing": (0.76, 1.36), "Spirituality": (0.91, 1.51),
                "Knowledge": (1.35, 1.95), "Creativity": (2.04, 2.64), "Society": (2.42, 3.02)
            },
            "SpiritualMentor": {
                "Economics": (0.62, 1.22), "Wellbeing": (2.04, 2.64), "Spirituality": (3.86, 4.46),
                "Knowledge": (2.11, 2.71), "Creativity": (2.12, 2.72), "Society": (1.95, 2.55)
            },
            "Philosopher": {
                "Economics": (1.06, 1.66), "Wellbeing": (2.22, 2.82), "Spirituality": (3.71, 4.31),
                "Knowledge": (3.01, 3.61), "Creativity": (2.21, 2.81), "Society": (1.80, 2.40)
            },
            "Unemployed": {
                "Economics": (0.72, 1.32), "Wellbeing": (1.38, 1.98), "Spirituality": (3.69, 4.29),
                "Knowledge": (2.15, 2.75), "Creativity": (2.33, 2.93), "Society": (2.42, 3.02)
            },
            "Teacher": {
                "Economics": (1.32, 1.92), "Wellbeing": (2.16, 2.76), "Spirituality": (1.40, 2.00),
                "Knowledge": (3.61, 4.21), "Creativity": (1.91, 2.51), "Society": (2.24, 2.84)
            },
            "Artist": {
                "Economics": (0.86, 1.46), "Wellbeing": (0.91, 1.51), "Spirituality": (2.01, 2.61),
                "Knowledge": (1.82, 2.42), "Creativity": (3.72, 4.32), "Society": (1.94, 2.54)
            },
            "Doctor": {
                "Economics": (1.02, 1.62), "Wellbeing": (3.97, 4.57), "Spirituality": (1.37, 1.97),
                "Knowledge": (2.01, 2.61), "Creativity": (1.58, 2.18), "Society": (2.45, 3.05)
            },
            "Student": {
                "Economics": (0.90, 1.50), "Wellbeing": (1.80, 2.40), "Spirituality": (1.00, 1.60),
                "Knowledge": (3.80, 4.40), "Creativity": (2.60, 3.20), "Society": (2.80, 3.40)
            },
            "Artisan": {
                "Economics": (2.60, 3.20), "Wellbeing": (1.20, 1.80), "Spirituality": (1.80, 2.40),
                "Knowledge": (1.50, 2.10), "Creativity": (3.80, 4.40), "Society": (1.20, 1.80)
            },
            "Marketer": {
                "Economics": (3.60, 4.20), "Wellbeing": (1.20, 1.80), "Spirituality": (0.40, 1.00),
                "Knowledge": (2.00, 2.60), "Creativity": (3.00, 3.60), "Society": (2.60, 3.20)
            },
            "Athlete": {
                "Economics": (0.80, 1.40), "Wellbeing": (4.20, 4.80), "Spirituality": (0.90, 1.50),
                "Knowledge": (1.00, 1.60), "Creativity": (0.90, 1.50), "Society": (3.20, 3.80)
            },
            "Fraudster": {
                "Economics": (3.00, 3.60), "Wellbeing": (1.00, 1.60), "Spirituality": (1.50, 2.10),
                "Knowledge": (0.80, 1.40), "Creativity": (1.20, 1.80), "Society": (4.00, 4.60)
            },
            "Journalist": {
                "Economics": (2.60, 3.20), "Wellbeing": (1.40, 2.00), "Spirituality": (0.80, 1.40),
                "Knowledge": (3.10, 3.70), "Creativity": (2.60, 3.20), "Society": (4.00, 4.60)
            }
        }
        
        # Генерируем интересы согласно профессии
        profession_interests = interest_ranges[profession]
        base_interests = {}
        for interest_name, (min_val, max_val) in profession_interests.items():
            base_interests[interest_name] = round(random.uniform(min_val, max_val), 3)
        
        # Генерируем атрибуты с округлением до 3 знаков
        return cls(
            profession=profession,
            simulation_id=simulation_id,
            first_name=first_name,
            last_name=last_name,
            gender=gender,
            date_of_birth=birth_date,
            financial_capability=round(random.uniform(*ranges["financial_capability"]), 3),
            social_status=round(random.uniform(*ranges["social_status"]), 3),
            trend_receptivity=round(random.uniform(*ranges["trend_receptivity"]), 3),
            energy_level=round(random.uniform(*ranges["energy_level"]), 3),
            time_budget=float(round(random.uniform(*ranges["time_budget"]) * 2) / 2),  # Округление до 0.5, принудительно float
            interests=base_interests
        ) 

    def decide_action_v18(self, trend, current_time: float, short_day: bool = False):
        """
        v1.8 алгоритм принятия решений с новыми действиями.
        
        Args:
            trend: Текущий тренд
            current_time: Текущее время симуляции
            
        Returns:
            Объект Action или None
        """
        import random
        from capsim.simulation.actions.factory import ACTION_FACTORY
        
        try:
            from capsim.common.settings import action_config
        except ImportError:
            # Fallback если config недоступен
            class FallbackConfig:
                shop_weights = {"Developer": 1.0, "Teacher": 0.9, "Worker": 0.8}
            action_config = FallbackConfig()
        
        actions = []
        doing = self.doing(current_time, short_day)
        if doing == schedule.SLEEP:
            return None
        
        # POST logic - согласно ТЗ v1.8
        if self.can_post(current_time):
            if trend and hasattr(trend, 'calculate_current_virality'):
                virality = trend.calculate_current_virality()
                # ИСПРАВЛЕНИЕ: Защита от NaN и деления на ноль
                if math.isnan(virality) or math.isinf(virality) or self.trend_receptivity == 0:
                    post_score = 0.3
                else:
                    post_score = (
                        virality * (self.trend_receptivity + 0.5) / 35  # Уменьшаем с 25 до 35 для снижения веса постов
                        * (1 + self.social_status / 10)  # Согласно ТЗ
                    )
            else:
                post_score = 0.3  # Возвращаем исходный базовый score для постов
            actions.append(("Post", post_score))
        
        # Чем меньше осталось от привычного достатка, тем реже человек тратит
        thrift = min(1.0, self.financial_capability / self.baseline_finance) ** 2 if self.baseline_finance else 1.0

        # PURCHASE logic (L1/L2/L3) - согласно ТЗ v1.8
        # На смене остаётся только лента, в обед можно и в магазин
        shopping = self.routine is None or (doing != schedule.WORK and schedule.shops_open(current_time))
        for level in ["L1", "L2", "L3"] if shopping else []:
            if self.can_purchase(current_time, level):
                # Умеренно увеличиваем вес дешевых покупок (L1), оставляем низкий для дорогих (L2, L3)
                if level == "L1":
                    base_score = 0.125  # Умеренное увеличение для дешевых покупок
                elif level == "L2":
                    base_score = 0.08  # Снижаем для средних покупок
                else:  # L3
                    base_score = 0.05  # Снижаем для дорогих покупок
                
                score = base_score * getattr(action_config, 'shop_weights', {}).get(self.profession, 1.0) * thrift
                if self.wish is None or self.wish.level == level:
                    score *= 1 + MECHANICS["ADVERTISING"]["weight"] * self.desire
                if self.routine:
                    score *= MECHANICS["SHOPS"]["eagerness"]
                if trend and hasattr(trend, 'topic') and trend.topic.upper() == "ECONOMIC":
                    score *= 1.2  # Согласно ТЗ
                actions.append((f"Purchase_{level}", score))
        
        # SELF_DEV logic - согласно ТЗ v1.8
        if doing == schedule.FREE and self.can_self_dev(current_time):
            # Увеличиваем базовый вес саморазвития и делаем его менее зависимым от энергии
            base_score = 0.4  # Увеличиваем базовый вес саморазвития
            energy_factor = max(0.3, 1 - self.energy_level / 5)  # Минимум 0.3 даже при высокой энергии
            score = base_score * energy_factor * (1 + MECHANICS["INSPIRATION"]["weight"] * self.inspiration)
            actions.append(("SelfDev", score))
        
        # Weighted selection согласно ТЗ
        if not actions or not any(s for _, s in actions):
            return None
            
        names = [n for n, _ in actions]
        weights = [s for _, s in actions]
        
        # Если все веса нулевые, возвращаем None
        if sum(weights) == 0:
            if random.random() < 0.1:  # 10% шанс случайного действия
                actions = ['Post', 'Purchase_L1', 'SelfDev']
                return random.choice(actions)
            return None
            
        selected = random.choices(names, weights=weights)[0]
        
        # Логируем выбор действия для отладки
        import logging
        logger = logging.getLogger(__name__)
        logger.info(f"Agent {self.id} ({self.profession}) chose action: {selected} from {names} with weights {weights}")
        
        # Возвращаем имя действия как строку
        return selected