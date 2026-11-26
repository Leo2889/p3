# ═══ module_reloader.py ═════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : выгружает модуль графиков из памяти (sys.modules), собирает
#              мусор и импортирует заново, показывая дельту RSS
# ЗАВИСИТ ОТ : psutil, loguru, logging_setup
# ИСПОЛЬЗУЮТ  : ui_launcher (кнопка), run.py (--reload N)
# ──────────────────────────────────────────────────────────────────────
"""Горячая перезагрузка модуля: полная выгрузка и повторный импорт.

Обычный ``importlib.reload()`` переиспользует уже загруженный модуль: старый
объект остаётся жить в ``sys.modules``, а вместе с ним и всё, что он держал
(данные, фигуры, кэши). Здесь другой сценарий, как просили на практике:
**выгрузить из памяти и запустить заново**.

Порядок действий:

1. запоминаем идентификатор текущего объекта модуля и список его подмодулей;
2. удаляем их из ``sys.modules`` — после этого никто не может получить
   старый объект через импорт;
3. ``gc.collect()`` — освобождаем то, на что больше нет ссылок;
4. импортируем заново и проверяем, что объект действительно новый и что
   обязательные атрибуты (``render``) на месте;
5. считаем RSS до/после и пишем всё в лог.

Честное ограничение, которое важно не замалчивать: третий шаг освобождает
только то, на что не осталось ссылок. Если окно-владелец держит модуль в
атрибуте (``self.backend = chart_plotly``), старый объект останется жить до
тех пор, пока атрибут не перезапишут. Поэтому результат содержит
``stale_refs`` — список модулей, которые всё ещё ссылаются на старую версию.
"""

from __future__ import annotations

import gc
import importlib
import os
import sys
import time
from dataclasses import dataclass, field

import psutil
from loguru import logger

#: Что обязано быть у перезагружаемого модуля, чтобы считать его рабочим.
REQUIRED_ATTRS = ("render",)


@dataclass
class ReloadResult:
    """Итог одной перезагрузки — то, что показываем в окне и в логе."""

    module: str
    ok: bool
    old_id: int = 0
    new_id: int = 0
    #: True, если после импорта маркер старого объекта исчез — модуль действительно новый.
    #: Сравнивать только id() нельзя: CPython переиспользует адрес, и свежий модуль
    #: иногда получает тот же id, что выглядит как «объект не заменился».
    fresh_object: bool = True
    unloaded: list[str] = field(default_factory=list)
    stale_refs: list[str] = field(default_factory=list)
    rss_before_mb: float = 0.0
    rss_after_mb: float = 0.0
    seconds: float = 0.0
    error: str = ""

    @property
    def object_changed(self) -> bool:
        return self.ok and self.fresh_object

    @property
    def rss_delta_mb(self) -> float:
        return round(self.rss_after_mb - self.rss_before_mb, 2)

    def summary(self) -> str:
        if not self.ok:
            return f"{self.module}: ошибка — {self.error}"
        verdict = "новый объект" if self.object_changed else "объект тот же (!)"
        return (
            f"{self.module}: {verdict}, выгружено {len(self.unloaded)} записей, "
            f"RSS {self.rss_before_mb:.1f} → {self.rss_after_mb:.1f} МБ "
            f"({self.rss_delta_mb:+.1f}), {self.seconds * 1000:.0f} мс"
        )


def _rss_mb() -> float:
    return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)


def _module_names(module_name: str) -> list[str]:
    """Сам модуль и его подмодули, которые сейчас загружены."""
    prefix = module_name + "."
    return sorted(n for n in list(sys.modules) if n == module_name or n.startswith(prefix))


def _find_stale_refs(module_name: str, old_object) -> list[str]:
    """Кто из загруженных модулей держит ссылку на старый объект модуля."""
    holders: list[str] = []
    for name, mod in list(sys.modules.items()):
        if mod is None or name == module_name or name.startswith(module_name + "."):
            continue
        namespace = getattr(mod, "__dict__", None)
        if not isinstance(namespace, dict):
            continue
        if any(value is old_object for value in list(namespace.values())):
            holders.append(name)
    return sorted(holders)


def reload_module(module_name: str, *, required: tuple[str, ...] = REQUIRED_ATTRS) -> ReloadResult:
    """Полностью выгружает модуль и импортирует его заново."""
    started = time.perf_counter()
    result = ReloadResult(module=module_name, ok=False, rss_before_mb=_rss_mb())

    try:
        current = importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - сообщаем наверх, а не падаем
        result.error = f"первый импорт не удался: {exc}"
        result.seconds = time.perf_counter() - started
        result.rss_after_mb = _rss_mb()
        logger.error("Перезагрузка {}: {}", module_name, result.error)
        return result

    result.old_id = id(current)
    names = _module_names(module_name)
    result.stale_refs = _find_stale_refs(module_name, current)

    # Маркер на старом объекте: если после импорта его нет — модуль собран заново.
    sentinel = object()
    try:
        setattr(current, "_reload_sentinel", sentinel)
    except Exception:  # noqa: BLE001 - у некоторых модулей модуль может быть read-only
        sentinel = None

    for name in names:
        sys.modules.pop(name, None)
    result.unloaded = names
    del current
    gc.collect()

    try:
        fresh = importlib.import_module(module_name)
        importlib.invalidate_caches()
        missing = [attr for attr in required if not hasattr(fresh, attr)]
        if missing:
            raise AttributeError(f"после перезагрузки нет атрибутов: {', '.join(missing)}")
    except Exception as exc:  # noqa: BLE001
        result.error = f"повторный импорт не удался: {exc}"
        result.seconds = time.perf_counter() - started
        result.rss_after_mb = _rss_mb()
        logger.error("Перезагрузка {}: {}", module_name, result.error)
        return result

    result.new_id = id(fresh)
    result.fresh_object = sentinel is not None and getattr(fresh, "_reload_sentinel", None) is not sentinel
    result.ok = True
    result.seconds = time.perf_counter() - started
    result.rss_after_mb = _rss_mb()

    logger.info("Модуль {} перезагружен: {}", module_name, result.summary())
    if result.stale_refs:
        logger.warning(
            "Старая версия {} всё ещё удерживается: {}",
            module_name, ", ".join(result.stale_refs),
        )
    return result


def reload_many(module_names, *, required: tuple[str, ...] = REQUIRED_ATTRS) -> list[ReloadResult]:
    """Перезагружает список модулей по очереди (для CLI-проверки)."""
    return [reload_module(name, required=required) for name in module_names]
