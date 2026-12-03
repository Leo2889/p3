# ═══ ui_scope.py ════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : окно-осциллограф: фиксированная сетка, линия дописывается
#              справа, зум держится между кадрами, скроллбары по X и Y
# ЗАВИСИТ ОТ : chart_data (GrowingSeries), theme, logging_setup
# ИСПОЛЬЗУЮТ  : run.py (--scope), ui_launcher (кнопка), ui_dashboard
# ──────────────────────────────────────────────────────────────────────
"""Осциллограф: данные растут, вид не сбрасывается.

Чем это отличается от первых версий окна — по пунктам, которые были не так:

1. **Кадр не перерисовывается заново.** ``GrowingSeries`` пишет новые точки в
   хвост уже выделенного буфера; в линию уходит срез-вид. Старые точки не
   пересоздаются и не меняются.
2. **Оси зафиксированы.** ``xlim``/``ylim`` считаются от полного диапазона
   (``x_full``, ``y_full``), а не от видимого среза данных. Поэтому подписи
   делений не «прыгают»: -110 → -50 больше не случается, шкала стоит на месте,
   пока вы сами не измените вид.
3. **Зум не сбрасывается.** Вид хранится в долях полного диапазона
   (``vx``, ``vy``) — новые кадры его не трогают.
4. **Скроллбары.** Горизонтальный и вертикальный: подвигать вид мышью или
   ползунком. Размер ползунка показывает, какая часть диапазона видна.

Управление: колесо — зум к курсору, ЛКМ+протяжка — панорама, «Сброс вида» —
полный диапазон.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import matplotlib
import numpy as np

matplotlib.use("TkAgg")

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

import chart_data
import logging_setup
import theme as th
import ui_dpi

LOG = logging_setup.logger

#: Период дописывания точек, мс.
TICK_MS = 350

#: Минимальная ширина окна просмотра — 24 точки (дальше зумить бессмысленно).
MIN_SPAN_POINTS = 24

#: Запас по Y относительно стартового размаха.
Y_PADDING = 0.06


class ScopePanel:
    """Одна панель: свой ряд, свой вид, свои скроллбары."""

    def __init__(self, master: tk.Misc, row: int, kind: str, seed: int,
                 n_points: int = chart_data.N_POINTS) -> None:
        self.kind = kind
        self.series = chart_data.GrowingSeries(kind, n_points, np.random.default_rng(seed))

        # Полный диапазон по X — от начала до ёмкости буфера. Он НЕ меняется,
        # пока ряд растёт: именно это держит деления на месте.
        self.x_full = (chart_data.X_MIN, chart_data.X_MIN + (self.series.capacity - 1) * self.series.dx)
        y = self.series.y_view()
        pad = max(0.05, float(np.ptp(y)) * Y_PADDING)
        theo = chart_data.expected_range(kind)
        self.y_full = (min(theo[0], float(y.min()) - pad), max(theo[1], float(y.max()) + pad))

        # Вид в долях полного диапазона — переживает новые кадры.
        self.vx = [0.0, 1.0]
        self.vy = [0.0, 1.0]

        self.fig = Figure(figsize=(13.2, 2.35), dpi=100, facecolor=th.BG)
        self.ax = self.fig.add_subplot(111)
        self.ax.set_facecolor(th.PLOT_BG)
        self.ax.tick_params(colors=th.MUTED, labelsize=8)
        for spine in self.ax.spines.values():
            spine.set_color(th.BORDER)
        self.ax.grid(True, color=th.GRID, linewidth=0.5)
        (self.line,) = self.ax.plot([], [], color=th.ACCENT, linewidth=1.1)
        self.fig.subplots_adjust(left=0.06, right=0.995, top=0.93, bottom=0.21)

        self.canvas = FigureCanvasTkAgg(self.fig, master=master)
        widget = self.canvas.get_tk_widget()
        widget.grid(row=row, column=0, sticky="nsew")

        self.hbar = ttk.Scrollbar(master, orient="horizontal", command=self._scroll_x)
        self.hbar.grid(row=row + 1, column=0, sticky="ew", pady=(0, 8))
        self.vbar = ttk.Scrollbar(master, orient="vertical", command=self._scroll_y)
        self.vbar.grid(row=row, column=1, sticky="ns")

        self._drag: tuple[float, float] | None = None
        # Камера едет за правым краем линии, пока пользователь не прокрутит сам.
        self.follow: bool = True
        self.canvas.mpl_connect("scroll_event", self._on_wheel)
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("motion_notify_event", self._on_move)
        self.canvas.mpl_connect("button_release_event", self._on_release)

        self._push_data()
        self.apply_view()

    # ------------------------------------------------------------ данные
    def _push_data(self) -> None:
        """Отдаёт линии срез-вид буфера: старые точки не пересоздаются."""
        self.line.set_data(self.series.x_view(), self.series.y_view())

    def advance(self, fraction: float = chart_data.GROWTH_STEP) -> bool:
        added = self.series.append(fraction)
        if not added:
            return False
        y = self.series.y_view()
        # Диапазон по Y только расширяем — сужение сдвигало бы деления.
        lo, hi = float(y.min()), float(y.max())
        changed = False
        if lo < self.y_full[0]:
            self.y_full = (lo - abs(lo) * 0.05 - 0.1, self.y_full[1])
            changed = True
        if hi > self.y_full[1]:
            self.y_full = (self.y_full[0], hi + abs(hi) * 0.05 + 0.1)
            changed = True
        if self.follow and (self.vx[1] - self.vx[0]) < 0.999:
            span = self.vx[1] - self.vx[0]
            self.vx = [1.0 - span, 1.0]
            changed = True

        self._push_data()
        if changed:
            self.apply_view()
        else:
            self.canvas.draw_idle()
        return True

    # -------------------------------------------------------------- вид
    def _limits(self, axis: str) -> tuple[float, float]:
        full = self.x_full if axis == "x" else self.y_full
        view = self.vx if axis == "x" else self.vy
        span = full[1] - full[0]
        return full[0] + view[0] * span, full[0] + view[1] * span

    def apply_view(self) -> None:
        x0, x1 = self._limits("x")
        y0, y1 = self._limits("y")
        self.ax.set_xlim(x0, x1)
        self.ax.set_ylim(y0, y1)
        self.hbar.set(*self.vx)
        self.vbar.set(*self.vy)
        self.canvas.draw_idle()

    def reset_view(self) -> None:
        self.vx = [0.0, 1.0]
        self.vy = [0.0, 1.0]
        self.apply_view()

    def set_kind(self, kind: str) -> None:
        """Сменить тип ряда: серия перезапускается, вид — сохраняется."""
        if kind == self.kind:
            return
        self.kind = kind
        self.series.reset(kind)
        y = self.series.y_view()
        pad = max(0.05, float(np.ptp(y)) * Y_PADDING)
        theo = chart_data.expected_range(kind)
        self.y_full = (min(theo[0], float(y.min()) - pad), max(theo[1], float(y.max()) + pad))
        self._push_data()
        self.apply_view()
        LOG.info("Панель «{}»: тип → {}", self.kind, kind)

    # --------------------------------------------------------- скроллбары
    def _scroll_x(self, *args) -> None:
        self._scroll("x", *args)

    def _scroll_y(self, *args) -> None:
        self._scroll("y", *args)

    def _scroll(self, axis: str, *args) -> None:
        view = self.vx if axis == "x" else self.vy
        span = view[1] - view[0]
        if args[0] == "moveto":
            new_lo = float(args[1])
        elif args[0] == "scroll":
            amount = int(args[1])
            unit = "pages" if len(args) > 2 and args[2] == "pages" else "units"
            step = span * (0.9 if unit == "pages" else 0.1) * amount
            new_lo = view[0] + step
        else:
            return
        self._set_window(axis, new_lo, span)

    def _set_window(self, axis: str, lo: float, span: float) -> None:
        # Минимальная ширина окна: по X — в точках, по Y — просто доля
        # диапазона (иначе формула «24 точки» ошибочно ограничивала Y единицей).
        if axis == "x":
            min_span = min(1.0, MIN_SPAN_POINTS / max(1, len(self.series.x)))
        else:
            min_span = 0.01

        span = float(np.clip(span, min_span, 1.0))
        lo = float(np.clip(lo, 0.0, 1.0 - span))
        view = [lo, lo + span]
        if axis == "x":
            self.follow = False
            self.vx = view
            self.hbar.set(*view)
            x0, x1 = self._limits("x")
            self.ax.set_xlim(x0, x1)
        else:
            self.vy = view
            self.vbar.set(*view)
            y0, y1 = self._limits("y")
            self.ax.set_ylim(y0, y1)
        self.canvas.draw_idle()

    # ------------------------------------------------------------ мышь
    def _on_wheel(self, event) -> None:
        if event.inaxes is not self.ax or event.xdata is None:
            return
        # Колесо над графиком зумит сразу обе оси — так привычнее для осциллографа.
        factor = 0.8 if event.button == "up" else 1.25
        self._zoom_axis("x", event.xdata, factor)
        if event.ydata is not None:
            self._zoom_axis("y", event.ydata, factor)

    def _zoom_axis(self, axis: str, cursor: float, factor: float) -> None:
        full = self.x_full if axis == "x" else self.y_full
        view = self.vx if axis == "x" else self.vy
        span = view[1] - view[0]
        total = full[1] - full[0]
        if total <= 0:
            return
        rel = (cursor - full[0]) / total          # где курсор в долях диапазона
        new_span = float(np.clip(span * factor, 1e-4, 1.0))
        anchor = (rel - view[0]) / span if span > 0 else 0.5
        new_lo = rel - anchor * new_span
        self._set_window(axis, new_lo, new_span)

    def _on_press(self, event) -> None:
        if event.inaxes is not self.ax or event.xdata is None:
            return
        self._drag = (event.xdata, event.ydata)

    def _on_move(self, event) -> None:
        if self._drag is None or event.inaxes is not self.ax or event.xdata is None:
            return
        x_start, y_start = self._drag
        x_span = self.x_full[1] - self.x_full[0]
        y_span = self.y_full[1] - self.y_full[0]
        dx = (x_start - event.xdata) / x_span
        dy = (y_start - event.ydata) / y_span
        self._set_window("x", self.vx[0] + dx, self.vx[1] - self.vx[0])
        self._set_window("y", self.vy[0] + dy, self.vy[1] - self.vy[0])
        self._drag = (event.xdata, event.ydata)

    def _on_release(self, event) -> None:
        self._drag = None


class ScopeWindow(tk.Tk):
    """Три панели со скроллбарами + панель управления."""

    def __init__(self, kinds: tuple[str, ...] = ("Random", "Meander", "Saw")) -> None:
        super().__init__()
        self.title("Осциллограф: линия дописывается, вид не сбрасывается")
        self.configure(bg=th.BG)
        self._screen = ui_dpi.apply_tk(self)
        self.geometry(f"{ui_dpi.scaled(1420, self._screen.scale)}"
                      f"x{ui_dpi.scaled(980, self._screen.scale)}")

        self._running = True
        self._growth = tk.BooleanVar(value=True)
        self._follow = tk.BooleanVar(value=True)
        self._speed = tk.StringVar(value=f"{TICK_MS} мс")
        self._tick_ms = TICK_MS
        self._status = tk.StringVar(value="готово")
        self._sink_id: int | None = None

        self.grid_columnconfigure(0, weight=1)
        for row in (1, 3, 5):
            self.grid_rowconfigure(row, weight=1)

        head = ttk.Frame(self)
        head.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(10, 4))
        ttk.Checkbutton(head, text="Дописывать +7% точек", variable=self._growth,
                        command=self._toggle).pack(side="left")
        ttk.Button(head, text="Сброс вида", command=self.reset_views).pack(side="left", padx=8)
        ttk.Button(head, text="Пауза", command=self.toggle_pause).pack(side="left", padx=4)

        ttk.Label(head, text="Скорость:").pack(side="left", padx=(12, 2))
        speed = ttk.Combobox(head, textvariable=self._speed, state="readonly", width=8,
                             values=["60 мс", "100 мс", "200 мс", "350 мс", "500 мс", "1000 мс"])
        speed.pack(side="left")
        speed.bind("<<ComboboxSelected>>", lambda _e: self._on_speed())

        ttk.Checkbutton(head, text="Камера за графиком", variable=self._follow,
                        command=self._on_follow).pack(side="left", padx=10)

        # Искажение общее для трёх панелей: удобно сравнивать типы при
        # одинаковом уровне шума — видно, какой сигнал «держит» помеху хуже.
        ttk.Label(head, text="Искажение:").pack(side="left", padx=(6, 2))
        self._distortion = tk.StringVar(value="0%")
        dist = ttk.Combobox(head, textvariable=self._distortion, state="readonly",
                            width=6,
                            values=[f"{p}%" for p in chart_data.DISTORTION_CHOICES])
        dist.pack(side="left")
        dist.bind("<<ComboboxSelected>>", lambda _e: self._on_distortion())
        ttk.Label(head, textvariable=self._status).pack(side="left", padx=14)

        self.panels: list[ScopePanel] = []
        self._kind_vars: list[tk.StringVar] = []
        for i, kind in enumerate(kinds):
            panel = ScopePanel(self, row=1 + i * 2, kind=kind, seed=41 + i)
            self.panels.append(panel)
            self._kind_vars.append(tk.StringVar(value=kind))

        # Селекторы типов — отдельной строкой снизу, чтобы не сжимать графики.
        bottom = ttk.Frame(self)
        bottom.grid(row=7, column=0, columnspan=2, sticky="ew", padx=12, pady=(2, 10))
        for i, var in enumerate(self._kind_vars):
            ttk.Label(bottom, text=f"Панель {i + 1}:").pack(side="left", padx=(8, 4))
            ttk.Combobox(bottom, textvariable=var, values=list(chart_data.GRAPH_TYPES),
                         state="readonly", width=10).pack(side="left")
            var.trace_add("write", lambda *_a, idx=i: self.panels[idx].set_kind(self._kind_vars[idx].get()))

        self._sink_id = logging_setup.add_sink(self._from_log, level="INFO", name="scope")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(self._tick_ms, self._tick)
        LOG.info("Осциллограф открыт: {} панели, зум держится между кадрами", len(self.panels))

    # ----------------------------------------------------------- события
    def _from_log(self, message) -> None:
        self._status.set(str(message).rstrip()[:150])

    def _toggle(self) -> None:
        LOG.info("Рост точек: {}", "вкл" if self._growth.get() else "выкл")

    def _on_distortion(self) -> None:
        """Единое искажение для всех трёх панелей — только на новые точки."""
        try:
            percent = float(self._distortion.get().replace("%", "").strip())
        except ValueError:
            return
        for panel in self.panels:
            panel.series.set_distortion(percent)
        LOG.info("Искажение на всех панелях: {:.0f}%", percent)

    def _on_speed(self) -> None:
        """Период появления новых точек — без перезапуска окна."""
        try:
            self._tick_ms = max(30, int(self._speed.get().split()[0]))
        except ValueError:
            return
        LOG.info("Скорость появления точек: {} мс", self._tick_ms)

    def _on_follow(self) -> None:
        for panel in self.panels:
            panel.follow = bool(self._follow.get())
        LOG.info("Камера за графиком: {}", "вкл" if self._follow.get() else "выкл")

    def toggle_pause(self) -> None:
        self._running = not self._running
        if self._running:
            self.after(self._tick_ms, self._tick)
        LOG.info("Поток данных: {}", "идёт" if self._running else "на паузе")

    def reset_views(self) -> None:
        for panel in self.panels:
            panel.reset_view()
        LOG.info("Вид сброшен: полный диапазон по X и Y")

    def _tick(self) -> None:
        if not self._running:
            return
        if self._growth.get():
            for panel in self.panels:
                panel.advance()
            sizes = " / ".join(str(p.series.size) for p in self.panels)
            self._status.set(f"точек: {sizes} · вид держится, скроллбары активны")
        self.after(self._tick_ms, self._tick)

    def _on_close(self) -> None:
        self._running = False
        logging_setup.remove_sink(self._sink_id)
        LOG.info("Осциллограф закрыт")
        self.destroy()


def main(argv: list[str] | None = None) -> int:
    logging_setup.setup("logs", level="INFO")
    ScopeWindow().mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
