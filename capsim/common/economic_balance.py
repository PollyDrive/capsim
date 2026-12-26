"""
Система экономического баланса CAPSIM v2.0

Реализует механизмы доходов, расходов и восстановления ресурсов
для решения проблемы дисбаланса атрибутов агентов.
"""

import logging
import os
from typing import Dict, Optional, TYPE_CHECKING
from pathlib import Path

try:
    import yaml
    HAS_YAML = True
except ImportError:
    HAS_YAML = False

if TYPE_CHECKING:
    from ..domain.person import Person

logger = logging.getLogger(__name__)


class EconomicBalanceConfig:
    """Конфигурация экономического баланса."""
    
    def __init__(self, config_path: Optional[str] = None):
        """
        Инициализация конфигурации.
        
        Args:
            config_path: Путь к файлу конфигурации
        """
        if config_path is None:
            config_path = Path(__file__).parent.parent.parent / "config" / "economic_balance.yaml"
        
        self.config = self._load_config(config_path)
        
    def _load_config(self, config_path: Path) -> Dict:
        """Загрузка конфигурации из YAML файла."""
        if not HAS_YAML:
            logger.warning("YAML module not available, using default economic balance config")
            return self._get_default_config()
            
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                return yaml.safe_load(f)
        except FileNotFoundError:
            logger.warning(f"Economic balance config not found at {config_path}, using defaults")
            return self._get_default_config()
        except Exception as e:
            logger.error(f"Error loading economic balance config: {e}")
            return self._get_default_config()
    
    def _get_default_config(self) -> Dict:
        """Конфигурация по умолчанию."""
        return {
            "INCOME_COEFFICIENTS": {
                "Unemployed": 0.0,
                "Developer": 1.0,
                "Teacher": 0.6,
                "Businessman": 1.3
            },
            "DAILY_EXPENSES": {
                "Unemployed": 0.5,
                "Developer": 2.0,
                "Teacher": 1.2,
                "Businessman": 2.5
            },
            "ENERGY_COSTS": {
                "base_activity": 0.3,
                "stress_actions": 0.5,
                "post_action": 0.2,
                "purchase_action": 0.1,
                "selfdev_action": 0.4
            },
            "NEW_DAY": {
                "status_fading": 0.25
            },
            "BALANCE_SETTINGS": {
                "enable_income_system": True,
                "enable_daily_expenses": True,
                "enable_energy_costs": True
            }
        }
    
    @property
    def income_coefficients(self) -> Dict[str, float]:
        """Коэффициенты доходов по профессиям."""
        return self.config.get("INCOME_COEFFICIENTS", {})
    
    @property
    def daily_expenses(self) -> Dict[str, float]:
        """Ежедневные расходы по профессиям."""
        return self.config.get("DAILY_EXPENSES", {})
    
    @property
    def energy_costs(self) -> Dict[str, float]:
        """Затраты энергии на действия."""
        return self.config.get("ENERGY_COSTS", {})
    
    @property
    def new_day(self) -> Dict:
        """Что меняется с наступлением нового дня."""
        return self.config.get("NEW_DAY", {})

    @property
    def daily_benefit(self) -> Dict[str, float]:
        """Пособие по профессиям."""
        return self.config.get("DAILY_BENEFIT", {})
    
    @property
    def max_time_budget(self) -> Dict[str, float]:
        """Максимальный time_budget по профессиям."""
        return self.config.get("MAX_TIME_BUDGET", {})
    
    @property
    def balance_settings(self) -> Dict[str, bool]:
        """Настройки включения/выключения систем."""
        return self.config.get("BALANCE_SETTINGS", {})


