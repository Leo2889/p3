# ═══ chart_grid.py ═══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : сетка из трёх графиков и режим «один график + разница»
# ЗАВИСИТ ОТ : matplotlib, numpy, theme, chart_render
# ИСПОЛЬЗУЮТ  : ui_tk, ui_qt, ui_wx
# ──────────────────────────────────────────────────────────────────────
"""Графики сравнения «оригинал / искажение» — одинаково во всех трёх окнах.

Зачем отдельный модуль: раньше каждое окно строило одну ось и одну линию,
и код рисования дублировался трижды. Теперь раскладка живёт здесь, а окна
различаются только виджетами — сравнение библиотек остаётся «при прочих
равных».

Два режима
----------
``MODE_THREE`` — три графика одной библиотеки в одном окне:
    крупно сверху — искажённый сигнал (то, что было видно раньше),
    слева снизу — оригинал (чистый сигнал),
    справа снизу — наложение: оригинал и искажение разного цвета на одних осях.

``MODE_ONE`` — один крупный график: оригинал и искажение разного цвета плюс
    снизу узкая полоса разницы «искажение − оригинал». Это и есть ответ на
    вопрос «в чём именно отличие», без переключения между окнами.

Клик по любому графику переключает режим (и обратно), так что до сравнения
можно добраться мышью, а не только селектором в панели.

Инварианты
----------
* Все ``Line2D`` и ``Axes`` создаются ОДИН раз при сборке окна; переключение
  режима — это ``Axes.set_visible``. Новых художников на кадр не появляется,
  поэтому память не растёт (это проверяет ``tools/features_check.py``).
* Клиппинг включается явно, а число точек вне кадра считается на каждом
  кадре по каждому видимому графику (``check_bounds``).
"""

from __future__ import annotations

import numpy as np

import theme
from chart_render import check_bounds, enforce_clipping, style_axes

#: Три графика: искажение, оригинал, наложение.
MODE_THREE = "three"

#: Один график: оригинал + искажение + полоса разницы.
MODE_ONE = "one"

#: Порядок и подписи для селектора в панели.
MODE_CHOICES: tuple[str, ...] = (MODE_THREE, MODE_ONE)

MODE_LABELS: dict[str, str] = {
    MODE_THREE: "3 графика",
    MODE_ONE: "1 график",
}

MODE_HINTS: dict[str, str] = {
    MODE_THREE: "искажение · оригинал · наложение (клик по графику — крупно)",
    MODE_ONE: "оригинал и искажение разного цвета + полоса разницы",
}

#: Прямоугольники осей (left, bottom, width, height) в долях фигуры.
#: Подобраны так, чтобы подписи делений и заголовки не наезжали друг на друга.
RECT_DIST: tuple[float, float, float, float] = (0.070, 0.545, 0.916, 0.375)
RECT_ORIG: tuple[float, float, float, float] = (0.070, 0.080, 0.440, 0.355)
RECT_OVER: tuple[float, float, float, float] = (0.545, 0.080, 0.441, 0.355)
RECT_MAIN: tuple[float, float, float, float] = (0.070, 0.330, 0.916, 0.590)
RECT_DIFF: tuple[float, float, float, float] = (0.070, 0.075, 0.916, 0.140)

#: Толщина линий: на маленьких осях она меньше, иначе шум сливается в пятно.
LW_BIG = 1.0
LW_SMALL = 0.8


def label_for(mode: str) -> str:
    """Подпись режима для селектора."""
    return MODE_LABELS.get(mode, MODE_LABELS[MODE_THREE])


def mode_for_label(label: str) -> str:
    """Обратное преобразование: подпись селектора → режим."""
    for mode, text in MODE_LABELS.items():
        if text == label:
            return mode
    return MODE_THREE


def _fmt(value: float) -> str:
    return f"{value:.3f}".replace(".", ",")


