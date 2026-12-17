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
from matplotlib.patches import Rectangle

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
#: Подобраны так, чтобы подписи делений и заголовки не наезжали друг на друга,
#: а под каждым графиком оставалась полоса прокрутки (``*_S``).
RECT_DIST: tuple[float, float, float, float] = (0.070, 0.585, 0.916, 0.335)
RECT_DIST_S: tuple[float, float, float, float] = (0.070, 0.553, 0.916, 0.012)
RECT_ORIG: tuple[float, float, float, float] = (0.070, 0.135, 0.440, 0.315)
RECT_ORIG_S: tuple[float, float, float, float] = (0.070, 0.083, 0.440, 0.012)
RECT_OVER: tuple[float, float, float, float] = (0.545, 0.135, 0.441, 0.315)
RECT_OVER_S: tuple[float, float, float, float] = (0.545, 0.083, 0.441, 0.012)
RECT_MAIN: tuple[float, float, float, float] = (0.070, 0.400, 0.916, 0.520)
RECT_MAIN_S: tuple[float, float, float, float] = (0.070, 0.370, 0.916, 0.012)
RECT_DIFF: tuple[float, float, float, float] = (0.070, 0.175, 0.916, 0.145)
RECT_DIFF_S: tuple[float, float, float, float] = (0.070, 0.123, 0.916, 0.012)

#: Минимальная ширина ручки прокрутки в долях окна — иначе на сильном зуме
#: её невозможно ухватить мышью.
MIN_HANDLE = 0.02

#: Толщина линий: на маленьких осях она меньше, иначе шум сливается в пятно.
LW_BIG = 1.0
LW_SMALL = 0.8
#: Оригинал рисуется чуть плотнее прочего: белая линия и так ярче синей,
#: но на шуме тонкая нить рвётся на пиксели.
LW_ORIG = 0.95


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


