"""Репозиторий без базы данных: для живого просмотра и тестов."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict
from uuid import uuid4

import yaml

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "simulation.yaml"


class InMemoryRepository:
    """
    Отдаёт движку конфигурацию из YAML и ничего не сохраняет.

    Полную историю запуска ведёт Journal, поэтому записи здесь не нужны.
    """

    def __init__(self) -> None:
        self.config: Dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))

    async def create_simulation_run(self, **_: Any) -> SimpleNamespace:
        return SimpleNamespace(run_id=uuid4())

    async def get_profession_attribute_ranges(self) -> Dict[str, Dict[str, tuple]]:
        return {
            profession: {name: tuple(bounds) for name, bounds in spec["attributes"].items()}
            for profession, spec in self.config["professions"].items()
        }

    async def load_affinity_map(self) -> Dict[str, Dict[str, float]]:
        return {}  # Person берёт встроенную карту BASE_AFFINITIES

    async def get_persons_count(self) -> int:
        return 0

    async def _nothing_found(self, *_: Any, **__: Any) -> list:
        return []

    get_persons_for_simulation = _nothing_found
    get_available_persons = _nothing_found
    get_active_trends = _nothing_found
    get_simulations_by_status = _nothing_found

    async def _ignore(self, *_: Any, **__: Any) -> None:
        return None

    sync_profession_config_from_yaml = _ignore
    bulk_create_persons = _ignore
    create_simulation_participant = _ignore
    update_simulation_status = _ignore
    force_complete_simulation = _ignore
    bulk_create_trends = _ignore
    bulk_create_person_attribute_history = _ignore
    bulk_update_simulation_participants = _ignore
    bulk_create_events = _ignore
    bulk_increment_trend_interactions = _ignore
    close = _ignore