class EconomicBalanceManager:
    """Менеджер экономического баланса агентов."""
    
    def __init__(self, config: Optional[EconomicBalanceConfig] = None):
        """
        Инициализация менеджера.
        
        Args:
            config: Конфигурация экономического баланса
        """
        self.config = config or EconomicBalanceConfig()
        self._daily_status_changes = {}  # Отслеживание изменений статуса за день
        
    def calculate_daily_income(self, person: "Person") -> float:
        """
        Вычисляет дневной доход агента.
        
        Args:
            person: Агент
            
        Returns:
            Размер дохода
        """
        if not self.config.balance_settings.get("enable_income_system", True):
            return 0.0
            
        # Базовый доход = начальная финансовая способность × коэффициент профессии
        profession_coeff = self.config.income_coefficients.get(person.profession, 0.0)
        # Именно начальная: иначе обедневший человек никогда не заработает снова
        financial_capability = person.baseline_finance or 0.0
        social_status = person.social_status or 0.0
        
        base_income = financial_capability * profession_coeff
        
        # Бонус за социальный статус
        status_bonus = base_income * (social_status / 5.0)
        
        total_income = base_income + status_bonus
        
        logger.debug(f"Daily income for {person.profession}: base={base_income:.2f}, "
                    f"status_bonus={status_bonus:.2f}, total={total_income:.2f}")
        
        # Записываем метрику дохода
        try:
            from .metrics import record_daily_income
            record_daily_income(person.profession, total_income)
        except ImportError:
            pass
        
        return total_income
    
    def calculate_daily_expenses(self, person: "Person") -> float:
        """
        Вычисляет ежедневные расходы агента.
        
        Args:
            person: Агент
            
        Returns:
            Размер расходов
        """
        if not self.config.balance_settings.get("enable_daily_expenses", True):
            return 0.0
            
        expenses = self.config.daily_expenses.get(person.profession, 1.0)
        
        logger.debug(f"Daily expenses for {person.profession}: {expenses:.2f}")
        
        # Записываем метрику расходов
        try:
            from .metrics import record_daily_expenses
            record_daily_expenses(person.profession, expenses)
        except ImportError:
            pass
        
        return expenses
    
    def apply_energy_cost(self, person: "Person", action_type: str) -> float:
        """
        Применяет затраты энергии за действие.
        
        Args:
            person: Агент
            action_type: Тип действия
            
        Returns:
            Размер затрат энергии
        """
        if not self.config.balance_settings.get("enable_energy_costs", True):
            return 0.0
            
        # Базовая трата за любое действие
        base_cost = self.config.energy_costs.get("base_activity", 0.3)
        
        # Дополнительные траты по типу действия
        action_cost = 0.0
        if action_type.lower() == "post":
            action_cost = self.config.energy_costs.get("post_action", 0.2)
        elif action_type.lower().startswith("purchase"):
            action_cost = self.config.energy_costs.get("purchase_action", 0.1)
        elif action_type.lower() == "selfdev":
            action_cost = self.config.energy_costs.get("selfdev_action", 0.4)
        
        total_cost = base_cost + action_cost
        
        # Применяем затраты
        current_energy = person.energy_level or 0.0
        person.energy_level = max(0.0, current_energy - total_cost)
        
        logger.debug(f"Energy cost for {action_type}: base={base_cost:.2f}, "
                    f"action={action_cost:.2f}, total={total_cost:.2f}")
        
        return total_cost
    
    def benefit(self, person: "Person") -> float:
        """Пособие, которое человеку положено утром."""
        return self.config.daily_benefit.get(person.profession, 0.0)

    def start_day(self, person: "Person", benefit: Optional[float] = None) -> None:
        """
        Новый день после сна: свежее время, обязательные расходы и пособие, счётчики с нуля.

        Args:
            benefit: Сколько пособия выплатили на самом деле; None, если всё положенное
        """
        person.time_budget = person.day_time = self.config.max_time_budget.get(person.profession, 3.0)
        money = (person.financial_capability or 0.0) + (self.benefit(person) if benefit is None else benefit)
        person.financial_capability = min(5.0, max(0.0, money - self.calculate_daily_expenses(person)))

        # Слава и позор забываются: статус возвращается к привычному
        fading = self.config.new_day.get("status_fading", 0.0)
        person.social_status += ((person.baseline_status or 0.0) - (person.social_status or 0.0)) * fading

        person.purchases_today = 0
        person.actions_today = 0
        person.last_purchase_ts = {}
        self._daily_status_changes.pop(str(person.id), None)

    def wage(self, person: "Person", share: float) -> float:
        """Сколько человек заработал за отработанную долю смены, до налогов и надбавок."""
        return self.calculate_daily_income(person) * max(0.0, min(1.0, share))

    def pay_shift(self, person: "Person", share: float, income_factor: float = 1.0) -> float:
        """
        Платит за смену.

        Args:
            share: Какую часть смены человек отработал (0..1)
            income_factor: Во сколько раз законы изменили доход

        Returns:
            Сколько денег прибавилось
        """
        before = person.financial_capability or 0.0
        earned = self.wage(person, share) * income_factor
        person.financial_capability = min(5.0, before + earned)
        return person.financial_capability - before

    def track_status_change(self, person: "Person", delta: float) -> None:
        """
        Отслеживает изменения социального статуса за день.
        
        Args:
            person: Агент
            delta: Изменение статуса
        """
        person_id = str(person.id)
        if person_id not in self._daily_status_changes:
            self._daily_status_changes[person_id] = 0.0
        self._daily_status_changes[person_id] += delta
        
        # Записываем метрику изменения социального статуса
        try:
            from .metrics import record_social_status_change
            change_type = "positive" if delta > 0 else "negative"
            record_social_status_change(change_type, person.profession)
        except ImportError:
            pass
    

# Глобальный экземпляр менеджера
economic_balance_manager = EconomicBalanceManager()