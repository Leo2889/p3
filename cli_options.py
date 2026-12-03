# ═══ cli_options.py ══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : общие ключи командной строки для трёх приложений
# ЗАВИСИТ ОТ : chart_data
# ИСПОЛЬЗУЮТ  : ui_tk, ui_qt, ui_wx
# ──────────────────────────────────────────────────────────────────────
"""Общий набор аргументов командной строки для всех трёх приложений."""

from __future__ import annotations

import argparse

import chart_data as data_mod


def build_parser(description: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--points", type=int, default=data_mod.N_POINTS,
                   help=f"точек на кадр (по умолчанию {data_mod.N_POINTS})")
    p.add_argument("--interval", type=int, default=1000,
                   help="период замера памяти, мс (по умолчанию 1000)")
    p.add_argument("--stress-interval", type=int, default=500,
                   help="период авто-перерисовки, мс (по умолчанию 500)")
    p.add_argument("--stress", action="store_true",
                   help="сразу включить стресс-тест (авто-перерисовку)")
    p.add_argument("--duration", type=float, default=0.0,
                   help="автостоп через N секунд (3600 = часовой прогон), 0 — до закрытия окна")
    p.add_argument("--log-dir", default="logs", help="каталог для CSV/отчётов")
    p.add_argument("--seed", type=int, default=None, help="фиксировать генератор случайных чисел")
    p.add_argument("--growth", dest="growth", action="store_true", default=True,
                   help="дописывать точки в конец ряда (включено по умолчанию)")
    p.add_argument("--no-growth", dest="growth", action="store_false",
                   help="пересобирать кадр целиком (старое поведение)")
    p.add_argument("--growth-step", type=float, default=0.07, metavar="0.07",
                   help="доля новых точек за шаг роста (по умолчанию 7%%)")
    p.add_argument("--distortion", type=float, default=data_mod.DISTORTION_DEFAULT,
                   metavar="PCT",
                   help="искажение сигнала в процентах 0…100 (по умолчанию 0)")
    p.add_argument("--log-level", default="INFO",
                   choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                   help="уровень логирования loguru (по умолчанию INFO)")
    return p