def _diff_limits(diff: np.ndarray, fallback: float) -> tuple[float, float]:
    """Пределы полосы разницы: симметрично нулю, с запасом на пик.

    При нулевом искажении разница — ровные нули, и без искусственного зазора
    matplotlib получил бы вырожденный диапазон (предупреждение о ``ylim``).
    """
    if diff.size:
        peak = float(np.max(np.abs(diff)))
    else:
        peak = 0.0
    if peak < 1e-9:
        peak = max(abs(fallback) * 0.02, 1e-3)
    return -peak * 1.25, peak * 1.25


class ChartGrid:
    """Набор осей внутри одной ``Figure``: 3 графика или 1 график + разница."""

    def __init__(self, figure, title: str = "") -> None:
        self.fig = figure
        self.title = title
        self.mode: str = MODE_THREE
        self._on_mode = None
        self._payload = None

        # ---------------- режим «3 графика» ----------------
        self.ax_dist = self._axes(RECT_DIST, "искажение")
        (self.line_dist,) = self._line(self.ax_dist, theme.DIST, LW_BIG, "искажение")

        self.ax_orig = self._axes(RECT_ORIG, "оригинал")
        (self.line_orig,) = self._line(self.ax_orig, theme.ORIG, LW_SMALL, "оригинал")

        self.ax_over = self._axes(RECT_OVER, "наложение")
        (self.line_over_orig,) = self._line(self.ax_over, theme.ORIG, LW_SMALL, "оригинал")
        (self.line_over_dist,) = self._line(
            self.ax_over, theme.DIST, LW_SMALL, "искажение", zorder=4)
        self.ax_over.legend(loc="upper right", fontsize=6.5, frameon=False,
                            labelcolor=theme.MUTED, ncols=2, handlelength=1.4,
                            borderaxespad=0.2)

        # ---------------- режим «один график» ----------------
        self.ax_main = self._axes(RECT_MAIN, "оригинал + искажение")
        (self.line_main_orig,) = self._line(self.ax_main, theme.ORIG, 1.1, "оригинал")
        (self.line_main_dist,) = self._line(
            self.ax_main, theme.DIST, 1.3, "искажение", zorder=4)
        self.ax_main.legend(loc="upper right", fontsize=7, frameon=False,
                            labelcolor=theme.MUTED, ncols=2, handlelength=1.6,
                            borderaxespad=0.2)

        self.ax_diff = self._axes(RECT_DIFF, "разница")
        (self.line_diff,) = self._line(self.ax_diff, theme.DIFF, 0.9, "разница")
        # Нулевая линия: сразу видно, куда смещён шум, если появился сдвиг.
        self.ax_diff.axhline(0.0, color=theme.BORDER, linewidth=0.8, zorder=2)

        self.set_mode(MODE_THREE)

    # ------------------------------------------------------------ построение
    def _axes(self, rect, title: str):
        """Ось с единым оформлением. Создаётся один раз — на всю сессию."""
        ax = self.fig.add_axes(rect)
        style_axes(ax, bg=theme.PLOT_BG, grid=theme.GRID, fg=theme.MUTED, title=title)
        ax.tick_params(labelsize=7)
        ax.title.set_fontsize(8)
        return ax

    def _line(self, ax, color: str, width: float, label: str, zorder: int = 3):
        """Линия без данных. ``set_data`` дальше — и никаких новых объектов."""
        lines = ax.plot(
            [], [], color=color, linewidth=width, antialiased=True,
            clip_on=True, zorder=zorder, label=label,
        )
        enforce_clipping(ax, lines)
        return lines

    # --------------------------------------------------------------- режим
    def axes_visible(self) -> tuple:
        """Видимые сейчас оси — в порядке «сверху вниз, слева направо»."""
        if self.mode == MODE_THREE:
            return (self.ax_dist, self.ax_orig, self.ax_over)
        return (self.ax_main, self.ax_diff)

    def set_mode(self, mode: str) -> str:
        """Переключение вида. Никаких удалений/созданий художников."""
        self.mode = MODE_ONE if mode == MODE_ONE else MODE_THREE
        three = self.mode == MODE_THREE
        for ax in (self.ax_dist, self.ax_orig, self.ax_over):
            ax.set_visible(three)
        for ax in (self.ax_main, self.ax_diff):
            ax.set_visible(not three)
        return self.mode

    def toggle_mode(self) -> str:
        return self.set_mode(MODE_ONE if self.mode == MODE_THREE else MODE_THREE)

    # ---------------------------------------------------------------- клики
    def connect(self, canvas, on_mode=None) -> None:
        """Клик по графику — вход в сравнение (и обратно).

        ``canvas`` — любой бэкенд matplotlib: у Tk/Qt/wx это одна и та же
        ``FigureCanvasBase.mpl_connect``.
        """
        self._on_mode = on_mode
        canvas.mpl_connect("button_press_event", self._on_press)

    def _on_press(self, event) -> None:
        if event.inaxes is None:
            return
        mode = self.toggle_mode()
        if self._on_mode is not None:
            self._on_mode(mode)

    # ------------------------------------------------------------ отрисовка
    def render(self, payload) -> int:
        """Кадр: данные, пределы, заголовки. Возвращает число точек вне кадра."""
        self._payload = payload
        x = payload.x
        y = payload.y
        clean = payload.y_clean if payload.y_clean is not None else y
        if clean.size != y.size:      # кадр пришёл без чистого ряда
            clean = y
        diff = y - clean
        xlim = payload.xlim
        ylim = payload.ylim
        n = payload.points_visible
        kind = payload.kind

        rms, peak = payload.diff_stats() if payload.y_clean is not None else (0.0, 0.0)
        tail = f"{n:,} точек в кадре".replace(",", " ")

        violations = 0
        if self.mode == MODE_THREE:
            self.line_dist.set_data(x, y)
            self._limits(self.ax_dist, xlim, ylim)
            self.ax_dist.set_title(f"{kind} · искажение · {tail}")
            violations += check_bounds(xlim, ylim, x, y)

            self.line_orig.set_data(x, clean)
            self._limits(self.ax_orig, xlim, ylim)
            self.ax_orig.set_title(f"{kind} · оригинал · {tail}")
            violations += check_bounds(xlim, ylim, x, clean)

            self.line_over_orig.set_data(x, clean)
            self.line_over_dist.set_data(x, y)
            self._limits(self.ax_over, xlim, ylim)
            self.ax_over.set_title(f"наложение · Δ RMS {_fmt(rms)} · пик {_fmt(peak)}")
            violations += check_bounds(xlim, ylim, x, clean)
            violations += check_bounds(xlim, ylim, x, y)
        else:
            self.line_main_orig.set_data(x, clean)
            self.line_main_dist.set_data(x, y)
            self._limits(self.ax_main, xlim, ylim)
            self.ax_main.set_title(
                f"{kind} · оригинал и искажение · {tail} · Δ RMS {_fmt(rms)}")
            violations += check_bounds(xlim, ylim, x, clean)
            violations += check_bounds(xlim, ylim, x, y)

            lo, hi = _diff_limits(diff, ylim[1] - ylim[0])
            self.line_diff.set_data(x, diff)
            self._limits(self.ax_diff, xlim, (lo, hi))
            self.ax_diff.set_title(f"разница «искажение − оригинал» · Δ RMS {_fmt(rms)}")
            violations += check_bounds(xlim, (lo, hi), x, diff)

        # Клиппинг подтверждаем после каждой смены данных/лимитов.
        for ax in self.axes_visible():
            enforce_clipping(ax, [ln for ln in ax.get_lines()])
        return violations

    @staticmethod
    def _limits(ax, xlim, ylim) -> None:
        ax.set_xlim(xlim)
        ax.set_ylim(ylim)

    # -------------------------------------------------------------- сводка
    def summary(self) -> str:
        """Строка для заголовка окна: режим и что на нём видно."""
        if self._payload is None:
            return label_for(self.mode)
        rms, peak = self._payload.diff_stats()
        return (f"{label_for(self.mode)} · Δ RMS {_fmt(rms)} · пик {_fmt(peak)}")
