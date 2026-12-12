# ═══ chart_bank.py ═══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : столбики «сколько Flash занимает голосовой банк» по вариантам
# ЗАВИСИТ ОТ : matplotlib, numpy, theme, chart_render
# ИСПОЛЬЗУЮТ  : ui_bank
# ──────────────────────────────────────────────────────────────────────
"""Бюджет голосового банка как график: четыре варианта против трёх кодеков.

Данные — из сравнения «фразы / слова / морфемы / дифоны» (см.
``TTS-bank-comparison.md``). Смысл графика один: показать, где вариант
перестаёт влезать в 1 МБ внутреннего Flash, поэтому по оси Y — мегабайты,
а не проценты, и на графике стоит линия бюджета.

Цифры не «магические»: размер = длительность аудио × битрейт ÷ 8, всё
остальное — сколько единиц в банке и сколько длится одна единица.
"""

from __future__ import annotations

import numpy as np

import theme
from chart_render import style_axes

#: (подпись, число единиц, секунд на единицу) — как в сравнении вариантов.
VARIANTS: tuple[tuple[str, int, float], ...] = (
    ("Записанные\nфразы", 310, 2.00),
    ("Слова\n+ слоты", 240, 0.55),
    ("Морфемы:\nоснова + окончание", 170, 0.50),
    ("Дифоны\n(открытый словарь)", 2500, 0.110),
)

#: (подпись, битрейт кбит/с, цвет) — от тяжёлого к лёгкому.
CODECS: tuple[tuple[str, float, str], ...] = (
    ("IMA ADPCM 4 бит", 64.0, theme.WARN),
    ("Opus 16 кбит/с", 16.0, theme.DIST),
    ("Opus 12 кбит/с", 12.0, theme.ORIG),
)

#: Внутренний Flash типового M4F — та самая граница, из-за которой всё и затевалось.
BUDGET_MB = 1.0

#: Ширина одного столбика в долях шага по X.
BAR_WIDTH = 0.26


def size_mb(units: int, unit_sec: float, kbps: float) -> float:
    """Размер банка в мегабайтах: секунды × кбит/с ÷ 8 ÷ 1024."""
    return units * unit_sec * kbps / 8.0 / 1024.0


def table(kbps: float | None = None) -> list[tuple[str, float]]:
    """Строки «вариант → МБ» для одного кодека (или все три, если ``None``)."""
    rows = []
    for title, units, unit_sec in VARIANTS:
        if kbps is None:
            rows.append((title.replace("\n", " "), max(
                size_mb(units, unit_sec, codec_kbps) for _n, codec_kbps, _c in CODECS)))
        else:
            rows.append((title.replace("\n", " "), size_mb(units, unit_sec, kbps)))
    return rows


def fits_budget(units: int, unit_sec: float, kbps: float) -> bool:
    """Влезает ли вариант в бюджет при данном кодеке."""
    return size_mb(units, unit_sec, kbps) <= BUDGET_MB


def draw(fig, log_scale: bool = False):
    """Рисует график на уже существующей фигуре и возвращает ось.

    Ось создаётся одна и переиспользуется: окно не должно плодить художников
    на каждое переключение «лог. шкала».
    """
    ax = getattr(fig, "_bank_ax", None)
    if ax is None:
        ax = fig.add_axes((0.095, 0.155, 0.885, 0.735))
        fig._bank_ax = ax
        style_axes(ax, bg=theme.PLOT_BG, grid=theme.GRID, fg=theme.MUTED,
                   title="Голосовой банк: сколько Flash занимает каждый вариант")

    ax.clear()
    style_axes(ax, bg=theme.PLOT_BG, grid=theme.GRID, fg=theme.MUTED,
               title="Голосовой банк: сколько Flash занимает каждый вариант")

    x = np.arange(len(VARIANTS), dtype=float)
    offsets = (np.arange(len(CODECS)) - (len(CODECS) - 1) / 2.0) * BAR_WIDTH

    top = 0.0
    for index, (codec, kbps, color) in enumerate(CODECS):
        heights = [size_mb(units, unit_sec, kbps) for _t, units, unit_sec in VARIANTS]
        bars = ax.bar(x + offsets[index], heights, BAR_WIDTH, color=color,
                      edgecolor=theme.BG, linewidth=0.6, label=codec, zorder=3)
        for bar, height in zip(bars, heights):
            top = max(top, height)
            ax.annotate(
                _fmt_mb(height), (bar.get_x() + bar.get_width() / 2.0, height),
                textcoords="offset points", xytext=(0, 3), ha="center",
                fontsize=6.5, color=theme.MUTED, rotation=90, zorder=4,
            )

    # Линия бюджета: всё, что выше неё, в 1 МБ не влезает.
    ax.axhline(BUDGET_MB, color=theme.ERR, linewidth=1.0, linestyle="--", zorder=4)
    # Подпись ставим под линией в середине: справа она наезжала на подписи
    # столбиков, а слева попадала внутрь самого высокого столбика.
    ax.annotate(
        "1 МБ — внутренний Flash", (0.5, BUDGET_MB), xycoords=("axes fraction", "data"),
        ha="center", va="top", fontsize=7, color=theme.ERR, zorder=5,
    )

    ax.set_xticks(x)
    ax.set_xticklabels([title for title, _u, _s in VARIANTS], fontsize=7.5,
                       color=theme.MUTED)
    ax.tick_params(axis="y", labelsize=7)
    ax.set_ylabel("МБ", fontsize=8, color=theme.MUTED)
    ax.set_xlabel("вариант банка", fontsize=8, color=theme.MUTED)

    if log_scale:
        # Логарифм нужен из-за разброса в 40 раз: 0,12 МБ и 4,84 МБ на одной
        # линейной шкале не читаются вместе.
        ax.set_yscale("log")
        ax.set_ylim(0.06, max(top, BUDGET_MB) * 2.2)
        ax.grid(axis="y", which="major", color=theme.GRID, linewidth=0.7)
        ax.grid(axis="y", which="minor", color=theme.GRID, linewidth=0.3, alpha=0.5)
    else:
        ax.set_ylim(0.0, max(top, BUDGET_MB) * 1.18)

    ax.legend(loc="upper right", fontsize=7, frameon=False, labelcolor=theme.MUTED,
              ncols=3, handlelength=1.4, borderaxespad=0.3)
    return ax


def _fmt_mb(value: float) -> str:
    """Подпись столбика: до 0,1 МБ точность другая, иначе нули не читаются."""
    if value < 0.1:
        return f"{value * 1024:.0f} КБ"
    if value < 1.0:
        return f"{value:.2f}".replace(".", ",")
    return f"{value:.2f}".replace(".", ",")


def summary(log_scale: bool = False) -> str:
    """Строка-вывод: сколько вариантов влезает в бюджет при каждом кодеке."""
    parts = []
    for codec, kbps, _color in CODECS:
        fit = [title.replace("\n", " ") for title, units, sec in VARIANTS
               if fits_budget(units, sec, kbps)]
        parts.append(f"{codec}: {len(fit)} из {len(VARIANTS)}")
    return "влезает в 1 МБ — " + " · ".join(parts)
