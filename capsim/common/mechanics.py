"""Настройки механик общества из config/mechanics.yaml."""

from pathlib import Path
from typing import Any, Dict

import yaml

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "mechanics.yaml"
MECHANICS: Dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


def headcount(total: int, known_professions: Any) -> Dict[str, int]:
    """
    Делит людей по профессиям пропорционально долям, без остатка.

    Профессии, которых нет в справочнике, пропускаются.
    """
    shares = {p: s for p, s in MECHANICS["POPULATION"].items() if s > 0 and p in known_professions}
    whole = sum(shares.values())
    exact = {p: total * s / whole for p, s in shares.items()}
    counts = {p: int(n) for p, n in exact.items()}
    # Недостающих получают те, кого сильнее всего обделило округление
    for p in sorted(exact, key=lambda p: exact[p] - counts[p], reverse=True)[: total - sum(counts.values())]:
        counts[p] += 1
    return counts
