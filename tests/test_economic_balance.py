"""
Тесты для системы экономического баланса CAPSIM v2.0.

Проверяет корректность работы механизмов доходов, расходов и восстановления ресурсов.
"""

import pytest
import tempfile
import yaml
from pathlib import Path
from uuid import uuid4
from datetime import date

from capsim.common.economic_balance import EconomicBalanceConfig, EconomicBalanceManager
from capsim.domain.person import Person


class TestEconomicBalanceConfig:
    """Тесты конфигурации экономического баланса."""
    
    def test_load_default_config(self):
        """Тест загрузки конфигурации по умолчанию."""
        config = EconomicBalanceConfig()
        
        assert "Unemployed" in config.income_coefficients
        assert config.income_coefficients["Unemployed"] == 0.0
        assert config.income_coefficients["Developer"] == 1.0
        
    def test_load_custom_config(self):
        """Тест загрузки пользовательской конфигурации."""
        custom_config = {
            "INCOME_COEFFICIENTS": {
                "TestProfession": 2.0
            },
            "DAILY_EXPENSES": {
                "TestProfession": 1.5
            },
            "BALANCE_SETTINGS": {
                "enable_income_system": False
            }
        }
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.yaml', delete=False) as f:
            yaml.dump(custom_config, f)
            config_path = f.name
        
        try:
            config = EconomicBalanceConfig(config_path)
            assert config.income_coefficients["TestProfession"] == 2.0
            assert config.daily_expenses["TestProfession"] == 1.5
            assert config.balance_settings["enable_income_system"] is False
        finally:
            Path(config_path).unlink()


class TestEconomicBalanceManager:
    """Тесты менеджера экономического баланса."""
    
    @pytest.fixture
    def manager(self):
        """Создает менеджер с тестовой конфигурацией."""
        return EconomicBalanceManager()
    
    @pytest.fixture
    def test_person(self):
        """Создает тестового агента."""
        return Person(
            id=uuid4(),
            profession="Developer",
            first_name="Test",
            last_name="Person",
            gender="male",
            date_of_birth=date(1990, 1, 1),
            financial_capability=3.0,
            social_status=2.5,
            energy_level=4.0,
            time_budget=2.0,
            actions_today=5
        )
    
    def test_calculate_daily_income(self, manager, test_person):
        """Тест расчета дневного дохода."""
        income = manager.calculate_daily_income(test_person)
        
        # Базовый доход = 3.0 * 1.0 = 3.0 (Developer coefficient)
        # Бонус за статус = 3.0 * (2.5 / 5.0) = 1.5
        # Итого = 3.0 + 1.5 = 4.5
        expected_income = 3.0 + (3.0 * 2.5 / 5.0)
        assert abs(income - expected_income) < 0.01
    
    def test_calculate_daily_income_unemployed(self, manager):
        """Тест расчета дохода для безработного."""
        unemployed = Person(
            id=uuid4(),
            profession="Unemployed",
            financial_capability=1.0,
            social_status=1.0
        )
        
        income = manager.calculate_daily_income(unemployed)
        assert income == 0.0  # Безработные не получают доход
    
    def test_calculate_daily_expenses(self, manager, test_person):
        """Тест расчета ежедневных расходов."""
        expenses = manager.calculate_daily_expenses(test_person)
        
        # Developer должен тратить 2.0 согласно конфигурации
        assert expenses == 2.0
    
    def test_apply_energy_cost(self, manager, test_person):
        """Тест применения затрат энергии."""
        initial_energy = test_person.energy_level
        
        cost = manager.apply_energy_cost(test_person, "post")
        
        # Базовая трата (0.3) + трата за пост (0.2) = 0.5
        expected_cost = 0.5
        assert abs(cost - expected_cost) < 0.01
        assert test_person.energy_level == initial_energy - expected_cost
    
    def test_apply_energy_cost_minimum_zero(self, manager):
        """Тест что энергия не может стать отрицательной."""
        low_energy_person = Person(
            id=uuid4(),
            profession="Developer",
            energy_level=0.1
        )
        
        manager.apply_energy_cost(low_energy_person, "post")
        assert low_energy_person.energy_level == 0.0
    
    def test_start_day(self, manager, test_person):
        """Новый день: свежее время, расходы, счётчики с нуля; силы возвращает только сон."""
        test_person.time_budget = 1.0
        test_person.energy_level = 2.0
        test_person.financial_capability = 3.0
        test_person.purchases_today = 3
        test_person.actions_today = 5

        manager.start_day(test_person)

        assert test_person.time_budget == 4.0  # Максимум для Developer
        assert test_person.financial_capability == pytest.approx(1.0)  # расходы Developer 2.0
        assert test_person.energy_level == 2.0
        assert test_person.purchases_today == 0
        assert test_person.actions_today == 0

    def test_pay_shift_follows_worked_hours(self, manager, test_person):
        """Платят за отработанное, а не просто за наступление утра."""
        test_person.baseline_finance = 1.0
        test_person.financial_capability = 0.0
        half = manager.pay_shift(test_person, 0.5)
        test_person.financial_capability = 0.0
        assert manager.pay_shift(test_person, 1.0) == pytest.approx(2 * half) and half > 0
        test_person.financial_capability = 0.0
        assert manager.pay_shift(test_person, 0.0) == 0.0

    def test_track_status_change(self, manager, test_person):
        """Тест отслеживания изменений социального статуса."""
        person_id = str(test_person.id)
        
        manager.track_status_change(test_person, 0.3)
        manager.track_status_change(test_person, 0.2)
        
        # Проверяем что изменения накапливаются
        assert manager._daily_status_changes[person_id] == 0.5
    

