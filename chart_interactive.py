# ═══ chart_interactive.py ═══════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : фасад над тремя интерактивными библиотеками: выбрать, отрисовать
#              HTML, открыть в браузере; не тянет их в память без надобности
# ЗАВИСИТ ОТ : chart_plotly, chart_bokeh, chart_altair (ленивый импорт), chart_model
# ИСПОЛЬЗУЮТ  : ui_launcher, run.py (--interactive)
# ──────────────────────────────────────────────────────────────────────
"""Единая точка входа в интерактивные графики.

Каждая библиотека живёт в своём модуле с одинаковым контрактом
``render(payload, path, title) -> Path``. Здесь только выбор и общая обвязка:
имя файла, каталог, открытие браузера, запись в лог.

Важная деталь для горячей перезагрузки: фасад **не хранит** объекты модулей,
а каждый раз берёт их через ``importlib.import_module``. Поэтому после
``module_reloader.reload_module("chart_plotly")`` следующий вызов рендера
пойдёт уже в новую версию, а не в старую, закешированную в атрибуте.
"""

from __future__ import annotations

import importlib
import time
import webbrowser
from pathlib import Path

from loguru import logger

#: Имя библиотеки → имя модуля проекта. Порядок = порядок в интерфейсе.
MODULES = {
    "plotly": "chart_plotly",
    "bokeh": "chart_bokeh",
    "altair": "chart_altair",
}

#: Пакет, который должен быть установлен, чтобы библиотека работала.
PACKAGES = {
    "plotly": "plotly",
    "bokeh": "bokeh",
    "altair": "altair",
}


def libraries() -> list[str]:
    return list(MODULES)


def installed(library: str) -> bool:
    """Установлен ли пакет библиотеки (без импорта — быстро и без побочек)."""
    from importlib.util import find_spec

    package = PACKAGES.get(library)
    if not package:
        return False
    try:
        return find_spec(package) is not None
    except (ImportError, ValueError):
        return False


def available() -> list[str]:
    """Библиотеки, которые реально можно запустить в этом окружении."""
    return [lib for lib in MODULES if installed(lib)]


def backend(library: str):
    """Возвращает модуль библиотеки (свежий объект из sys.modules)."""
    try:
        module_name = MODULES[library]
    except KeyError:
        raise ValueError(
            f"неизвестная библиотека {library!r}; доступны: {', '.join(MODULES)}"
        ) from None
    return importlib.import_module(module_name)


def describe(library: str) -> str:
    """Короткая подсказка по управлению мышью — для строки статуса."""
    try:
        module = backend(library)
    except Exception:  # noqa: BLE001 - подсказка не должна ломать UI
        return ""
    return getattr(module, "HINT", "")


def target_path(
    library: str,
    kind: str,
    log_dir: str | Path = "logs",
    out_dir: str | Path | None = None,
    per_library: bool = False,
) -> Path:
    """Куда писать HTML.

    ``out_dir`` задаёт общий каталог для всех графиков (``charts/``), а
    ``per_library=True`` раскладывает их по подпапкам: ``charts/plotly/``,
    ``charts/bokeh/``, ``charts/altair/``. По умолчанию всё остаётся в
    ``logs/`` — как было.
    """
    base = Path(out_dir) if out_dir else Path(log_dir)
    if per_library:
        base = base / library
    stamp = time.strftime("%Y%m%d_%H%M%S")
    return base / f"interactive_{library}_{kind}_{stamp}.html"


def render(
    payload,
    library: str = "plotly",
    *,
    log_dir: str | Path = "logs",
    title: str = "",
    open_browser: bool = True,
    out_dir: str | Path | None = None,
    per_library: bool = False,
) -> Path:
    """Рисует интерактивный график и (по умолчанию) открывает его в браузере."""
    module = backend(library)
    path = target_path(library, payload.kind, log_dir, out_dir, per_library)
    path.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    result = module.render(payload, path, title)
    elapsed_ms = (time.perf_counter() - started) * 1000

    if not Path(result).exists() or Path(result).stat().st_size == 0:
        raise RuntimeError(f"{library}: HTML не создан — {result}")

    size_kb = Path(result).stat().st_size / 1024
    logger.info(
        "{:<7} · {} · {} точек · {:.0f} мс · {:.0f} КБ → {}",
        library, payload.kind, payload.points_visible, elapsed_ms, size_kb, result,
    )
    if open_browser:
        open_in_browser(result)
    return Path(result)


def render_all(
    payload,
    *,
    log_dir: str | Path = "logs",
    title: str = "",
    open_browser: bool = False,
    out_dir: str | Path | None = None,
    per_library: bool = False,
) -> dict[str, Path]:
    """Рисует во всех доступных библиотеках. Ошибка одной не роняет остальные."""
    result: dict[str, Path] = {}
    for library in available():
        try:
            result[library] = render(
                payload, library, log_dir=log_dir, title=title, open_browser=open_browser,
                out_dir=out_dir, per_library=per_library,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("{}: рендер не удался — {}", library, exc)
    return result


def open_in_browser(path: str | Path) -> bool:
    """Открывает готовый HTML в браузере по умолчанию."""
    uri = Path(path).resolve().as_uri()
    try:
        ok = webbrowser.open(uri)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Не удалось открыть браузер: {}", exc)
        return False
    if ok:
        logger.debug("Открыт в браузере: {}", uri)
    else:
        logger.warning("Браузер не подтвердил открытие: {}", uri)
    return ok
