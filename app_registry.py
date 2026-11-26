# ═══ app_registry.py ═════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : метаданные приложений и сборка команды их запуска
# ЗАВИСИТ ОТ : chart_data
# ИСПОЛЬЗУЮТ  : run.py, ui_launcher
# ──────────────────────────────────────────────────────────────────────
"""Реестр приложений: единые метаданные и команда запуска.

Используется и лаунчером, и CLI-режимом ``run.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

from chart_data import N_POINTS

#: Корень проекта — папка, в которой лежит этот модуль. Важно: именно parent,
#: а не parents[1]. Раньше (когда файл был в подпакете) хватало parents[1],
#: после переезда в корень это давало каталог НА УРОВЕНЬ ВЫШЕ, и дочерние
#: процессы запускались с чужим cwd → "No module named ui_tk" и ни одного окна.
ROOT = Path(__file__).resolve().parent

APPS: dict[str, dict[str, str]] = {
    "tk": {
        "title": "Tkinter",
        "canvas": "FigureCanvasTkAgg",
        "module": "ui_tk",
        "note": "Входит в стандартную поставку Python. Минимум зависимостей,\n"
                "canvas позиционируется через place() — самая жёсткая\n"
                "гарантия рамки из трёх вариантов.",
    },
    "qt": {
        "title": "PyQt6",
        "canvas": "FigureCanvasQTAgg",
        "module": "ui_qt",
        "note": "Нативные сигналы/слоты, отличный HiDPI, предсказуемый layout.\n"
                "Тяжёлая зависимость (~90 МБ Qt6), лицензия GPL/коммерческая.",
    },
    "wx": {
        "title": "wxPython",
        "canvas": "FigureCanvasWxAgg",
        "module": "ui_wx",
        "note": "Нативные контролы ОС, sizer-раскладка, LGPL. Хорош для\n"
                "десктопных корпоративных приложений.",
    },
}

ORDER = ("tk", "qt", "wx")


def child_cmd(key: str, duration: float = 0.0, stress: bool = False,
              points: int = N_POINTS) -> list[str]:
    """Команда запуска приложения в отдельном процессе (свой event loop)."""
    cmd = [sys.executable, "-m", APPS[key]["module"]]
    if duration:
        cmd += ["--duration", str(int(duration))]
    if stress:
        cmd += ["--stress"]
    if points and points != N_POINTS:
        cmd += ["--points", str(points)]
    return cmd