class TestEconomicBalanceIntegration:
    """Интеграционные тесты экономической модели."""
    
    def test_full_day_cycle(self):
        """Тест полного дневного цикла агента."""
        manager = EconomicBalanceManager()
        
        # Создаем агента
        agent = Person(
            id=uuid4(),
            profession="Businessman",
            financial_capability=4.0,
            social_status=3.0,
            energy_level=5.0,
            time_budget=3.0,
            actions_today=0,
            purchases_today=0
        )
        
        initial_financial = agent.financial_capability
        
        # Симулируем дневную активность
        for _ in range(5):
            # Действия тратят энергию
            manager.apply_energy_cost(agent, "post")
            agent.actions_today += 1
            
            # Отслеживаем рост статуса
            manager.track_status_change(agent, 0.1)
        
        # Смена, сон и новый день
        manager.pay_shift(agent, 1.0)
        assert agent.financial_capability > initial_financial
        manager.start_day(agent)
        
        # Проверяем что время восстановилось
        assert agent.time_budget == 3.0  # Максимум для Businessman
        
        # Проверяем что счетчики сброшены
        assert agent.actions_today == 0
        assert agent.purchases_today == 0
    
    def test_profession_differentiation(self):
        """Тест дифференциации по профессиям."""
        manager = EconomicBalanceManager()
        
        # Создаем агентов разных профессий
        businessman = Person(
            id=uuid4(),
            profession="Businessman",
            financial_capability=3.0,
            social_status=2.0,
            actions_today=5
        )
        
        unemployed = Person(
            id=uuid4(),
            profession="Unemployed",
            financial_capability=3.0,
            social_status=2.0,
            actions_today=5
        )
        
        # Бизнесмен получает доход, безработный нет
        assert manager.pay_shift(businessman, 1.0) > 0
        assert manager.pay_shift(unemployed, 1.0) == 0

        # Расходы отличаются, а безработному помогает пособие
        assert manager.calculate_daily_expenses(businessman) > manager.calculate_daily_expenses(unemployed)
        unemployed.financial_capability = 0.0
        manager.start_day(unemployed)
        assert unemployed.financial_capability > 0

    def test_energy_balance(self):
        """Тест баланса энергии в течение дня."""
        manager = EconomicBalanceManager()
        
        agent = Person(
            id=uuid4(),
            profession="Developer",
            energy_level=5.0
        )
        
        # Симулируем активность в течение дня
        total_cost = 0
        for action_type in ["post", "purchase_L1", "selfdev", "post"]:
            cost = manager.apply_energy_cost(agent, action_type)
            total_cost += cost
        
        # Энергия должна уменьшиться
        assert agent.energy_level < 5.0
        assert agent.energy_level == pytest.approx(5.0 - total_cost)
        

if __name__ == "__main__":
    pytest.main([__file__, "-v"])