"""
Events - классы событий для дискретно-событийной симуляции CAPSIM.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, Optional, TYPE_CHECKING
from uuid import UUID, uuid4
from dataclasses import dataclass
import json
import logging
import math
from enum import IntEnum
import sys
import random

from ..common.mechanics import MECHANICS
from .feed import missed, notices, reading_cost, show
from . import schedule
from .trend import side

if TYPE_CHECKING:
    from .person import Person
    from .trend import Trend
    from ..engine.simulation_engine import SimulationEngine

logger = logging.getLogger(__name__)


def should_save_attribute_change(attribute_name: str, delta: float, reason: str) -> bool:
    """
    Определяет, стоит ли сохранять изменение атрибута в историю.
    Фильтрует незначительные изменения для предотвращения лавины событий.
    """
    # Ужесточенные пороги для сохранения изменений
    min_thresholds = {
        "energy_level": 0.5,        # Только очень значительные изменения энергии
        "financial_capability": 0.4, # Только очень значительные финансовые изменения
        "social_status": 0.4,       # Только очень значительные изменения статуса
        "trend_receptivity": 0.6,   # Только очень значительные изменения восприимчивости
        "time_budget": 0.8          # Только очень значительные изменения времени
    }
    
    # Особые случаи для определенных причин
    if reason == "EnergyRecovery":
        # Для восстановления сохраняем только с вероятностью 2%
        return random.random() < 0.02
    
    if reason.startswith("Purchase"):
        # Для покупок сохраняем только значительные изменения или с вероятностью 3%
        return abs(delta) >= min_thresholds.get(attribute_name, 0.4) or random.random() < 0.03
    
    if reason in ["SelfDevAction", "TrendInfluence"]:
        # Для саморазвития и трендов сохраняем только значительные изменения или с вероятностью 5%
        return abs(delta) >= min_thresholds.get(attribute_name, 0.4) or random.random() < 0.05
    
    # По умолчанию сохраняем только очень значительные изменения
    return abs(delta) >= min_thresholds.get(attribute_name, 0.4)


class EventPriority(IntEnum):
    """Event priority levels for v1.8 priority queue system."""
    SYSTEM = 100       # WakeUpEvent, PaydayEvent, SaveDailyTrendEvent - highest priority
    AGENT_ACTION = 50  # PublishPost, Purchase, SelfDev actions
    TREND = 30         # TrendInfluenceEvent - social influence processing
    ENERGY_RECOVERY = 20  # EnergyRecoveryEvent - lower priority than agent actions
    LAW = 15           # LawEvent - external law changes
    WEATHER = 10       # WeatherEvent - external weather changes
    LOW = 0            # Default/fallback priority


@dataclass
class BaseEvent(ABC):
    """
    Базовый класс для всех событий симуляции.
    """
    event_id: UUID
    priority: int
    timestamp: float  # simulation time in minutes
    timestamp_real: Optional[float] = None  # real wall-clock timestamp for realtime mode
    
    def __init__(self, priority: int, timestamp: float, timestamp_real: Optional[float] = None):
        self.event_id = uuid4()
        self.priority = priority
        self.timestamp = timestamp
        self.timestamp_real = timestamp_real
    
    @abstractmethod
    def process(self, engine: "SimulationEngine") -> None:
        """
        Обрабатывает событие в контексте симуляции.
        
        Args:
            engine: SimulationEngine instance
        """
        pass


class PublishPostAction(BaseEvent):
    """Событие публикации поста агентом."""
    
    def __init__(self, agent_id: UUID, topic: str, timestamp: float, trigger_trend_id: Optional[UUID] = None,
                 tone: float = 0.0):
        super().__init__(EventPriority.AGENT_ACTION, timestamp)
        self.agent_id = agent_id
        self.topic = topic
        self.trigger_trend_id = trigger_trend_id
        self.speech: Optional[str] = None  # готовые слова, если их важно сохранить
        self.purpose: Optional[str] = None
        self.sentiment: Optional[str] = None  # заранее известный тон
        self.tone = tone  # повод, который сдвигает тон: 0.4 = +40 п.п. к вдохновляющему
        self.boost = 0.0  # прибавка к виральности
        self.ad: Optional[str] = None  # лавка, которую рекламирует пост
        self.because: Optional[UUID] = None  # пост, который подсказал тему
        self.created_trend: Optional["Trend"] = None  # заполняется, если пост вышел
        
    def _spark(self, engine: "SimulationEngine", trend: "Trend") -> float:
        """Насколько пост заразит своей темой: подхваченный слабее исходного, свой изредка попадает в точку."""
        spec = MECHANICS["TRENDS"]
        source = engine.active_trends.get(str(trend.parent_trend_id or self.because))
        if source:
            return max(spec["spark"], source.spark * spec["passed"])
        shade = MECHANICS["SHADES"].get(trend.sentiment, {}).get("hit", 1.0)
        hit = spec["hit"] * shade * (trend.base_virality_score / 3.0) ** 2
        return 1.0 if random.random() < hit else spec["spark"]

    def process(self, engine: "SimulationEngine") -> None:
        """
        Обрабатывает публикацию поста.
        
        1. Проверяет ограничения агента (энергия, время)
        2. Применяет затраты энергии (v2.0)
        3. Создает новый тренд через TrendProcessor
        4. Обновляет состояние агента
        5. Запускает распространение влияния
        """
        # Найти агента
        agent = None
        for person in engine.agents:
            if person.id == self.agent_id:
                agent = person
                break
                
        if not agent:
            logger.warning(json.dumps({
                "event": "agent_not_found",
                "agent_id": str(self.agent_id),
                "timestamp": self.timestamp
            }))
            return
            
        if not agent.awake(self.timestamp):
            return  # собирался написать, но уснул

        # Проверить возможность действия согласно ТЗ v1.8
        if not agent.can_post(self.timestamp):
            logger.info(json.dumps({
                "event": "action_rejected",
                "agent_id": str(self.agent_id),
                "reason": "insufficient_resources",
                "energy": agent.energy_level,
                "time_budget": agent.time_budget,
                "trend_receptivity": agent.trend_receptivity,
                "timestamp": self.timestamp,
                "day_time": self.timestamp % 1440
            }, default=str))
            return
        
        # Публикация стоит сил и времени. Статус автор получает позже, от читателей
        from ..common.settings import action_config
        cost = action_config.effects["POST"]
        agent.apply_effects({name: cost[name] for name in ("energy_level", "time_budget")})

        # Создать новый тренд
        from ..domain.trend import Trend, CoverageLevel
        import random
        
        # ИСПРАВЛЕНИЕ: Более реалистичная базовая виральность
        # Базовая виральность зависит от социального статуса агента и его экспертизы в теме
        # Создаем простой контекст для передачи affinity_map
        simple_context = type('SimpleContext', (), {
            'affinity_map': getattr(engine, 'affinity_map', {})
        })()
        topic_affinity = agent.get_affinity_for_topic(self.topic, simple_context)
        expertise_bonus = (topic_affinity / 5.0) * 0.5  # Бонус до 0.5
        
        base_virality = min(3.0,  # Максимум 3.0 для базовой виральности
            (agent.social_status * 0.4) +  # Социальный статус влияет на виральность
            (agent.trend_receptivity * 0.3) +  # Восприимчивость к трендам
            expertise_bonus +  # Бонус за экспертизу в теме
            0.5  # Базовый минимум
        )
        
        base_virality = min(5.0, base_virality + self.boost)

        # Уровень охвата теперь зависит от социального статуса (v1.10 tweak)
        if agent.social_status >= 4.0:
            coverage = CoverageLevel.HIGH.value
        elif agent.social_status < 1.5:  # Low при низком статусе
            coverage = CoverageLevel.LOW.value
        else:
            coverage = CoverageLevel.MIDDLE.value  # Middle по умолчанию
        if self.ad and coverage == CoverageLevel.LOW.value:
            coverage = CoverageLevel.MIDDLE.value  # показы куплены

        # Влияние тратится на привлечение внимания; вернуть его могут читатели
        agent.apply_effects({"social_status": -MECHANICS["ATTENTION_COST"][coverage]})
        if agent.on_mind == self.topic.upper():
            agent.on_mind = None
        agent.vent(self.topic.upper())
            
        # Ответом считается только пост, написанный после прочтения чужого.
        # Совпадение темы само по себе веткой не является.
        parent_trend_id = self.trigger_trend_id
        
        parent = engine.active_trends.get(str(parent_trend_id)) if parent_trend_id else None
        sentiment = self.sentiment or engine.choose_sentiment(self.topic, agent, parent, self.tone)
        if parent and parent.originator_id:
            agent.follow(parent.originator_id)  # на кого ответил, того и видишь чаще
        
        new_trend = Trend.create_from_action(
            topic=self.topic,
            originator_id=self.agent_id,
            simulation_id=agent.simulation_id,
            base_virality=base_virality,
            coverage_level=coverage,
            parent_id=parent_trend_id,  # ИСПРАВЛЕНИЕ: Используем parent_trend_id
            sentiment=sentiment
        )
        new_trend.speech, new_trend.purpose, new_trend.ad = self.speech, self.purpose, self.ad
        # Обмануть можно только своим постом: в ответах и речах мошенник пишет как все
        if agent.profession in MECHANICS["FRAUD"]["professions"] and not parent_trend_id and not self.purpose:
            new_trend.purpose = "scam"
            new_trend.sentiment = side(sentiment)  # приманка обещает или пугает
        
        new_trend.spark = self._spark(engine, new_trend)
        new_trend.reply_boost = MECHANICS["SHADES"].get(new_trend.sentiment, {}).get("replies", 1.0)
        new_trend.posted_at = self.timestamp
        if parent and parent.originator_id != self.agent_id:
            new_trend.answers_to = parent.originator_id
        # Добавить тренд в активные тренды
        engine.active_trends[str(new_trend.trend_id)] = new_trend
        self.created_trend = new_trend
        
        # ИСПРАВЛЕНИЕ: Сохранить тренд в базу данных
        engine.add_to_batch_update({
            "type": "trend_creation",
            "trend_id": new_trend.trend_id,
            "simulation_id": new_trend.simulation_id,
            "topic": new_trend.topic,
            "originator_id": new_trend.originator_id,
            "base_virality_score": new_trend.base_virality_score,
            "coverage_level": new_trend.coverage_level,
            "sentiment": new_trend.sentiment,
            "parent_trend_id": new_trend.parent_trend_id,
            "timestamp": self.timestamp
        })
        
        # v1.9: Убираем мгновенные эффекты для автора согласно ТЗ v1.9
        # Эффекты будут применены через PostEffect систему в TrendInfluenceEvent
        
        # v1.9: Обновляем только cooldown и tracking атрибуты
        agent.last_post_ts = self.timestamp
        agent.actions_today += 1  # ИСПРАВЛЕНИЕ: Увеличиваем счетчик всех действий
        
        # v2.0: Отслеживаем изменение социального статуса для экономической модели
        try:
            from ..common.economic_balance import economic_balance_manager
            # Пост дает небольшой бонус к социальному статусу
            economic_balance_manager.track_status_change(agent, 0.05)
        except ImportError:
            pass
        
        # Добавить в batch обновления (только tracking атрибуты)
        engine.add_to_batch_update({
            "type": "person_state",
            "id": self.agent_id,
            "last_post_ts": agent.last_post_ts,  # v1.9: Время последнего поста
            "reason": "PublishPostAction",
            "timestamp": self.timestamp
        })
        
        # Записываем метрики
        from ..common.metrics import record_action
        record_action("Post", "", agent.profession)
        
        # Запланировать распространение влияния тренда только если тренд успешно создан
        if new_trend and new_trend.trend_id:
            influence_event = TrendInfluenceEvent(
                timestamp=self.timestamp + 5.0,  # Через 5 минут
                trend_id=new_trend.trend_id
            )
            engine.add_event(influence_event, EventPriority.TREND, influence_event.timestamp)
        
        logger.info(json.dumps({
            "event": "post_published",
            "agent_id": str(self.agent_id),
            "trend_id": str(new_trend.trend_id),
            "topic": self.topic,
            "virality": base_virality,
            "coverage": coverage,
            "timestamp": self.timestamp
        }, default=str))

        # Тренд будет сохранен в batch commit


class EnergyRecoveryEvent(BaseEvent):
    """Event для восстановления энергии агентов."""

    INTERVAL_MIN = 20.0
    
    def __init__(self, timestamp: float):
        super().__init__(EventPriority.ENERGY_RECOVERY, timestamp)
    
    def process(self, engine: "SimulationEngine") -> None:
        """Execute energy recovery for all agents."""
        work, short_day = MECHANICS["WORK"], engine.short_day()
        weather = engine.recovery_factor()
        # Погода мешает или помогает отдыхать, но усталость от работы не отменяет
        change = {
            schedule.SLEEP: MECHANICS["SLEEP"]["gain"] * weather,
            schedule.FREE: work["rest"] * weather,
            schedule.LUNCH: work["rest"] * weather,
            schedule.WORK: -work["energy"],
        }
        self.recovered_agent_ids: list[str] = []  # For logging into events table

        from capsim.common.settings import action_config

        for agent in engine.agents:
            # Усталость от ленты проходит: восприимчивость тянется к личной норме
            gap = agent.baseline_receptivity - agent.trend_receptivity
            agent.trend_receptivity += gap * action_config.receptivity["recovery_rate"]
            agent.calm_down()

            doing = agent.doing(self.timestamp, short_day)
            if doing == schedule.WORK and agent.energy_level >= work["min_energy"]:
                agent.worked += self.INTERVAL_MIN
            elif agent.worked and doing in (schedule.FREE, schedule.SLEEP):
                payday = PaydayEvent(self.timestamp, agent.id)
                engine.add_event(payday, payday.priority, payday.timestamp)

            recovery_amount = change[doing]
            if recovery_amount < 0 or agent.energy_level < 5:
                old_energy = agent.energy_level
                agent.energy_level = max(0.0, min(5.0, agent.energy_level + recovery_amount))
                self.recovered_agent_ids.append(str(agent.id))
                
                # Создаем запись в person_attribute_history только для значимых изменений
                if should_save_attribute_change("energy_level", recovery_amount, "EnergyRecovery"):
                    engine.add_to_batch_update({
                        "type": "attribute_history",
                        "person_id": agent.id,
                        "simulation_id": engine.simulation_id,
                        "attribute_name": "energy_level",
                        "old_value": old_energy,
                        "new_value": agent.energy_level,
                        "delta": recovery_amount,
                        "reason": "EnergyRecovery",
                        "source_trend_id": None,
                        "change_timestamp": self.timestamp
                    })
        
        # ИСПРАВЛЕНИЕ: Проверяем время окончания симуляции перед планированием следующего события
        next_timestamp = self.timestamp + self.INTERVAL_MIN
        if engine.should_schedule_future_event(next_timestamp):
            next = EnergyRecoveryEvent(next_timestamp)
            engine.add_event(next, EventPriority.ENERGY_RECOVERY, next_timestamp)
        else:
            logger.info(json.dumps({
                "event": "energy_recovery_cycle_ended",
                "reason": "simulation_end_time_reached",
                "timestamp": self.timestamp,
                "end_time": engine.end_time
            }, default=str))
        
        logger.info(json.dumps({
            "event": "energy_recovery_completed",
            "updated_agents": len(engine.agents),
            "recovered_agents": len(self.recovered_agent_ids),
            "timestamp": self.timestamp
        }, default=str))


# ---------------- СУТКИ ----------------

class _PersonalEvent(BaseEvent):
    """Событие в жизни одного человека, которое меняет его состояние."""

    def __init__(self, timestamp: float, agent_id: UUID):
        super().__init__(EventPriority.SYSTEM, timestamp)
        self.agent_id = agent_id

    def process(self, engine: "SimulationEngine") -> None:
        agent = engine.find_agent(self.agent_id)
        if not agent:
            return
        names = ("time_budget", "financial_capability", "social_status")
        before = {name: getattr(agent, name) for name in names}
        self.happen(agent, engine)
        for name, old in before.items():
            new = getattr(agent, name)
            if new != old:
                engine.add_to_batch_update({
                    "type": "attribute_history",
                    "person_id": agent.id,
                    "simulation_id": engine.simulation_id,
                    "attribute_name": name,
                    "old_value": old,
                    "new_value": new,
                    "delta": new - old,
                    "reason": self.__class__.__name__.removesuffix("Event"),
                    "source_trend_id": None,
                    "change_timestamp": self.timestamp,
                })

    def happen(self, agent: "Person", engine: "SimulationEngine") -> None:
        raise NotImplementedError


class WakeUpEvent(_PersonalEvent):
    """Человек проснулся: начался его новый день, и он смотрит, что пропустил."""

    def happen(self, agent: "Person", engine: "SimulationEngine") -> None:
        from ..common.economic_balance import economic_balance_manager
        benefit = engine.hall.spend(economic_balance_manager.benefit(agent))
        before = float(agent.financial_capability) + benefit
        economic_balance_manager.start_day(agent, benefit)
        engine.market.feed(agent, before - float(agent.financial_capability))

        slept_since = schedule.last_bed(agent.routine, self.timestamp)
        for trend in missed(agent, engine.active_trends.values(), slept_since):
            reading = TrendInfluenceEvent(self.timestamp + random.uniform(5.0, 40.0), trend.trend_id, only=agent.id)
            if engine.should_schedule_future_event(reading.timestamp):
                engine.add_event(reading, reading.priority, reading.timestamp)

        following = WakeUpEvent(schedule.next_wake(agent.routine, self.timestamp), agent.id)
        if engine.should_schedule_future_event(following.timestamp):
            engine.add_event(following, following.priority, following.timestamp)


class PaydayEvent(_PersonalEvent):
    """Смена кончилась: платят за отработанные часы. Кто именно платит, зависит от работы."""

    def __init__(self, timestamp: float, agent_id: UUID):
        super().__init__(timestamp, agent_id)
        self.payer: Optional[str] = None  # лавка или завод
        self.short: Optional[float] = None  # сколько не доплатили

    def happen(self, agent: "Person", engine: "SimulationEngine") -> None:
        from ..common.economic_balance import economic_balance_manager
        whole = schedule.paid_minutes(agent.routine, engine.short_day())
        share = agent.worked / whole if whole else 0.0
        agent.worked = 0.0
        gross = self._earn(agent, engine, economic_balance_manager.wage(agent, share) * MECHANICS["WORK"]["pay"])
        if not gross:
            return
        # Надбавку по закону платит казна, сколько сможет, а налог возвращается в неё
        factor = engine.income_factor()
        bonus = engine.hall.spend(gross * (factor - 1)) if factor > 1 else gross * (factor - 1)
        tax = (gross + bonus) * engine.hall.tax_rate(engine)
        agent.apply_effects({"financial_capability": gross + bonus - tax})
        engine.hall.treasury += tax

    def _earn(self, agent: "Person", engine: "SimulationEngine", wage: float) -> float:
        """Продавцу платит лавка, рабочему завод, хозяину достаётся прибыль, остальным платят как раньше."""
        from .market import MARKET
        market = engine.market
        shop = market.shop_of(agent)
        if shop:
            self.payer = shop.title
            return market.profit(agent, shop, engine.hall.tax_rate(engine))
        if agent.profession in MARKET["FACTORY"]["staff"]:
            self.payer, paid = "Завод", market.pay_worker(wage)
        else:
            shop = market.employer(agent)
            if not shop:
                return wage
            self.payer = shop.title
            paid = market.pay_clerk(agent, shop, wage)
        if wage - paid > 0.05:
            self.short = round(wage - paid, 2)
        return paid


class PurchaseAction(BaseEvent):
    """v1.8: Event для покупок агентов."""
    
    def __init__(self, agent_id: UUID, purchase_level: str, timestamp: float):
        super().__init__(EventPriority.AGENT_ACTION, timestamp)
        self.agent_id = agent_id
        self.purchase_level = purchase_level  # L1, L2, L3
        self.item: Optional[str] = None  # что именно купил
        self.price: Optional[float] = None
        self.shop: Optional[str] = None  # где
        self.because: Optional[UUID] = None  # какая реклама привела
    
    def process(self, engine: "SimulationEngine") -> None:
        """Execute purchase action согласно ТЗ v1.9 + v2.0 economic model."""
        from ..common.settings import action_config
        import random
        
        agent = next((a for a in engine.agents if a.id == self.agent_id), None)
        if not agent:
            return
        
        # v2.0: Применить затраты энергии за действие
        # try:
        #     from ..common.economic_balance import economic_balance_manager
        #     energy_cost = economic_balance_manager.apply_energy_cost(agent, f"purchase_{self.purchase_level}")
        # except ImportError:
        #     energy_cost = 0.0
            
        # Получаем эффекты для данного уровня покупки согласно ТЗ v1.9
        effects = action_config.effects["PURCHASE"][self.purchase_level]
        
        # Случайная стоимость в заданном диапазоне согласно ТЗ v1.9
        cost_range = effects["cost_range"]
        # ИСПРАВЛЕНИЕ: Защита от некорректных значений
        min_cost = float(cost_range[0])
        max_cost = float(cost_range[1])
        if math.isnan(min_cost) or math.isnan(max_cost) or min_cost < 0 or max_cost < min_cost:
            actual_cost = 0.1  # Fallback значение
        else:
            actual_cost = random.uniform(min_cost, max_cost)

        offer = engine.market.offer(agent, self.purchase_level)
        actual_cost = min(actual_cost * offer.shop.price, float(agent.financial_capability))
        engine.market.sell(offer.shop, actual_cost, offer.because)
        self.price, self.shop, self.because = round(actual_cost, 2), offer.shop.title, offer.because
        
        # Создаем эффекты с реальной стоимостью
        purchase_effects = {
            "financial_capability": -actual_cost,
            "energy_level": effects.get("energy_level", 0.0),
            "time_budget": effects.get("time_budget", 0.0),
        }
        if "social_status" in effects:
            purchase_effects["social_status"] = effects["social_status"]
        for name, bonus in offer.good.get("effects", {}).items():
            purchase_effects[name] = purchase_effects.get(name, 0.0) + bonus
        
        # Применяем эффекты к агенту
        agent.apply_effects(purchase_effects)
        
        # Update v1.8 tracking attributes
        agent.purchases_today += 1
        agent.actions_today += 1  # ИСПРАВЛЕНИЕ: Увеличиваем счетчик всех действий
        agent.last_purchase_ts[self.purchase_level] = self.timestamp
        self._enjoy(offer.good, agent, engine)
        
        # v2.0: Отслеживаем изменение социального статуса для экономической модели
        try:
            from ..common.economic_balance import economic_balance_manager
            status_change = purchase_effects.get("social_status", 0.0)
            if status_change != 0:
                economic_balance_manager.track_status_change(agent, status_change)
        except ImportError:
            pass
        
        # Сохраняем изменения атрибутов в историю только для значимых изменений
        for attr_name, delta in purchase_effects.items():
            if should_save_attribute_change(attr_name, delta, f"PurchaseAction_{self.purchase_level}"):
                old_value = getattr(agent, attr_name) - delta
                engine.add_to_batch_update({
                    "type": "attribute_history",
                    "person_id": self.agent_id,
                    "simulation_id": engine.simulation_id,
                    "attribute_name": attr_name,
                    "old_value": old_value,
                    "new_value": getattr(agent, attr_name),
                    "delta": delta,
                    "reason": f"PurchaseAction_{self.purchase_level}",
                    "source_trend_id": None,
                    "change_timestamp": self.timestamp
                })
        
        # Обновляем только tracking атрибуты в simulation_participants
        engine.add_to_batch_update({
            "type": "person_state",
            "id": self.agent_id,
            "purchases_today": agent.purchases_today,
            "last_purchase_ts": agent.last_purchase_ts,
            "reason": f"PurchaseAction_{self.purchase_level}",
            "timestamp": self.timestamp
        })
        
        # Записываем метрики
        from ..common.metrics import record_action
        record_action("Purchase", self.purchase_level, agent.profession)
        
        # Покупки влияют на trend_receptivity
        # Дорогие покупки (L3) повышают восприимчивость к трендам, дешевые (L1) снижают
        receptivity_change = 0.0
        if self.purchase_level == "L3":
            receptivity_change = 0.05  # дорогие покупки повышают статус и восприимчивость
        elif self.purchase_level == "L2":
            receptivity_change = 0.02  # средние покупки слегка повышают
        elif self.purchase_level == "L1":
            receptivity_change = -0.01  # дешевые покупки могут снижать статус
        
        if receptivity_change != 0.0:
            old_receptivity = agent.trend_receptivity
            agent.trend_receptivity = max(1.0, min(5.0, agent.trend_receptivity + receptivity_change))
            
            # Сохраняем изменения trend_receptivity с очень низкой частотой (в 30-50 раз реже)
            save_probability = {"L3": 0.03, "L2": 0.005, "L1": 0.001}
            should_save = random.random() < save_probability.get(self.purchase_level, 0.001)
            
            if should_save:
                # Сохраняем изменение в историю
                delta = agent.trend_receptivity - old_receptivity
                engine.add_to_batch_update({
                    "type": "history",
                    "simulation_id": engine.simulation_id,
                    "person_id": agent.id,
                    "attribute_name": "trend_receptivity",
                    "old_value": old_receptivity,
                    "new_value": agent.trend_receptivity,
                    "delta": delta,
                    "change_timestamp": self.timestamp,
                    "reason": f"Purchase_{self.purchase_level}",
                    "source_trend_id": None
                })
                
                logger.info(json.dumps({
                    "event": "purchase_trend_receptivity_change",
                    "agent_id": str(self.agent_id),
                    "profession": agent.profession,
                    "purchase_level": self.purchase_level,
                    "old_receptivity": old_receptivity,
                    "new_receptivity": agent.trend_receptivity,
                    "change": receptivity_change,
                    "timestamp": self.timestamp,
                    "saved": True
                }, default=str))
            else:
                logger.debug(json.dumps({
                    "event": "purchase_trend_receptivity_change_skipped",
                    "purchase_level": self.purchase_level,
                    "change": receptivity_change,
                    "timestamp": self.timestamp
                }, default=str))

        logger.info(json.dumps({
            "event": "purchase_completed",
            "agent_id": str(self.agent_id),
            "level": self.purchase_level,
            "actual_cost": actual_cost,
            "financial_capability_after": agent.financial_capability,
            "purchases_today": agent.purchases_today,
            "timestamp": self.timestamp
        }, default=str))


    def _enjoy(self, good: Dict[str, Any], agent: "Person", engine: "SimulationEngine") -> None:
        """Желание исполнено; решает, захочется ли покупкой поделиться."""
        self.item = good["item"]
        agent.desire, agent.wish = 0.0, None
        topic = good.get("topic")
        if not topic:
            return
        agent.on_mind = topic
        show_off = MECHANICS["SHOW_OFF"]
        when = self.timestamp + random.uniform(10.0, 40.0)
        if (self.purchase_level == show_off["level"] and random.random() < show_off["chance"]
                and engine.should_schedule_future_event(when)):
            post = PublishPostAction(self.agent_id, topic, when, tone=show_off["tone"])
            engine.add_event(post, post.priority, when)


class SelfDevAction(BaseEvent):
    """v1.8: Event для саморазвития агентов."""
    
    def __init__(self, agent_id: UUID, timestamp: float):
        super().__init__(EventPriority.AGENT_ACTION, timestamp)
        self.agent_id = agent_id
        self.virtue: Optional[str] = None  # education, sport, spiritual, art
        self.because: Optional[UUID] = None  # какой пост вдохновил
    
    def process(self, engine: "SimulationEngine") -> None:
        """Execute self-development action согласно ТЗ v1.8 + v2.0 economic model."""
        from ..common.settings import action_config
        
        agent = next((a for a in engine.agents if a.id == self.agent_id), None)
        if not agent:
            return
        
        # v2.0: Применить затраты энергии за действие
        try:
            from ..common.economic_balance import economic_balance_manager
            energy_cost = economic_balance_manager.apply_energy_cost(agent, "selfdev")
        except ImportError:
            energy_cost = 0.0
            
        # Получаем эффекты саморазвития согласно ТЗ v1.8
        effects = dict(action_config.effects["SELF_DEV"])
        self.virtue = agent.choose_virtue()
        virtue = MECHANICS["VIRTUES"][self.virtue]
        for name, delta in virtue["effects"].items():
            effects[name] = effects.get(name, 0.0) + delta
        if agent.inspiration >= MECHANICS["INSPIRATION"]["aligned"] / 2:  # иначе вдохновение уже выветрилось
            self.because = agent.inspired_post
        agent.inspiration, agent.inspired_by, agent.inspired_post = 0.0, None, None
        agent.on_mind = random.choice(virtue["topics"])
        
        # Применяем эффекты к агенту
        agent.apply_effects(effects)
        
        # Update v1.8 tracking attributes
        agent.last_selfdev_ts = self.timestamp
        agent.actions_today += 1  # ИСПРАВЛЕНИЕ: Увеличиваем счетчик всех действий
        
        # v2.0: Отслеживаем изменение социального статуса для экономической модели
        try:
            from ..common.economic_balance import economic_balance_manager
            status_change = effects.get("social_status", 0.0)
            if status_change != 0:
                economic_balance_manager.track_status_change(agent, status_change)
        except ImportError:
            pass
        
        # Сохраняем изменения атрибутов в историю только для значимых изменений
        for attr_name, delta in effects.items():
            if should_save_attribute_change(attr_name, delta, "SelfDevAction"):
                old_value = getattr(agent, attr_name) - delta
                engine.add_to_batch_update({
                    "type": "attribute_history",
                    "person_id": self.agent_id,
                    "simulation_id": engine.simulation_id,
                    "attribute_name": attr_name,
                    "old_value": old_value,
                    "new_value": getattr(agent, attr_name),
                    "delta": delta,
                    "reason": "SelfDevAction",
                    "source_trend_id": None,
                    "change_timestamp": self.timestamp
                })
        
        # Обновляем только tracking атрибуты в simulation_participants
        engine.add_to_batch_update({
            "type": "person_state",
            "id": self.agent_id,
            "last_selfdev_ts": agent.last_selfdev_ts,
            "reason": "SelfDevAction",
            "timestamp": self.timestamp
        })
        
        # Записываем метрики
        from ..common.metrics import record_action
        record_action("SelfDev", "", agent.profession)
        
        logger.info(json.dumps({
            "event": "selfdev_completed",
            "agent_id": str(self.agent_id),
            "energy_level_after": agent.energy_level,
            "time_budget_after": agent.time_budget,
            "timestamp": self.timestamp
        }, default=str))
        
        # Планируем проверку влияния саморазвития на trend_receptivity через 30 минут
        # ИСПРАВЛЕНИЕ: Добавляем защиту от слишком частого планирования
        influence_check_time = self.timestamp + 30.0  # 30 минут задержки
        if (engine.should_schedule_future_event(influence_check_time) and 
            (not hasattr(agent, '_last_selfdev_influence_scheduled') or
             influence_check_time - getattr(agent, '_last_selfdev_influence_scheduled', 0) > 60.0)):  # Минимум 60 минут между проверками
            
            influence_event = SelfDevelopmentInfluenceEvent(influence_check_time, self.agent_id)
            engine.add_event(influence_event, EventPriority.TREND, influence_check_time)
            agent._last_selfdev_influence_scheduled = influence_check_time


class SaveDailyTrendEvent(BaseEvent):
    """Системное событие сохранения дневной статистики трендов."""
    
    def __init__(self, timestamp: float):
        super().__init__(EventPriority.SYSTEM, timestamp)
        
    def process(self, engine: "SimulationEngine") -> None:
        """
        Сохраняет агрегированную статистику трендов за день.
        """
        # TODO: Implement daily trend statistics aggregation
        current_day = int(self.timestamp // 1440) + 1  # День симуляции
        
        # Группируем активные тренды по темам
        topic_stats = {}
        for trend in engine.active_trends.values():
            topic = trend.topic
            if topic not in topic_stats:
                topic_stats[topic] = {
                    "total_interactions": 0,
                    "virality_scores": [],
                    "unique_authors": set(),
                    "top_trend": None,
                    "max_virality": 0.0
                }
                
            stats = topic_stats[topic]
            stats["total_interactions"] += trend.total_interactions
            stats["virality_scores"].append(trend.calculate_current_virality())
            stats["unique_authors"].add(trend.originator_id)
            
            current_virality = trend.calculate_current_virality()
            if current_virality > stats["max_virality"]:
                stats["max_virality"] = current_virality
                stats["top_trend"] = trend.trend_id
        
        # ИСПРАВЛЕНИЕ: Проверяем время окончания симуляции перед планированием следующего события
        next_timestamp = self.timestamp + 1440.0
        if engine.should_schedule_future_event(next_timestamp):
            next_save = SaveDailyTrendEvent(next_timestamp)
            engine.add_event(next_save, EventPriority.SYSTEM, next_timestamp)
        else:
            logger.info(json.dumps({
                "event": "daily_trend_save_cycle_ended",
                "reason": "simulation_end_time_reached",
                "timestamp": self.timestamp,
                "end_time": engine.end_time
            }, default=str))
        
        logger.info(json.dumps({
            "event": "daily_trends_saved",
            "simulation_day": current_day,
            "topics_processed": len(topic_stats),
            "timestamp": self.timestamp
        }, default=str))


class TrendInfluenceEvent(BaseEvent):
    """Событие распространения влияния тренда."""
    
    def __init__(self, timestamp: float, trend_id: UUID, only: Optional[UUID] = None):
        super().__init__(EventPriority.TREND, timestamp)
        self.trend_id = trend_id
        self.only = only  # один читатель, который догоняет пропущенное за ночь
        self.victims: dict[UUID, float] = {}  # у кого мошенник выманил деньги и сколько
        self.readers: dict[UUID, bool] = {}  # кто прочитал -> попало ли в интересы

    # -------------------- v1.9 helpers --------------------
    @staticmethod
    def _calculate_reader_effects(sentiment: str, aligned: bool, agent: "Person") -> dict[str, float]:
        """Return attribute deltas based on sentiment matrix from tech_v1.9 with professional differentiation."""
        
        agent_profession = agent.profession
        strength = MECHANICS["SHADES"].get(sentiment, {}).get("energy", 1.0)
        sentiment = side(sentiment)

        # Профессиональные множители для trend_receptivity (увеличены для более активных изменений)
        profession_multipliers = {
            "Blogger": 1.8,      # очень высокая восприимчивость
            "Artist": 1.6,       # творческая натура, высокая восприимчивость
            "Unemployed": 1.5,   # много времени на тренды
            "Politician": 1.4,   # нужно следить за общественным мнением
            "Businessman": 1.3,  # активное участие в социальных процессах
            "ShopClerk": 1.2,    # контакт с людьми
            "Worker": 1.1,       # практичность, но восприимчивость
            "Developer": 1.0,    # техническое мышление, базовый уровень
            "Teacher": 1.0,      # умеренная консервативность
            "Philosopher": 0.9,  # критическое мышление
            "SpiritualMentor": 0.9,  # духовная стабильность
            "Doctor": 0.8        # профессиональная осторожность
        }
        
        # Определяем базовую дельту в зависимости от сентимента и соответствия интересов (увеличены для более активных изменений)
        if sentiment == "Positive":
            if aligned:
                base_receptivity_delta = 0.3  # Очень сильное положительное влияние
            else:
                base_receptivity_delta = 0.15 # Умеренное положительное влияние
        else: # sentiment == "Negative"
            if aligned:
                base_receptivity_delta = -0.1 # Слабое отрицательное влияние (даже при совпадении интересов)
            else:
                base_receptivity_delta = -0.2 # Сильное отрицательное влияние

        # Применяем профессиональный множитель
        profession_multiplier = profession_multipliers.get(agent_profession, 1.0)
        
        # Добавляем влияние социального статуса (высокий статус = больше влияния трендов)
        social_status_multiplier = 1.0
        if agent:
            # Социальный статус влияет на восприимчивость к трендам
            # Высокий статус (4-5) = +20% к изменениям, низкий (1-2) = -10%
            if agent.social_status >= 4.0:
                social_status_multiplier = 1.2
            elif agent.social_status >= 3.0:
                social_status_multiplier = 1.1
            elif agent.social_status <= 2.0:
                social_status_multiplier = 0.9
            
            # Финансовые возможности также влияют (богатые более восприимчивы к позитивным трендам)
            if sentiment == "Positive" and agent.financial_capability >= 4.0:
                social_status_multiplier *= 1.1
            elif sentiment == "Negative" and agent.financial_capability <= 2.0:
                social_status_multiplier *= 1.1  # бедные более восприимчивы к негативным трендам
        
        # Чем ближе к краю шкалы, тем слабее сдвиг: одна новость не выжигает человека до нуля
        receptivity = float(agent.trend_receptivity)
        headroom = (5.0 - receptivity if base_receptivity_delta > 0 else receptivity) / 5.0
        receptivity_delta = base_receptivity_delta * profession_multiplier * social_status_multiplier * headroom
        
        # Защита от NaN
        if math.isnan(receptivity_delta) or math.isinf(receptivity_delta):
            receptivity_delta = 0.0

        # Энергия (без изменений)
        if sentiment == "Positive":
            energy_delta = 0.02 if aligned else 0.015
        else:  # Negative
            energy_delta = -0.015 if aligned else -0.01
        energy_delta *= strength

        # Логирование изменений trend_receptivity для отслеживания
        if receptivity_delta != 0.0:
            from capsim.common.logging_config import get_logger
            import json
            logger = get_logger(__name__)
            logger.debug(json.dumps({
                "event": "trend_receptivity_change_calculated",
                "profession": agent_profession,
                "sentiment": sentiment,
                "aligned": aligned,
                "base_delta": base_receptivity_delta,
                "profession_multiplier": profession_multiplier,
                "final_delta": receptivity_delta
            }, default=str))

        return {
            "trend_receptivity": receptivity_delta,
            "energy_level": energy_delta,
        }

    def _try_to_deceive(self, reader: "Person", changes: dict[str, float], luck: float = 1.0) -> None:
        """Доверчивый читатель может отдать мошеннику часть денег и потерять доверие к ленте."""
        spec = MECHANICS["FRAUD"]
        if reader.profession in spec["professions"] or reader.trend_receptivity < spec["gullible_from"]:
            return
        loss = float(reader.financial_capability) * spec["share"]
        if loss <= 0 or random.random() >= spec["chance"] * luck * (1 - MECHANICS["CARE"]["Teacher"]["protects"] * reader.wary):
            return
        self.victims[reader.id] = loss
        changes["financial_capability"] = -loss
        changes["trend_receptivity"] += spec["receptivity"]
        reader.feed_mood = -1.0

    @staticmethod
    def _temptation(trend: "Trend", engine: "SimulationEngine") -> Optional[Any]:
        """Чего захочется тому, кто прочитает этот пост."""
        if not trend.ad or engine.advertising_banned():
            return None
        from .market import Wish, level_of
        item = engine.market.shops[trend.ad].item
        return Wish(trend.ad, item, level_of(item), trend.trend_id)

    # v1.9: aggregated effect for the author (PostEffect)
    @staticmethod
    def _calculate_author_post_effect(author_id: UUID, trend: "Trend", audience_updates: list[dict], event_timestamp: float) -> dict:
        """Compute social_status delta for the author based on audience reaction.

        Implementation follows tech_v1.9 spec (log-scaled reach, sentiment multiplier, clamped −1..1).
        Returns UpdateState-like dict ready for engine._process_update_state_batch.
        """
        import math

        total_reach = len(audience_updates)
        if total_reach == 0:
            return {}

        # Sum of energy deltas applied to audience (positive or negative)
        total_energy_change = sum(
            upd["attribute_changes"].get("energy_level", 0.0) for upd in audience_updates
        )

        reach_multiplier = math.log(total_reach + 1, 10)  # log base 10
        sentiment_multiplier = 1.0 if side(trend.sentiment) == "Positive" else -1.0

        post_effect_delta = (total_energy_change * reach_multiplier * sentiment_multiplier) / 50
        # Clamp to [-1.0, 1.0]
        post_effect_delta = max(-1.0, min(1.0, post_effect_delta))

        return {
            "agent_id": author_id,
            "attribute_changes": {"social_status": post_effect_delta},
            "reason": "PostEffect",
            "source_trend_id": trend.trend_id,
            "timestamp": event_timestamp,
        }
    
    def process(self, engine: "SimulationEngine") -> None:
        """
        Обрабатывает распространение влияния тренда через пакеты updatestate.
        """
        # Найти тренд в активных трендах движка
        trend = engine.active_trends.get(str(self.trend_id))
        
        if not trend:
            logger.warning(json.dumps({
                "event": "trend_not_found_in_active_list",
                "trend_id": str(self.trend_id),
                "timestamp": self.timestamp
            }, default=str))
            return

        # ИСПРАВЛЕНИЕ: Предотвращаем лавинообразный рост событий, ограничивая "вирусность"
        if trend.total_interactions > 100:
            logger.info(json.dumps({
                "event": "trend_influence_skipped",
                "reason": "interaction_limit_exceeded",
                "trend_id": str(self.trend_id),
                "total_interactions": trend.total_interactions,
                "timestamp": self.timestamp
            }, default=str))
            return
            
        # 1. Алгоритм решает, кому показать пост, а человек, тратить ли на него время
        shown = show(engine.agents, trend) if self.only is None else [a for a in engine.agents if a.id == self.only]
        potential_audience = [
            agent for agent in shown
            if agent.awake(self.timestamp) and str(trend.trend_id) not in agent.exposure_history
            and notices(agent, trend, self.timestamp)
        ]
        
        # Создаем простой контекст для передачи affinity_map  
        simple_context = type('SimpleContext', (), {
            'affinity_map': getattr(engine, 'affinity_map', {})
        })()
        
        # 2. Обрабатываем влияние на каждого "увидевшего" агента
        update_states = []
        response_actions = []
        influenced_agents_count = 0
        
        # Лавину ответов сдерживает внимание: каждый прочитанный пост стоит времени
        likeliness_to_respond = MECHANICS["FEED"]["reply_chance"] * trend.reply_boost

        author = engine.find_agent(trend.originator_id) if trend.originator_id else None
        wish = self._temptation(trend, engine)
        is_fraud = author is not None and trend.purpose == "scam"
        
        for agent in potential_audience:
            # Проверяем, может ли агент вообще увидеть этот тренд
            # ИСПРАВЛЕНИЕ: Снижен порог trend_receptivity с 0.5 до 0.1 для большего участия
            logger.debug(json.dumps({
                    "event": "trend_influence_check",
                    "agent_id": str(agent.id),
                    "profession": agent.profession,
                    "trend_id": str(trend.trend_id),
                    "agent_trend_receptivity": agent.trend_receptivity,
                    "agent_affinity_for_topic": agent.get_affinity_for_topic(trend.topic, simple_context),
                    "timestamp": self.timestamp
                }, default=str))
            if agent.trend_receptivity > 0.1 and agent.get_affinity_for_topic(trend.topic, simple_context) >= 1.0:
                # Определяем соответствие интересов
                from capsim.common.topic_mapping import topic_to_interest_category
                try:
                    interest_category = topic_to_interest_category(trend.topic)
                except KeyError:
                    interest_category = None

                aligned = False
                if interest_category:
                    interest_value = agent.interests.get(interest_category, 0.0)
                    aligned = interest_value > 3.0

                # Рассчитываем дельты по новой матрице с учетом профессии
                attribute_changes = self._calculate_reader_effects(trend.sentiment, aligned, agent)
                attribute_changes["time_budget"] = -reading_cost(agent, trend)
                if trend.ad:
                    attribute_changes.update(trend_receptivity=MECHANICS["ADVERTISING"]["tires"], energy_level=0.0)
                    if wish:
                        agent.absorb_ad(wish, aligned)
                else:
                    agent.absorb_post(trend.topic, trend.sentiment, aligned, trend.trend_id,
                                       spark=trend.spark)
                engine.hall.heard(agent, trend)
                engine.press.heard(agent, trend)
                if is_fraud:
                    self._try_to_deceive(agent, attribute_changes, engine.fraud_factor())
                    if agent.id in self.victims:
                        agent.cheated = 1.0
                        engine.hall.victims_today += 1
                        engine.press.victims.append((self.timestamp, self.victims[agent.id]))
                        agent.unfollow(author.id)

                logger.debug(json.dumps({
                    "event": "trend_receptivity_delta_calculated",
                    "agent_id": str(agent.id),
                    "profession": agent.profession,
                    "trend_id": str(trend.trend_id),
                    "receptivity_delta_calculated": attribute_changes.get("trend_receptivity", 0.0),
                    "timestamp": self.timestamp
                }, default=str))

                # Создаем пакет updatestate для агента
                update_state = {
                    "agent_id": agent.id,
                    "attribute_changes": attribute_changes,
                    "reason": "TrendInfluence",
                    "source_trend_id": trend.trend_id,
                    "timestamp": self.timestamp
                }
                update_states.append(update_state)
                
                # Добавляем взаимодействие с трендом
                trend.add_interaction()
                self.readers[agent.id] = aligned
                influenced_agents_count += 1
                
                # ИСПРАВЛЕНИЕ: Добавляем обновление тренда в batch
                # НЕ передаем total_interactions - это будет обновлено в БД через increment
                engine.add_to_batch_update({
                    "type": "trend_interaction",
                    "trend_id": trend.trend_id,
                    "timestamp": self.timestamp
                })
                
                # Записываем в историю воздействий
                agent.exposure_history[str(trend.trend_id)] = self.timestamp
                
                # Проверяем возможность создания ответного действия
                # ИСПРАВЛЕНИЕ: Еще сильнее снижаем вероятность ответного поста
                response_probability = (
                    trend.calculate_current_virality() / 5.0 * agent.social_status / 5.0 * likeliness_to_respond
                ) / 2.0 # Дополнительно делим на 2
                if trend.answers_to == agent.id:
                    response_probability *= MECHANICS["FEED"]["reply_back"]
                
                if (random.random() < response_probability and 
                    agent.energy_level >= 0.3 and  # ИСПРАВЛЕНИЕ: Еще больше снижаем требования к энергии
                    engine._can_agent_act_today(agent.id)):
                    
                    # ИСПРАВЛЕНИЕ: Создаем ответный пост на ту же тему что и родительский тренд
                    response_topic = trend.topic  # Используем тему родительского тренда
                    
                    # Создаем будущее действие с parent_trend_id только если тренд существует
                    if trend and trend.trend_id:
                        response_delay = random.uniform(10.0, 60.0)
                        response_timestamp = self.timestamp + response_delay
                        
                        # ИСПРАВЛЕНИЕ: Проверяем время окончания симуляции перед планированием ответного поста
                        if engine.should_schedule_future_event(response_timestamp):
                            new_action = {
                                "agent_id": agent.id,
                                "action_type": "PublishPostAction",
                                "topic": response_topic,
                                "timestamp": response_timestamp,
                                "trigger_trend_id": trend.trend_id  # Указываем что это ответ на тренд
                            }
                            response_actions.append(new_action)
                        else:
                            logger.debug(json.dumps({
                                "event": "response_post_rejected_past_end_time",
                                "agent_id": str(agent.id),
                                "response_timestamp": response_timestamp,
                                "end_time": engine.end_time,
                                "trend_id": str(trend.trend_id)
                            }, default=str))
                    
                    # ИСПРАВЛЕНИЕ: НЕ увеличиваем total_interactions здесь - это отдельное взаимодействие
                    # Ответный пост будет создан как отдельное событие и добавит своё взаимодействие
        
        # --------------- PostEffect для автора ----------------
        author_effect_update = self._calculate_author_post_effect(trend.originator_id, trend, update_states, self.timestamp)
        if author_effect_update:
            update_states.append(author_effect_update)
        if self.victims:
            update_states.append({
                "agent_id": author.id,
                "attribute_changes": {"financial_capability": sum(self.victims.values())},
                "reason": "Fraud",
                "source_trend_id": trend.trend_id,
                "timestamp": self.timestamp,
            })

        # Пакетная обработка updatestate (читатели + автор)
        if update_states:
            engine._process_update_state_batch(update_states)
            
        # Пакетное планирование новых действий
        if response_actions:
            scheduled_count = engine._schedule_actions_batch(response_actions)
            
            logger.info(json.dumps({
                "event": "response_actions_scheduled",
                "original_trend": str(trend.trend_id),
                "scheduled_count": scheduled_count,
                "timestamp": self.timestamp
            }, default=str))
        
        logger.info(json.dumps({
            "event": "trend_influence_processed",
            "trend_id": str(self.trend_id),
            "influenced_agents": influenced_agents_count,
            "author_post_effect_applied": bool(author_effect_update),
            "post_effect_delta": author_effect_update.get("attribute_changes", {}).get("social_status") if author_effect_update else 0.0,
            "update_states_created": len(update_states),
            "new_actions_scheduled": len(response_actions),
            "total_interactions": trend.total_interactions,
            "current_virality": trend.calculate_current_virality(),
            "timestamp": self.timestamp
        }, default=str))

        # События будут сохранены в batch commit 


class SelfDevelopmentInfluenceEvent(BaseEvent):
    """Событие влияния саморазвития на восприимчивость к трендам."""
    
    def __init__(self, timestamp: float, agent_id: UUID):
        super().__init__(EventPriority.TREND, timestamp)
        self.agent_id = agent_id

    def process(self, engine):
        """Обрабатывает влияние саморазвития на trend_receptivity агента."""
        from capsim.common.logging_config import get_logger
        import json
        
        logger = get_logger(__name__)
        
        # Находим агента
        agent = next((a for a in engine.agents if a.id == self.agent_id), None)
        if not agent:
            return
            
        # Проверяем активность саморазвития за последние 24 часа
        recent_selfdev_count = self._count_recent_selfdev_actions(engine, agent.id, self.timestamp)
        
        if recent_selfdev_count >= 3:  # Критерий высокой динамики
            # Профессиональные множители для эффекта саморазвития
            profession_multipliers = {
                "Doctor": 1.3,      # усиленный эффект
                "Teacher": 1.3,     # усиленный эффект
                "Blogger": 0.7,     # сниженный эффект
                "Artist": 0.8,      # творческим натурам сложнее снизить восприимчивость
                "Unemployed": 1.1,  # больше времени на саморазвитие
            }
            
            # Увеличиваем влияние саморазвития на trend_receptivity
            base_reduction = -0.08  # увеличенное базовое снижение
            profession_multipliers = {
                "Blogger": 1.5,      # творческие профессии сильнее реагируют на саморазвитие
                "Artist": 1.4,       
                "SpiritualMentor": 1.3,  # духовные профессии развиваются активнее
                "Philosopher": 1.2,  
                "Teacher": 1.1,      # образовательные профессии
                "Developer": 1.0,    # технические профессии
                "Doctor": 1.0,       
                "Politician": 0.9,   # политики менее подвержены изменениям от саморазвития
                "Businessman": 0.9,  
                "Worker": 0.8,       # рабочие профессии
                "ShopClerk": 0.8,    
                "Unemployed": 0.7    # безработные меньше развиваются
            }
            profession_multiplier = profession_multipliers.get(agent.profession, 1.0)
            receptivity_delta = base_reduction * profession_multiplier
            
            # Применяем изменения
            attribute_changes = {
                "trend_receptivity": receptivity_delta
            }
            
            update_state = {
                "agent_id": agent.id,
                "attribute_changes": attribute_changes,
                "reason": "SelfDevelopmentInfluence",
                "timestamp": self.timestamp
            }
            
            # Движок сам применяет изменения к агенту и пишет историю
            engine._process_update_state_batch([update_state])
            
            logger.info(json.dumps({
                "event": "self_development_influence_applied",
                "agent_id": str(agent.id),
                "profession": agent.profession,
                "recent_selfdev_count": recent_selfdev_count,
                "receptivity_delta": receptivity_delta,
                "new_receptivity": agent.trend_receptivity,
                "timestamp": self.timestamp
            }, default=str))

    def _count_recent_selfdev_actions(self, engine, agent_id: UUID, current_time: float) -> int:
        """Подсчитывает количество действий саморазвития за последние 24 часа."""
        # ИСПРАВЛЕНИЕ: Упрощенная логика для избежания зависания
        # Используем только информацию из памяти агента
        try:
            agent = next((a for a in engine.agents if a.id == agent_id), None)
            if not agent:
                return 0
                
            # Простая эвристика: если агент недавно делал саморазвитие, считаем что он активен
            if hasattr(agent, 'last_selfdev_ts') and agent.last_selfdev_ts:
                time_since_last = current_time - agent.last_selfdev_ts
                if time_since_last < 120.0:  # Последние 2 часа
                    return 4  # Считаем высокой активностью
                elif time_since_last < 480.0:  # Последние 8 часов  
                    return 2  # Средняя активность
                else:
                    return 0  # Низкая активность
            
            return 0
        except Exception as e:
            # В случае любой ошибки возвращаем 0 чтобы не блокировать симуляцию
            return 0