class _Strip:
    """Горизонтальная полоса прокрутки, нарисованная внутри самой фигуры.

    Почему не родной виджет тулкита: полоса нужна под КАЖДЫМ графиком, а окна
    на Tk/Qt/wx считают раскладку по-своему. Ось matplotlib даёт один и тот же
    вид и одно и то же поведение во всех трёх окнах, а дробное ``lo`` — плавное
    перетаскивание без шагов «по 10 %», как у системного скроллбара.
    """

    def __init__(self, ax) -> None:
        self.ax = ax
        # Ручка — тонкая пилюля внутри жёлоба. Раньше это был прямоугольник
        # во всю высоту полосы с обводкой: на тёмном фоне он читался как
        # синяя «заплатка» под графиком, а не как полоса прокрутки.
        self.handle = Rectangle(
            (0.0, 0.18), 1.0, 0.64, facecolor=theme.DIST, alpha=0.75,
            edgecolor="none", linewidth=0.0,
            transform=ax.transAxes, clip_on=True, zorder=3,
        )
        ax.add_patch(self.handle)

    def set_window(self, lo: float, hi: float) -> None:
        """Ручка показывает, какая часть истории сейчас в кадре."""
        span = min(max(hi - lo, MIN_HANDLE), 1.0)
        left = min(max(lo, 0.0), 1.0 - span)
        self.handle.set_x(left)
        self.handle.set_width(span)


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
        (self.line_orig,) = self._line(self.ax_orig, theme.ORIG, LW_ORIG, "оригинал")

        self.ax_over = self._axes(RECT_OVER, "наложение")
        (self.line_over_orig,) = self._line(self.ax_over, theme.ORIG, LW_ORIG, "оригинал")
        (self.line_over_dist,) = self._line(
            self.ax_over, theme.DIST, LW_SMALL, "искажение", zorder=4)
        # Полупрозрачная линия: при нулевом искажении ряды совпадают, и без
        # прозрачности оригинал был бы полностью скрыт — «наложения» не видно.
        self.line_over_dist.set_alpha(0.85)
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

        # ---------------- полосы прокрутки: своя под каждым графиком ----
        self._strips = {
            self.ax_dist: _Strip(self._strip(RECT_DIST_S)),
            self.ax_orig: _Strip(self._strip(RECT_ORIG_S)),
            self.ax_over: _Strip(self._strip(RECT_OVER_S)),
            self.ax_main: _Strip(self._strip(RECT_MAIN_S)),
            self.ax_diff: _Strip(self._strip(RECT_DIFF_S)),
        }
        self._strip_by_ax = {s.ax: s for s in self._strips.values()}
        self._drag: _Strip | None = None
        self._grab = 0.0
        self._xfrac: tuple[float, float] = (0.0, 1.0)
        self._on_scroll = None

        self.set_mode(MODE_THREE)

    # ------------------------------------------------------------ построение
    def _axes(self, rect, title: str):
        """Ось с единым оформлением. Создаётся один раз — на всю сессию."""
        ax = self.fig.add_axes(rect)
        # Заголовок ставит только _title(): у set_title три независимых места
        # (left/center/right), и заголовок из стиля оставался под левым —
        # на кадре они наезжали друг на друга.
        style_axes(ax, bg=theme.PLOT_BG, grid=theme.GRID, fg=theme.MUTED, title="")
        # Сетка только горизонтальная: вертикальные линии спорили с частыми
        # колебаниями ряда и превращали график в клетку.
        ax.grid(False)
        ax.grid(True, axis="y", color=theme.GRID, linewidth=0.5, alpha=0.55)
        ax.tick_params(labelsize=7, length=2.5, pad=2)
        # «X» и «Y» под каждым из трёх графиков — лишний текст: что по осям,
        # и так видно, а место они занимают у всех трёх панелей.
        ax.set_xlabel("")
        ax.set_ylabel("")
        ax.set_title(title, loc="left", color=theme.MUTED, fontsize=8, pad=6)
        # Верхняя и правая рамки не несут информации — убираем.
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        return ax

    @staticmethod
    def _title(ax, text: str) -> None:
        """Заголовок графика. ``set_title`` в кадре сбрасывает вид, если не
        повторить оформление: поэтому все заголовки ставятся только здесь."""
        ax.set_title("", loc="center")          # центр гасим: он из шаблона
        ax.set_title(text, loc="left", color=theme.MUTED, fontsize=8, pad=6)

    def _strip(self, rect):
        """Ось-полоса: пустая рамка толщиной с волосок, без делений."""
        ax = self.fig.add_axes(rect)
        ax.set_xlim(0.0, 1.0)
        ax.set_ylim(0.0, 1.0)
        # axis_off убирает деления и рамку: на кадр остаются два прямоугольника
        # (жёлоб и ручка) вместо полного набора художников оси. На трёх графиках
        # это заметно: лишние 45 мс кадра на Tk никому не нужны.
        ax.set_axis_off()
        ax.add_patch(Rectangle(
            (0.0, 0.0), 1.0, 1.0, transform=ax.transAxes,
            facecolor=theme.PANEL_ALT, edgecolor="none", linewidth=0.0,
            zorder=1, clip_on=True,
        ))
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
        # Полоса прокрутки видна ровно тогда, когда виден её график.
        for graph, strip in self._strips.items():
            strip.ax.set_visible(graph.get_visible())
        # Те же числа X под каждым из трёх графиков — лишний шум: подписи
        # остаются только у нижнего ряда, шкала у всех общая.
        bottom = ({self.ax_orig, self.ax_over} if three else {self.ax_diff})
        for ax in (self.ax_dist, self.ax_orig, self.ax_over, self.ax_main, self.ax_diff):
            ax.tick_params(labelbottom=ax in bottom)
        return self.mode

    def toggle_mode(self) -> str:
        return self.set_mode(MODE_ONE if self.mode == MODE_THREE else MODE_THREE)

    # ---------------------------------------------------------------- клики
    def connect(self, canvas, on_mode=None, on_scroll=None) -> None:
        """Клик по графику — вход в сравнение (и обратно); полосы — прокрутка.

        ``canvas`` — любой бэкенд matplotlib: у Tk/Qt/wx это одна и та же
        ``FigureCanvasBase.mpl_connect``.
        """
        self._on_mode = on_mode
        self._on_scroll = on_scroll
        canvas.mpl_connect("button_press_event", self._on_press)
        canvas.mpl_connect("motion_notify_event", self._on_motion)
        canvas.mpl_connect("button_release_event", self._on_release)

    def sync_x(self, lo: float, hi: float) -> None:
        """Окна сообщают, где сейчас окно просмотра — ручки встают на место."""
        self._xfrac = (float(lo), float(hi))
        for strip in self._strips.values():
            strip.set_window(lo, hi)

    def _on_press(self, event) -> None:
        strip = self._strip_by_ax.get(event.inaxes)
        if strip is not None:
            self._begin_drag(strip, event)
            return
        if event.inaxes is None:
            return
        mode = self.toggle_mode()
        if self._on_mode is not None:
            self._on_mode(mode)

    # ------------------------------------------------------- перетаскивание
    def _begin_drag(self, strip: _Strip, event) -> None:
        """Взялись за ручку — тянем; ткнули мимо — ручка прыгает под курсор."""
        self._drag = strip
        lo, hi = self._xfrac
        span = min(max(hi - lo, MIN_HANDLE), 1.0)
        x = 0.5 if event.xdata is None else float(event.xdata)
        if lo <= x <= hi:
            self._grab = x - lo
        else:
            self._grab = span / 2.0
            self._move_to(x - self._grab)

    def _on_motion(self, event) -> None:
        if self._drag is None or event.xdata is None:
            return
        self._move_to(float(event.xdata) - self._grab)

    def _on_release(self, _event) -> None:
        self._drag = None

    def _move_to(self, lo: float) -> None:
        if self._on_scroll is None:
            return
        cur_lo, cur_hi = self._xfrac
        span = min(max(cur_hi - cur_lo, MIN_HANDLE), 1.0)
        lo = min(max(lo, 0.0), 1.0 - span)
        # Дробное значение без округления до шагов — прокрутка плавная.
        self._on_scroll(round(lo, 5))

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
        noise = "шум по речи" if getattr(payload, "voice", False) else "шум"

        violations = 0
        if self.mode == MODE_THREE:
            self.line_dist.set_data(x, y)
            self._limits(self.ax_dist, xlim, ylim)
            self._title(self.ax_dist, f"{kind} · искажение ({noise}) · {tail}")
            violations += check_bounds(xlim, ylim, x, y)

            self.line_orig.set_data(x, clean)
            self._limits(self.ax_orig, xlim, ylim)
            self._title(self.ax_orig, f"{kind} · оригинал · {tail}")
            violations += check_bounds(xlim, ylim, x, clean)

            self.line_over_orig.set_data(x, clean)
            self.line_over_dist.set_data(x, y)
            self._limits(self.ax_over, xlim, ylim)
            self._title(self.ax_over, f"наложение · Δ RMS {_fmt(rms)} · пик {_fmt(peak)}")
            violations += check_bounds(xlim, ylim, x, clean)
            violations += check_bounds(xlim, ylim, x, y)
        else:
            self.line_main_orig.set_data(x, clean)
            self.line_main_dist.set_data(x, y)
            self._limits(self.ax_main, xlim, ylim)
            self._title(self.ax_main,
                        f"{kind} · оригинал и искажение ({noise}) · {tail} · Δ RMS {_fmt(rms)}")
            violations += check_bounds(xlim, ylim, x, clean)
            violations += check_bounds(xlim, ylim, x, y)

            lo, hi = _diff_limits(diff, ylim[1] - ylim[0])
            self.line_diff.set_data(x, diff)
            self._limits(self.ax_diff, xlim, (lo, hi))
            self._title(self.ax_diff, f"разница «искажение − оригинал» · Δ RMS {_fmt(rms)}")
            violations += check_bounds(xlim, (lo, hi), x, diff)

        # Клиппинг подтверждаем после каждой смены данных/лимитов.
        for ax in self.axes_visible():
            enforce_clipping(ax, list(ax.get_lines()))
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
