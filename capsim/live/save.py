"""
Сохранение идущего мира, чтобы он пережил перезапуск сервера.

Мир хранится как pickle: в очереди движка лежат сами события, и описывать каждое отдельно незачем.
Загрузка pickle может выполнить чужой код, поэтому файл лежит рядом с журналами, доступен только
владельцу и никогда не приходит от посетителей.
"""

import hashlib
import inspect
import logging
import os
import pickle
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional

logger = logging.getLogger(__name__)

# Здесь живут классы, объекты которых попадают в сохранение
SAVED_MODULES = ("capsim.domain", "capsim.engine.simulation_engine", "capsim.live.town", "capsim.live.season")


def shape(extra: Iterable[Callable] = (), names: Iterable[str] = ()) -> str:
    """
    Отпечаток устройства сохраняемых объектов: их поля и то, как они создаются.

    Правка поведения мир не губит, а новое поле делает старое сохранение непригодным:
    иначе мир упал бы посреди сезона.

    Args:
        extra: Функции, которые собирают сохраняемые словари
        names: Имена, на которые сохранение ссылается, например места города
    """
    parts = [sys.version.split(".")[1]]
    for name, module in sorted(sys.modules.items()):
        if not name.startswith(SAVED_MODULES):
            continue
        for title, kind in sorted(vars(module).items()):
            if inspect.isclass(kind) and kind.__module__ == name:
                parts.append(f"{name}.{title}{sorted(map(str, kind.__dict__.get('__annotations__', {}).items()))}")
                parts.append(_source(kind.__dict__.get("__init__")))
    parts.extend(_source(function) for function in extra)
    parts.extend(sorted(names))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _source(function: Any) -> str:
    try:
        return inspect.getsource(function)
    except (OSError, TypeError):  # конструктора нет или его написал dataclass
        return ""


def write(path: Path, stamp: str, state: Dict[str, Any]) -> None:
    data = stamp.encode() + b"\n" + pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.unlink(missing_ok=True)
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(data)
    draft.replace(path)


def read(path: Path, stamp: str) -> Optional[Dict[str, Any]]:
    """Сохранённый мир или None, если его нет, он испорчен или записан другой версией."""
    if not path.exists():
        return None
    try:
        saved, _, data = path.read_bytes().partition(b"\n")
        if saved.decode(errors="replace") != stamp:
            logger.warning("saved world belongs to another version, starting a new one")
            return None
        return pickle.loads(data)
    except Exception:
        logger.exception("saved world is unreadable, starting a new one")
        return None
