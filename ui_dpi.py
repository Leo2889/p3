# ═══ ui_dpi.py ═══════════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : узнаёт DPI и масштаб монитора и подгоняет под них размеры окна
# ЗАВИСИТ ОТ : только стандартная библиотека (ctypes на Windows)
# ИСПОЛЬЗУЮТ  : ui_tk, ui_qt, ui_wx, ui_launcher, run.py
# ──────────────────────────────────────────────────────────────────────
"""Масштаб интерфейса под монитор.

Зачем это нужно. Программа, которая не сообщает Windows «я умею DPI»,
получает растянутую bitmap-картинку на мониторе 150 %: текст мыльный,
линии графика толщиной в два пикселя. Обратная крайность — объявить
себя DPI-aware и оставить размеры в пикселях: тогда на 4K всё
превращается в мелкую сетку.

Поэтому здесь три шага:

1. :func:`enable_awareness` — до создания окна сообщаем Windows, что
   масштабируемся сами (Per-Monitor V2, затем Per-Monitor, затем System);
2. :func:`screen_info` — читаем DPI монитора, на котором окно находится
   (``GetDpiForWindow``), и получаем коэффициент ``dpi / 96``;
3. :func:`apply_tk` / :func:`scaled` — умножаем на этот коэффициент
   размеры окна и панели, а в Tkinter задаём ``tk scaling`` (пикселей
   на пункт), чтобы кегли и отступы росли вместе с масштабом.

Проверить, что видит программа, можно без запуска окна:

    python -m ui_dpi
"""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

#: DPI, при котором масштаб считается 100 %.
BASE_DPI = 96.0

#: Что уже сделали — повторный вызов SetProcessDpiAwareness не нужен и вреден.
_AWARE_DONE = False
_AWARE_MODE = ""


@dataclass(frozen=True)
class ScreenInfo:
    """Параметры монитора, под которые подгоняется интерфейс."""

    width: int
    height: int
    dpi: float
    scale: float
    mode: str = ""

    @property
    def scale_pct(self) -> int:
        return int(round(self.scale * 100))

    def label(self) -> str:
        return (f"Экран {self.width}×{self.height} · DPI {self.dpi:.0f} · "
                f"масштаб {self.scale_pct}%")


def enable_awareness() -> str:
    """Сообщает Windows, что приложение масштабирует себя само.

    Вызывать **до** создания окна (Tk/Qt/wx) — иначе Windows уже
    зафиксирует режим и пер-monitor переключить не получится.

    Возвращает название применённого режима: ``PerMonitorV2``,
    ``PerMonitor``, ``System`` или ``—`` (не Windows / не вышло).
    """
    global _AWARE_DONE, _AWARE_MODE
    if _AWARE_DONE:
        return _AWARE_MODE
    _AWARE_DONE = True

    if sys.platform != "win32":
        _AWARE_MODE = "не Windows"
        return _AWARE_MODE

    user32 = ctypes.windll.user32
    # PER_MONITOR_AWARE_V2 = -4: окно переезжает между мониторами с разным DPI
    # и перерисовывается без размытия.
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            _AWARE_MODE = "PerMonitorV2"
            return _AWARE_MODE
    except (AttributeError, OSError):
        pass

    try:
        # 2 = PROCESS_PER_MONITOR_DPI_AWARE (Windows 8.1+)
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            _AWARE_MODE = "PerMonitor"
            return _AWARE_MODE
    except (AttributeError, OSError):
        pass

    try:
        if user32.SetProcessDPIAware():
            _AWARE_MODE = "System"
            return _AWARE_MODE
    except (AttributeError, OSError):
        pass

    _AWARE_MODE = "—"
    return _AWARE_MODE


def _dpi_for_window(hwnd: int | None) -> float:
    """DPI окна (или системы, если окна ещё нет). 96 при любой ошибке."""
    if sys.platform != "win32":
        return BASE_DPI
    user32 = ctypes.windll.user32
    try:
        if hwnd:
            dpi = user32.GetDpiForWindow(ctypes.c_void_p(int(hwnd)))
            if dpi:
                return float(dpi)
    except (AttributeError, OSError):
        pass
    try:
        dpi = user32.GetDpiForSystem()
        if dpi:
            return float(dpi)
    except (AttributeError, OSError):
        pass
    try:
        # Совсем старые сборки: DPI через контекст экрана.
        hdc = user32.GetDC(0)
        dpi = ctypes.windll.gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
        user32.ReleaseDC(0, hdc)
        if dpi:
            return float(dpi)
    except (AttributeError, OSError):
        pass
    return BASE_DPI


def _screen_size() -> tuple[int, int]:
    """Размер основного экрана в физических пикселях."""
    if sys.platform != "win32":
        return 1920, 1080
    try:
        user32 = ctypes.windll.user32
        return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
    except (AttributeError, OSError):
        return 1920, 1080


def screen_info(hwnd: int | None = None) -> ScreenInfo:
    """DPI и масштаб монитора, на котором находится окно ``hwnd``."""
    dpi = _dpi_for_window(hwnd)
    width, height = _screen_size()
    return ScreenInfo(
        width=width,
        height=height,
        dpi=dpi,
        scale=max(0.75, min(4.0, dpi / BASE_DPI)),
        mode=_AWARE_MODE,
    )


def scaled(value: float, scale: float) -> int:
    """Пиксели проекта (при 96 DPI) → пиксели текущего монитора."""
    return int(round(float(value) * float(scale)))


# ──────────────────────────────────────────────────────────────────────
#  Tkinter: единственная библиотека, которой масштаб нужно задавать руками
# ──────────────────────────────────────────────────────────────────────
def apply_tk(root, info: ScreenInfo | None = None) -> ScreenInfo:
    """Настраивает Tk под DPI: шрифты в пунктах и шаг пикселей на пункт.

    ``tk scaling`` — это «сколько пикселей в одном пункте». По умолчанию Tk
    берёт 96/72 ≈ 1.33 и на 150 % рисует мелко; правильное значение —
    ``dpi / 72``. После этого все размеры шрифтов в пунктах и отступы,
    заданные в текстовых единицах, растут вместе с монитором.
    """
    info = info or screen_info()
    try:
        root.tk.call("tk", "scaling", info.dpi / 72.0)
    except Exception:  # noqa: BLE001 — масштаб не должен мешать запуску
        pass
    return info


def main() -> int:
    """``python -m ui_dpi`` — что программа думает про монитор."""
    mode = enable_awareness()
    info = screen_info()
    print(f"Режим DPI      : {mode}")
    print(f"Экран          : {info.width}×{info.height} px")
    print(f"DPI            : {info.dpi:.0f} (база {BASE_DPI:.0f})")
    print(f"Масштаб        : {info.scale_pct}% (коэффициент {info.scale:.2f})")
    print(f"Строка для UI  : {info.label()}")
    print(f"Панель 380 px  : {scaled(380, info.scale)} px на этом мониторе")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
