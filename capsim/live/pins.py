"""Закреплённые обсуждения: что сейчас горячо и когда оно остыло."""

from typing import Dict, List, Tuple

HALF_LIFE_MIN = 180.0  # за три часа мира без новых ответов интерес падает вдвое
REPLY_HEAT = 3.0       # ответ стоит трёх задетых читателей
MAX_PINNED = 3
# Пороги на одного жителя: в большом городе и шум больше
PIN_FROM = 0.9
UNPIN_BELOW = 0.4      # ниже порога закрепления, чтобы пост не мигал на границе
FORGET_BELOW = 0.5


class Pins:
    """Копит жар каждой ветки; со временем он уходит сам."""

    def __init__(self) -> None:
        self.pinned: List[str] = []
        self._heat: Dict[str, Tuple[float, float]] = {}  # ветка -> жар и минута, когда он измерен

    def heat(self, root: str, now: float) -> float:
        value, since = self._heat.get(root, (0.0, now))
        return value * 0.5 ** (max(0.0, now - since) / HALF_LIFE_MIN)

    def warm(self, root: str, amount: float, now: float) -> None:
        self._heat[root] = (self.heat(root, now) + amount, now)

    def drop(self, root: str) -> None:
        self._heat.pop(root, None)

    def refresh(self, now: float, residents: int) -> bool:
        """
        Пересматривает закреплённое.

        Returns:
            Изменился ли состав
        """
        heats = {root: self.heat(root, now) for root in self._heat}
        for root in [r for r, heat in heats.items() if heat < FORGET_BELOW]:
            del self._heat[root], heats[root]
        kept = [r for r in self.pinned if heats.get(r, 0.0) >= UNPIN_BELOW * residents]
        hottest = sorted((r for r, heat in heats.items() if heat >= PIN_FROM * residents and r not in kept),
                         key=heats.__getitem__, reverse=True)
        pinned = kept + hottest[:MAX_PINNED - len(kept)]
        changed = pinned != self.pinned
        self.pinned = pinned
        return changed
