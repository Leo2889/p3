# ═══ ui_tk.py ════════════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : окно №1 — Tkinter + FigureCanvasTkAgg
# ЗАВИСИТ ОТ : session_controller, chart_render, cli_options, theme
# ИСПОЛЬЗУЮТ  : запускается как python -m ui_tk
# ──────────────────────────────────────────────────────────────────────
"""Приложение №1 — Tkinter + ``matplotlib.backends.backend_tkagg``.

Особенности реализации
----------------------
* **Три графика вместо одного.** Раскладку осей («искажение», «оригинал»,
  «наложение») и режим «один график + разница» берёт на себя
  :mod:`chart_grid` — один и тот же модуль для Tk, Qt и wx. Клик по любому
  графику переключает вид, не открывая новых окон.
* **Жёсткая рамка.** Canvas не «плавает» в layout: виджет matplotlib
  размещается через ``place`` с отрицательной дельтой
  (``relwidth=1`` + ``width=-4``), то есть его размер ВСЕГДА равен
  «рамка минус 2 px с каждой стороны». Никакой менеджер геометрии
  не может растянуть его больше родителя.
* **Клиппинг.** ``Line2D.set_clip_path(ax.patch)`` + ``clip_box``
  включаются явно, а после каждого кадра выполняется численная проверка
  ``chart_grid.render()``; нарушения попадают в отчёт.
* **Без утечек.** Объект ``Line2D`` создаётся ОДИН раз; обновление идёт
  через ``set_data``. Таймеры ``after`` отменяются при закрытии,
  сигналы очищаются, ``Figure`` уничтожается.
"""

from __future__ import annotations

import os
import sys
import time
import traceback

# tkinter — часть стандартной поставки python.org, но некоторые
# «урезанные» сборки (в т.ч. портативные) идут без Tcl/Tk.
# Проверяем до переключения бэкенда matplotlib и подсказываем решение.
try:
    import tkinter as tk
    from tkinter import ttk
except ModuleNotFoundError as exc:        # pragma: no cover
    raise SystemExit(
        "В этом интерпретаторе нет tkinter (сборка Python без Tcl/Tk).\n"
        "Что делать:\n"
        "  1) в VS Code выбрать интерпретатор python.org (Python 3.12 с python.org);\n"
        "     или  winget install Python.Python.3.12\n"
        "  2) либо запустить другой вариант: python -m ui_qt\n"
        "     или python -m ui_wx\n"
        f"Текущий интерпретатор: {sys.executable}"
    ) from exc

import matplotlib

matplotlib.use("TkAgg", force=True)

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

import chart_grid
import chart_live
import logging_setup
import theme
import tts_engine
import ui_common
import ui_dpi
from chart_data import DISTORTION_CHOICES, GRAPH_TYPES, describe
from chart_model import ViewPayload
from chart_render import configure_matplotlib
from cli_options import build_parser
from session_controller import SessionController, SessionOptions
from signals import Signal, SignalGroup


class AppSignals(SignalGroup):
    """Каналы событий приложения — аналог Slot/Signal в Qt.

    Кнопки не вызывают бизнес-логику напрямую: они лишь ``emit``-ят сигнал,
    а подписанные слоты выполняют работу. Это позволяет менять поведение
    без правки виджетов и одинаково выглядит во всех трёх библиотеках.
    """

    show_graph: Signal      # (kind: str | None)
    zoom_in: Signal
    zoom_out: Signal
    reset_zoom: Signal
    report: Signal
    stress_changed: Signal  # (bool)
    shutdown: Signal

    def __init__(self) -> None:
        super().__init__(
            show_graph=Signal("show_graph"),      # (kind: str | None)
            zoom_in=Signal("zoom_in"),
            zoom_out=Signal("zoom_out"),
            reset_zoom=Signal("reset_zoom"),
            report=Signal("report"),
            stress_changed=Signal("stress_changed"),   # (bool)
            shutdown=Signal("shutdown"),
        )


class TkCompareApp(tk.Tk):
    """Главное окно Tkinter-варианта."""

    def __init__(self, opts: SessionOptions) -> None:
        super().__init__()
        configure_matplotlib()
        self.opts = opts
        self.ctrl = SessionController(opts)
        self.signals = AppSignals()
        # Речь: свой поток и очередь. Создаётся до раскладки — статус движка
        # нужен строке в сайдбаре уже при сборке окна.
        self.speech = tts_engine.Speech()

        self._closing = False
        self._job_mem: str | None = None
        self._job_stress: str | None = None
        self._job_deadline: str | None = None
        self._stress_on = bool(opts.auto_stress)
        self._paused = False

        self.title(theme.title_for(opts.toolkit))
        self.configure(bg=theme.BG)

        # DPI монитора: Tk сам не масштабируется, поэтому задаём «сколько
        # пикселей в пункте» и пересчитываем размеры окна из 96-DPI макета.
        self._screen = ui_dpi.apply_tk(self)
        self._scale = self._screen.scale
        self.geometry(f"{ui_dpi.scaled(1280, self._scale)}x{ui_dpi.scaled(780, self._scale)}")
        self.minsize(ui_dpi.scaled(1080, self._scale), ui_dpi.scaled(660, self._scale))
        self.protocol("WM_DELETE_WINDOW", self.close)

        self._init_vars()
        self._build_styles()
        self._build_layout()
        self._connect()

        self.after(60, self._start_session)

    # =================================================================== UI
    def _init_vars(self) -> None:
        self.var_head = tk.StringVar(value="ожидание первого кадра…")
        self.var_kind_hint = tk.StringVar(value=describe(GRAPH_TYPES[0]))
        self.var_kind = tk.StringVar(value=GRAPH_TYPES[0])

        self.var_rss = tk.StringVar(value="— МБ")
        self.var_delta = tk.StringVar(value="— МБ")
        self.var_slope = tk.StringVar(value="— МБ/ч")
        self.var_threads = tk.StringVar(value="—")
        self.var_ram = tk.StringVar(value="—")
        self.var_ram_pct = tk.DoubleVar(value=0.0)

        self.var_zoom = tk.StringVar(value="1× · весь ряд")
        self.var_uptime = tk.StringVar(value="00:00:00")
        self.var_renders = tk.StringVar(value="0")
        self.var_render_ms = tk.StringVar(value="— мс")
        self.var_clip = tk.StringVar(value="0")
        self.var_stress = tk.BooleanVar(value=self._stress_on)
        self.var_speed = tk.StringVar(value="500 мс")   # синхронизируется при старте сессии
        self.var_follow = tk.BooleanVar(value=True)
        self.var_distortion = tk.StringVar(value=f"{self.opts.distortion:.0f}%")
        self.var_screen = tk.StringVar(value=self._screen.label())
        # Вид: три графика сразу или один крупный с полосой разницы.
        self.var_view = tk.StringVar(value=chart_grid.label_for(chart_grid.MODE_THREE))
        self.var_hint = tk.StringVar(value=theme.HINT_CLIP)
        # Речь: строка состояния, поле ввода и флажок событий.
        self.var_tts = tk.StringVar(value=tts_engine.status_text())
        # Способы вывода голоса: чем синтезировать и чем проигрывать.
        self.var_tts_engine = tk.StringVar(
            value=tts_engine.ENGINE_LABELS[tts_engine.DEFAULT_ENGINE])
        self.var_tts_play = tk.StringVar(
            value=tts_engine.PLAYBACK_LABELS[tts_engine.DEFAULT_PLAYBACK])
        self.var_tts_text = tk.StringVar(value=ui_common.TTS_DEFAULT)
        self.var_tts_events = tk.BooleanVar(value=False)
        self.var_tts_voice = tk.BooleanVar(value=False)

    def _build_styles(self) -> None:
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=theme.PANEL, foreground=theme.FG, font=("Segoe UI", 9))
        st.configure("TFrame", background=theme.PANEL)
        st.configure("Bg.TFrame", background=theme.BG)
        st.configure("Card.TFrame", background=theme.PANEL_ALT, relief="flat")
        st.configure("TLabel", background=theme.PANEL, foreground=theme.FG)
        st.configure("Bg.TLabel", background=theme.BG, foreground=theme.FG)
        st.configure("Head.TLabel", background=theme.BG, foreground=theme.FG,
                     font=("Segoe UI", 9, "bold"))
        st.configure("Hint.TLabel", background=theme.BG, foreground=theme.MUTED,
                     font=("Segoe UI", 8))
        st.configure("Section.TLabel", background=theme.PANEL, foreground=theme.ACCENT,
                     font=("Segoe UI", 8, "bold"))
        st.configure("CardLabel.TLabel", background=theme.PANEL_ALT, foreground=theme.MUTED,
                     font=("Segoe UI", 8))
        st.configure("CardValue.TLabel", background=theme.PANEL_ALT, foreground=theme.FG,
                     font=("Consolas", 10, "bold"))
        st.configure("CardHint.TLabel", background=theme.PANEL_ALT, foreground=theme.MUTED,
                     font=("Segoe UI", 7))
        st.configure("Tts.TEntry", fieldbackground=theme.PLOT_BG, foreground=theme.FG,
                     bordercolor=theme.BORDER, insertcolor=theme.FG, padding=(6, 3))
        st.configure("Card.TCheckbutton", background=theme.PANEL_ALT, foreground=theme.FG,
                     font=("Segoe UI", 8))
        st.map("Card.TCheckbutton", background=[("active", theme.PANEL_ALT)])
        st.configure("TButton", background=theme.PANEL_ALT, foreground=theme.FG,
                     borderwidth=0, focusthickness=0, padding=(8, 5))
        st.map("TButton", background=[("active", "#2b3242")])
        st.configure("Accent.TButton", background=theme.ACCENT, foreground="#08111c",
                     font=("Segoe UI", 9, "bold"), padding=(8, 6))
        st.map("Accent.TButton", background=[("active", "#74bcff")])
        st.configure("TCheckbutton", background=theme.PANEL, foreground=theme.FG)
        st.map("TCheckbutton", background=[("active", theme.PANEL)])
        st.configure("TCombobox", fieldbackground=theme.PANEL_ALT, background=theme.PANEL_ALT,
                     foreground=theme.FG, arrowcolor=theme.FG, borderwidth=0)
        # readonly-состояние рисуется отдельной картой, иначе поле остаётся белым
        st.map("TCombobox",
               fieldbackground=[("readonly", theme.PANEL_ALT)],
               foreground=[("readonly", theme.FG)],
               selectbackground=[("readonly", theme.PANEL_ALT)],
               selectforeground=[("readonly", theme.FG)],
               background=[("readonly", theme.PANEL_ALT)])
        # цвета выпадающего списка задаются только через option database
        self.option_add("*TCombobox*Listbox.background", theme.PANEL_ALT)
        self.option_add("*TCombobox*Listbox.foreground", theme.FG)
        self.option_add("*TCombobox*Listbox.selectBackground", "#2f6fb3")
        self.option_add("*TCombobox*Listbox.selectForeground", theme.FG)
        st.configure("TProgressbar", background=theme.ACCENT, troughcolor=theme.PANEL_ALT,
                     borderwidth=0, thickness=6)

    def _build_layout(self) -> None:
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=0)

        self._build_plot_area()
        self._build_side_panel()

    # ------------------------------------------------------- левая колонка
    def _build_plot_area(self) -> None:
        left = ttk.Frame(self, style="Bg.TFrame")
        left.grid(row=0, column=0, sticky="nsew", padx=(10, 6), pady=10)
        left.grid_rowconfigure(1, weight=1)
        left.grid_columnconfigure(0, weight=1)

        ttk.Label(left, textvariable=self.var_head, style="Head.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 6))
        ttk.Label(left, textvariable=self.var_hint, style="Hint.TLabel").grid(
            row=2, column=0, sticky="w", pady=(6, 0))

        # --- Жёсткая рамка графика -------------------------------------
        self.plot_shell = tk.Frame(
            left, bg=theme.PLOT_BG, bd=0,
            highlightthickness=1, highlightbackground=theme.BORDER,
            highlightcolor=theme.BORDER,
        )
        self.plot_shell.grid(row=1, column=0, sticky="nsew")
        self.plot_shell.grid_propagate(False)   # размер задаёт grid, не дети

        # dpi фигуры растёт вместе с монитором: шрифты и толщина линии
        # остаются того же физического размера, что и подписи виджетов.
        self.fig = Figure(figsize=(8.4, 5.2), dpi=96 * self._scale,
                          facecolor=theme.PLOT_BG)
        # Три графика и режим «один график + разница» — общий модуль для всех
        # окон. Оси и линии создаются здесь ОДИН раз, дальше только set_data.
        self.grid = chart_grid.ChartGrid(self.fig)

        self.canvas = FigureCanvasTkAgg(self.fig, master=self.plot_shell)
        self.canvas_widget = self.canvas.get_tk_widget()
        self.canvas_widget.configure(bg=theme.PLOT_BG, highlightthickness=0, bd=0)
        # relwidth=1 + width=-4 → ровно «родитель − 2 px с каждой стороны».
        # Полосы прокрутки живут внутри той же рамки: canvas ужимается на их
        # толщину, поэтому инвариант «линия внутри рамки» не страдает.
        self.hbar = ttk.Scrollbar(self.plot_shell, orient="horizontal",
                                  command=self._on_hscroll)
        self.hbar.place(relx=0.0, rely=1.0, anchor="sw", relwidth=1.0, height=14)
        self.vbar = ttk.Scrollbar(self.plot_shell, orient="vertical",
                                  command=self._on_vscroll)
        self.vbar.place(relx=1.0, rely=0.0, anchor="ne", relheight=1.0, width=14)

        self.canvas_widget.place(x=2, y=2, relwidth=1.0, relheight=1.0,
                                 width=-20, height=-20)
        self.canvas_widget.bind("<MouseWheel>", self._on_wheel)
        self.canvas_widget.bind("<Button-4>", lambda _e: self.signals.zoom_in.emit())
        self.canvas_widget.bind("<Button-5>", lambda _e: self.signals.zoom_out.emit())
        # Клик по графику — «показать один график», клик ещё раз — назад.
        self.grid.connect(self.canvas, self._on_view_mode, self._on_grid_scroll)

    # ------------------------------------------------- полосы прокрутки
    def _on_grid_scroll(self, lo: float) -> None:
        """Полоса под графиком: плавно, без полной пересборки кадра.

        Системный скроллбар шлёт «moveto» целыми шагами, а полоса в фигуре
        даёт дробное ``lo`` на каждый пиксель движения мыши — поэтому окно
        просмотра едет непрерывно. Кадр здесь дешёвый: ``set_data`` и лимиты,
        без телеметрии и без синхронного ``draw``.
        """
        if getattr(self, "ctrl", None) is None:
            return
        payload = self.ctrl.model.set_view_frac("x", lo)
        self.grid.render(payload)
        self.grid.sync_x(*self.ctrl.model.view_frac("x"))
        self._last_payload = payload
        if hasattr(self, "var_follow"):
            self.var_follow.set(self.ctrl.model.follow)
        self.canvas.draw_idle()

    def _on_hscroll(self, *args) -> None:
        self._scroll("x", *args)

    def _on_vscroll(self, *args) -> None:
        self._scroll("y", *args)

    def _scroll(self, axis: str, *args) -> None:
        """Прокрутка двигает окно, а не данные: пересборки ряда нет."""
        if getattr(self, "ctrl", None) is None:
            return
        model = self.ctrl.model
        lo, hi = model.view_frac(axis)
        span = hi - lo
        if args and args[0] == "moveto":
            new_lo = float(args[1])
        elif args and args[0] == "scroll":
            amount = int(args[1])
            pages = len(args) > 2 and args[2] == "pages"
            new_lo = lo + span * (0.9 if pages else 0.1) * amount
        else:
            return
        model.set_view_frac(axis, new_lo)
        if hasattr(self, "var_follow"):
            self.var_follow.set(model.follow)

    def _update_scrollbars(self) -> None:
        if getattr(self, "ctrl", None) is None:
            return
        self.hbar.set(*self.ctrl.model.view_frac("x"))
        self.vbar.set(*self.ctrl.model.view_frac("y"))
        self.grid.sync_x(*self.ctrl.model.view_frac("x"))

    # ------------------------------------------------------- правая колонка
    def _build_side_panel(self) -> None:
        # Панель прокручивается, как в Qt и wx: после карточки речи карточек
        # стало больше, чем влезает в 780 px, и без прокрутки журнал уезжал
        # за нижний край окна.
        holder = ttk.Frame(self, style="TFrame", width=ui_dpi.scaled(380, self._scale))
        holder.grid(row=0, column=1, sticky="nsew", padx=(6, 10), pady=10)
        holder.grid_propagate(False)   # фиксированная ширина панели
        holder.grid_rowconfigure(0, weight=1)
        holder.grid_columnconfigure(0, weight=1)

        canvas = tk.Canvas(holder, bg=theme.PANEL, highlightthickness=0, bd=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
        bar.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=bar.set)

        side = ttk.Frame(canvas, style="TFrame")
        self._side_canvas = canvas
        self._side_window = canvas.create_window((0, 0), window=side, anchor="nw")
        side.bind("<Configure>", self._on_side_configure)
        canvas.bind("<Configure>", self._on_side_resize)
        canvas.bind("<Enter>", lambda _e: canvas.bind_all("<MouseWheel>", self._on_side_wheel))
        canvas.bind("<Leave>", lambda _e: canvas.unbind_all("<MouseWheel>"))

        # --- телеметрия: строки берём из ui_common, чтобы подписи в трёх
        # окнах не разъезжались -----------------------------------------
        for sec in ui_common.TOP_SECTIONS:
            card = self._card(side, sec.title)
            for index, (label, key) in enumerate(sec.rows):
                self._row(card, index, label, getattr(self, f"var_{key}"))
            if sec.bar:
                ttk.Progressbar(card, maximum=100.0, variable=self.var_ram_pct,
                                style="TProgressbar").grid(
                    row=len(sec.rows), column=0, columnspan=2, sticky="ew", pady=(3, 0))

        # --- график ----------------------------------------------------
        card = self._card(side, theme.SEC_GRAPH)
        combo = ttk.Combobox(card, textvariable=self.var_kind, values=list(GRAPH_TYPES),
                             state="readonly")
        combo.grid(row=0, column=0, columnspan=2, sticky="ew")
        combo.bind("<<ComboboxSelected>>", lambda _e: self._on_kind_changed())
        ttk.Label(card, textvariable=self.var_kind_hint, style="CardHint.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(3, 5))

        # Вид: три графика сразу или один крупный с полосой разницы.
        # То же самое делает клик по любому графику — селектор лишь дублирует.
        ttk.Label(card, text="Вид", style="CardHint.TLabel").grid(
            row=2, column=0, sticky="w", pady=(0, 0))
        view = ttk.Combobox(card, textvariable=self.var_view, state="readonly",
                            width=12, values=[chart_grid.label_for(m)
                                              for m in chart_grid.MODE_CHOICES])
        view.grid(row=2, column=1, sticky="e")
        view.bind("<<ComboboxSelected>>", lambda _e: self._on_view_changed())

        # Скорость появления точек: период авто-перерисовки.
        ttk.Label(card, text="Скорость", style="CardHint.TLabel").grid(
            row=3, column=0, sticky="w", pady=(6, 0))
        speed = ttk.Combobox(card, textvariable=self.var_speed, state="readonly", width=8,
                             values=list(ui_common.SPEED_CHOICES))
        speed.grid(row=3, column=1, sticky="e", pady=(6, 0))
        speed.bind("<<ComboboxSelected>>", lambda _e: self._on_speed_changed())

        # Искажение: сколько шума подмешивать к сигналу. История не меняется —
        # шум появляется на новых точках, и видно, откуда началось ухудшение.
        ttk.Label(card, text="Искажение", style="CardHint.TLabel").grid(
            row=4, column=0, sticky="w", pady=(6, 0))
        dist = ttk.Combobox(card, textvariable=self.var_distortion, state="readonly",
                            width=8,
                            values=[f"{p}%" for p in DISTORTION_CHOICES])
        dist.grid(row=4, column=1, sticky="e", pady=(6, 0))
        dist.bind("<<ComboboxSelected>>", lambda _e: self._on_distortion_changed())

        ttk.Checkbutton(card, text="Камера идёт за графиком",
                        variable=self.var_follow,
                        command=self._on_follow_changed).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # Пауза: поток точек останавливается, но окно живое — можно
        # прокручивать, зумить и рассматривать линию.
        self.btn_pause = ttk.Button(card, text="Пауза", command=self._toggle_pause)
        self.btn_pause.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(6, 0))

        # «Показать график» — последним: это осознанное действие, а не настройка.
        ttk.Button(card, text=theme.BTN_SHOW, style="Accent.TButton",
                   command=lambda: self.signals.show_graph.emit(None)).grid(
            row=7, column=0, columnspan=2, sticky="ew", pady=(8, 0))

        # Живой график в браузере: открывается один раз, дальше дописывается сам.
        ttk.Button(card, text=theme.BTN_LIVE,
                   command=self._on_live_browser).grid(
            row=8, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        # --- масштаб ---------------------------------------------------
        card = self._card(side, theme.SEC_ZOOM)
        ttk.Button(card, text=theme.BTN_ZOOM_IN,
                   command=lambda: self.signals.zoom_in.emit()).grid(
            row=0, column=0, sticky="ew", padx=(0, 3))
        ttk.Button(card, text=theme.BTN_ZOOM_OUT,
                   command=lambda: self.signals.zoom_out.emit()).grid(
            row=0, column=1, sticky="ew", padx=3)
        ttk.Button(card, text=theme.BTN_RESET,
                   command=lambda: self.signals.reset_zoom.emit()).grid(
            row=0, column=2, sticky="ew", padx=(3, 0))
        for col in range(3):
            card.grid_columnconfigure(col, weight=1)
        ttk.Label(card, textvariable=self.var_zoom, style="CardHint.TLabel").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(5, 0))

        # --- речь (TTS) ------------------------------------------------
        # Заголовок, строка состояния и тексты кнопки приходят из
        # ui_common: подписи в трёх окнах не расходятся.
        sec = ui_common.TTS_SECTION
        card = self._card(side, sec.title)
        for index, (label, key) in enumerate(sec.rows):
            self._row(card, index, label, getattr(self, f"var_{key}"))
        base = len(sec.rows)

        # Способ вывода голоса: главное — выбор способа, текст вторичен.
        ttk.Label(card, text=theme.TTS_ROW_ENGINE, style="CardHint.TLabel").grid(
            row=base, column=0, sticky="w", pady=(4, 0))
        self.cmb_tts_engine = ttk.Combobox(
            card, textvariable=self.var_tts_engine, state="readonly", width=21,
            values=[tts_engine.ENGINE_LABELS[e] for e in tts_engine.ENGINES])
        self.cmb_tts_engine.grid(row=base, column=1, sticky="e", pady=(4, 0))
        self.cmb_tts_engine.bind("<<ComboboxSelected>>", lambda _e: self._on_tts_engine())

        ttk.Label(card, text=theme.TTS_ROW_PLAYBACK, style="CardHint.TLabel").grid(
            row=base + 1, column=0, sticky="w", pady=(4, 0))
        self.cmb_tts_play = ttk.Combobox(
            card, textvariable=self.var_tts_play, state="readonly", width=21,
            values=[tts_engine.PLAYBACK_LABELS[p] for p in tts_engine.PLAYBACKS])
        self.cmb_tts_play.grid(row=base + 1, column=1, sticky="e", pady=(4, 0))
        self.cmb_tts_play.bind("<<ComboboxSelected>>", lambda _e: self._on_tts_play())

        self.entry_tts = ttk.Entry(card, textvariable=self.var_tts_text, style="Tts.TEntry")
        self.entry_tts.grid(row=base + 2, column=0, columnspan=2, sticky="ew", pady=(4, 3))
        self.entry_tts.bind("<Return>", lambda _e: self._on_speak())
        self.entry_tts.bind("<Control-Return>", lambda _e: self._on_speak())

        self.btn_tts = ttk.Button(card, text=ui_common.TTS_BUTTON, command=self._on_speak)
        self.btn_tts.grid(row=base + 3, column=0, columnspan=2, sticky="ew")

        ttk.Label(card, text=ui_common.TTS_HINT, style="CardHint.TLabel").grid(
            row=base + 4, column=0, columnspan=2, sticky="w", pady=(3, 0))

        ttk.Checkbutton(card, text=theme.CHK_TTS_EVENTS, variable=self.var_tts_events,
                        style="Card.TCheckbutton", command=self._on_tts_events).grid(
            row=base + 5, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # Речь → график: громкость фразы становится формой искажения.
        self.chk_tts_voice = ttk.Checkbutton(
            card, text=ui_common.TTS_VOICE, variable=self.var_tts_voice,
            style="Card.TCheckbutton", command=self._on_tts_voice)
        self.chk_tts_voice.grid(row=base + 6, column=0, columnspan=2, sticky="w", pady=(2, 0))

        # --- сессия ----------------------------------------------------
        for sec in ui_common.BOTTOM_SECTIONS:
            card = self._card(side, sec.title)
            for index, (label, key) in enumerate(sec.rows):
                self._row(card, index, label, getattr(self, f"var_{key}"))

        ttk.Checkbutton(side, text=theme.CHK_STRESS, variable=self.var_stress,
                        command=lambda: self.signals.stress_changed.emit(self.var_stress.get())
                        ).pack(fill="x", pady=(2, 4))
        ttk.Button(side, text=theme.BTN_REPORT,
                   command=lambda: self.signals.report.emit()).pack(fill="x", pady=2)
        ttk.Button(side, text=theme.BTN_LOGS,
                   command=self._open_logs).pack(fill="x", pady=2)

        # --- диагностика ----------------------------------------------
        ttk.Label(side, text=theme.SEC_DIAG, style="Section.TLabel").pack(
            fill="x", pady=(10, 4))
        box = ttk.Frame(side, style="TFrame")
        box.pack(fill="both", expand=True)
        self.txt = tk.Text(
            box, height=10, wrap="word", bd=0, highlightthickness=1,
            highlightbackground=theme.BORDER, bg=theme.PLOT_BG, fg=theme.MUTED,
            insertbackground=theme.FG, font=("Consolas", 8), state="disabled",
            padx=6, pady=4,
        )
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=scroll.set)
        self.txt.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        for tag, color in (("INFO", theme.MUTED), ("OK", theme.OK),
                           ("WARN", theme.WARN), ("ERROR", theme.ERR),
                           ("HEAD", theme.ACCENT)):
            self.txt.tag_configure(tag, foreground=color)
        self.txt.tag_configure("HEAD", font=("Consolas", 8, "bold"))

    # ------------------------------------------------- прокрутка сайдбара
    def _on_side_configure(self, _event=None) -> None:
        """Высота содержимого изменилась — обновляем область прокрутки."""
        self._side_canvas.configure(scrollregion=self._side_canvas.bbox("all"))

    def _on_side_resize(self, event) -> None:
        """Рамка внутри Canvas всегда по ширине панели, иначе она уже окна."""
        self._side_canvas.itemconfigure(self._side_window, width=event.width)

    def _on_side_wheel(self, event) -> None:
        self._side_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    # ---------------------------------------------------------- помощники
    def _card(self, parent: ttk.Frame, title: str) -> ttk.Frame:
        """Карточка-секция: заголовок + сетка «подпись/значение»."""
        wrapper = ttk.Frame(parent, style="TFrame")
        wrapper.pack(fill="x", pady=(0, 8))
        ttk.Label(wrapper, text=title, style="Section.TLabel").pack(fill="x", pady=(0, 3))
        body = ttk.Frame(wrapper, style="Card.TFrame", padding=(8, 6))
        body.pack(fill="x")
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=0)
        return body

    def _row(self, parent: ttk.Frame, row: int, label: str, var: tk.StringVar) -> None:
        ttk.Label(parent, text=label, style="CardLabel.TLabel").grid(
            row=row, column=0, sticky="w", pady=1)
        ttk.Label(parent, textvariable=var, style="CardValue.TLabel").grid(
            row=row, column=1, sticky="e", pady=1)

    # ============================================================ сигналы
    def _connect(self) -> None:
        # UI → контроллер (слоты)
        self.signals.show_graph.connect(self._slot_show_graph)
        self.signals.zoom_in.connect(self._slot_zoom_in)
        self.signals.zoom_out.connect(self._slot_zoom_out)
        self.signals.reset_zoom.connect(self._slot_reset_zoom)
        self.signals.report.connect(self._slot_report)
        self.signals.stress_changed.connect(self._slot_stress_changed)
        self.signals.shutdown.connect(self.close)
        # контроллер → UI
        self.ctrl.render_request.connect(self._render)
        self.ctrl.memory_update.connect(self._on_memory)
        self.ctrl.report_ready.connect(self._on_report_ready)
        self.ctrl.diag.event_signal.connect(self._on_event)

    def _slot_show_graph(self, kind: str | None = None) -> None:
        self.ctrl.show_graph(kind or self.var_kind.get())

    def _slot_zoom_in(self) -> None:
        self.ctrl.zoom_in()

    def _slot_zoom_out(self) -> None:
        self.ctrl.zoom_out()

    def _slot_reset_zoom(self) -> None:
        self.ctrl.reset_zoom()

    def _slot_report(self) -> None:
        self.ctrl.build_report()
        self._on_report_ready(self.ctrl.report_text, self.ctrl.paths)

    def _slot_stress_changed(self, enabled: bool) -> None:
        self._stress_on = bool(enabled)
        if self._stress_on:
            self._schedule_stress()
            self._log("INFO", "Стресс-тест включён: авто-перерисовка каждые "
                              f"{self.opts.stress_interval_ms} мс")
        else:
            self._cancel(self._job_stress)
            self._job_stress = None
            self._log("INFO", "Стресс-тест выключен")

    def _toggle_pause(self) -> None:
        """Пауза: перестаём дописывать точки, вид остаётся доступным."""
        self._paused = not self._paused
        if self._paused:
            self._cancel(self._job_stress)
            self._job_stress = None
            self._log("INFO", "Пауза: точки остановлены, график можно рассматривать")
        else:
            if self._stress_on:
                self._schedule_stress()
            self._log("INFO", "Продолжаем: новые точки пошли")
        if hasattr(self, "btn_pause"):
            self.btn_pause.configure(text="Продолжить" if self._paused else "Пауза")
        if self._paused:
            self._speak_event(tts_engine.diff_phrase(getattr(self, "_last_payload", None)))

    # --------------------------------------------------------------- речь
    def _on_speak(self) -> None:
        """Кнопка и Enter: фраза уходит в очередь, окно не замирает."""
        self.speech.say(self.var_tts_text.get())
        self._drain_tts()

    def _on_tts_engine(self) -> None:
        """Способ синтеза: переключение на лету, следующая фраза — новым."""
        name = tts_engine.engine_for_label(self.var_tts_engine.get())
        self.speech.set_engine(name)
        self._drain_tts()

    def _on_tts_play(self) -> None:
        """Путь вывода готового файла: winsound, MCI или SoundPlayer."""
        name = tts_engine.playback_for_label(self.var_tts_play.get())
        self.speech.set_playback(name)
        self._drain_tts()

    def _on_tts_events(self) -> None:
        on = bool(self.var_tts_events.get())
        self._log("INFO", theme.TTS_EVENTS_ON if on else theme.TTS_EVENTS_OFF)

    def _on_tts_voice(self) -> None:
        """Галочка «искажение по речи»: включить/выключить контур фразы."""
        on = bool(self.var_tts_voice.get())
        envelope = self.speech.envelope if on else None
        self.ctrl.set_voice_envelope(envelope)   # view → render_request → кадр
        if on and envelope is None:
            self._log("INFO", theme.TTS_VOICE_WAIT)
        elif on and self.ctrl.model.distortion <= 0.0:
            self._log("WARN", theme.TTS_VOICE_ZERO)
        else:
            self._log("INFO", theme.TTS_VOICE_ON if on else theme.TTS_VOICE_OFF)

    def _apply_voice(self) -> None:
        """Новая фраза → её контур громкости становится шумом на графике."""
        envelope = self.speech.pop_envelope()
        if envelope is None or not self.var_tts_voice.get():
            return
        self.ctrl.set_voice_envelope(envelope)   # контур → шум → кадр

    def _speak_event(self, phrase: str) -> None:
        """Озвучка события — только если флажок включён."""
        if not self.var_tts_events.get():
            return
        self.speech.say(phrase)
        self._drain_tts()

    def _drain_tts(self) -> None:
        """Забирает события движка в журнал и обновляет строку состояния.

        Вызывается из GUI-таймера, а не из потока речи: Tk не разрешает
        трогать виджеты из чужого потока.
        """
        if getattr(self, "_closing", False):
            return
        for level, message in self.speech.pop_events():
            self._log(level, message)
        self._apply_voice()
        self.var_tts.set(theme.TTS_SPEAKING if self.speech.is_speaking
                         else tts_engine.status_text(self.speech.engine))

    def _on_speed_changed(self) -> None:
        """Меняет период авто-перерисовки без перезапуска окна."""
        raw = self.var_speed.get().split()[0]
        try:
            ms = max(30, int(raw))
        except ValueError:
            return
        self.opts.stress_interval_ms = ms
        if self._stress_on:
            self._schedule_stress()
        self._log("INFO", f"Скорость появления точек: кадр каждые {ms} мс")

    def _on_follow_changed(self) -> None:
        if getattr(self, "ctrl", None) is None:
            return
        self.ctrl.model.follow = bool(self.var_follow.get())
        self._log("INFO", "Камера за графиком: "
                  + ("вкл" if self.ctrl.model.follow else "выкл"))

    def _on_kind_changed(self) -> None:
        self.var_kind_hint.set(describe(self.var_kind.get()))
        self.signals.show_graph.emit(self.var_kind.get())
        self._speak_event(tts_engine.kind_phrase(self.var_kind.get()))

    # ------------------------------------------------------- вид: 3 или 1
    def _on_view_changed(self) -> None:
        """Селектор «Вид»: переключение раскладки без перезапуска окна."""
        mode = chart_grid.mode_for_label(self.var_view.get())
        self.grid.set_mode(mode)
        self._log("INFO", f"Вид: {chart_grid.MODE_HINTS[mode]}")
        self._redraw()

    def _on_view_mode(self, mode: str) -> None:
        """Клик по графику: синхронизирует селектор и перерисовывает кадр.

        ``set_mode`` идемпотентен, поэтому повторный вызов безопасен и
        состояние сетки совпадает с подписью в любом случае.
        """
        self.grid.set_mode(mode)
        self.var_view.set(chart_grid.label_for(mode))
        self._log("INFO", f"Вид: {chart_grid.MODE_HINTS[mode]}")
        self._redraw()

    def _redraw(self) -> None:
        """Перерисовать последний кадр в новом виде (данные не трогаются)."""
        payload = getattr(self, "_last_payload", None)
        if payload is None and getattr(self, "ctrl", None) is not None:
            payload = self.ctrl.model.payload()
        if payload is not None:
            self._render(payload)

    def _on_distortion_changed(self) -> None:
        """Искажение в процентах: применяется к новым точкам."""
        raw = self.var_distortion.get().replace("%", "").strip()
        try:
            percent = float(raw)
        except ValueError:
            return
        self.ctrl.set_distortion(percent)
        self._log("INFO", f"Искажение сигнала: {percent:.0f}% · история не переписана")

    def _on_live_browser(self) -> None:
        """Открывает живой график в браузере (сервер поднимается один раз)."""
        if getattr(self, "_live", None) is None:
            self._live = chart_live.LiveChart(title=theme.title_for(self.opts.toolkit))
        self._live.interval_ms = max(100, int(self.opts.stress_interval_ms))
        url = self._live.start()
        self._live.update(self.ctrl.model.payload())
        self._live.open()
        self._log("OK", f"Живой график в браузере: {url} — обновляется сам")

    def _on_wheel(self, event: tk.Event) -> None:
        if event.delta > 0:
            self.signals.zoom_in.emit()
        elif event.delta < 0:
            self.signals.zoom_out.emit()

    # =========================================================== отрисовка
    def _render(self, payload: ViewPayload) -> None:
        """Слот кадра: единственное место, где трогаем matplotlib."""
        try:
            t0 = time.perf_counter()
            self._last_payload = payload

            # Кадр уходит во все графики текущего вида: данные, пределы,
            # заголовки, клиппинг и численная проверка кадра — внутри сетки.
            self._update_scrollbars()
            violations = self.grid.render(payload)
            self.var_hint.set(f"{self.grid.summary()} · {theme.HINT_CLIP}")

            self.canvas.draw()   # синхронно: нужно для честного замера кадра
            ms = (time.perf_counter() - t0) * 1000.0

            self.ctrl.record_render(ms, payload.points_visible, violations)
            self.ctrl.opts.extra["canvas_px"] = (
                f"{self.canvas_widget.winfo_width()}×{self.canvas_widget.winfo_height()}"
            )
            # Живой график в браузере получает тот же кадр, что и окно.
            if getattr(self, "_live", None) is not None and self._live.running:
                self._live.update(payload)
            self.var_head.set(
                f"{payload.kind} · {payload.points_total} точек · зум {payload.zoom_label} "
                f"· в кадре {payload.points_visible} · {payload.distortion_label} "
                f"· {ms:.1f} мс"
            )
            self.var_zoom.set(
                f"Масштаб {payload.zoom_label} · окно {payload.points_visible} из "
                f"{payload.points_total} точек"
            )
            self.var_renders.set(str(self.ctrl.diag.renders))
            self.var_render_ms.set(f"{ms:.1f} мс")
            self.var_clip.set(str(self.ctrl.diag.clip_violations))
        except Exception:  # noqa: BLE001 — не роняем event loop
            self.ctrl.diag.error("Ошибка отрисовки кадра")
            self._log("ERROR", traceback.format_exc(limit=3))

    # ============================================================== память
    def _on_memory(self, m: dict) -> None:
        self.var_rss.set(f"{m['rss_mb']:.1f} МБ")
        self.var_delta.set(f"{m['rss_delta_mb']:+.1f} МБ")
        self.var_slope.set(f"{m['slope_mb_h']:+.2f} МБ/ч")
        self.var_threads.set(str(m["threads"]))
        self.var_ram.set(f"{m['sys_used_pct']:.1f} % · {m['sys_avail_gb']:.2f} ГБ своб.")
        self.var_ram_pct.set(m["sys_used_pct"])
        self.var_uptime.set(theme.fmt_uptime(m["uptime"]))
        self.var_renders.set(str(m["renders"]))
        self.var_render_ms.set(f"{m['render_ms']:.1f} мс")

    # ========================================================= диагностика
    def _on_event(self, level: str, message: str) -> None:
        self._log(level, message)

    def _on_report_ready(self, text: str, paths: dict) -> None:
        self._log("HEAD", "── ИТОГОВЫЙ ОТЧЁТ " + "─" * 24)
        for line in text.splitlines():
            self._log("INFO", line)
        if paths:
            self._log("OK", f"Сохранено: {paths.get('report')}")

    def _log(self, level: str, message: str) -> None:
        """Пишет строку в панель диагностики, обрезая историю (анти-утечка)."""
        if not self.txt.winfo_exists():
            return
        prefix = {"INFO": "·", "OK": "✓", "WARN": "!", "ERROR": "×", "HEAD": "»"}.get(level, "·")
        self.txt.configure(state="normal")
        self.txt.insert("end", f"{prefix} {message}\n", level)
        # Держим не больше 600 строк — Text тоже склонен накапливать память.
        lines = int(self.txt.index("end-1c").split(".")[0])
        if lines > 600:
            self.txt.delete("1.0", f"{lines - 600}.0")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _open_logs(self) -> None:
        path = os.path.abspath(self.ctrl.log.dir)
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            self._log("WARN", f"Не удалось открыть каталог: {path}")

    # ============================================================== таймеры
    def _start_session(self) -> None:
        self.ctrl.start()
        self._schedule_memory()
        if hasattr(self, "var_follow"):
            self.var_follow.set(self.ctrl.model.follow)
            self.var_speed.set(f"{self.opts.stress_interval_ms} мс")
        if self._stress_on:
            self._schedule_stress()
        if self.opts.duration_s > 0:
            self._log("INFO", f"Автостоп через {self.opts.duration_s:.0f} с")
            self._job_deadline = self.after(int(self.opts.duration_s * 1000), self._on_deadline)

    def _schedule_memory(self) -> None:
        self._job_mem = self.after(self.opts.sample_interval_ms, self._tick_memory)

    def _tick_memory(self) -> None:
        if self._closing:
            return
        self.ctrl.tick()
        self._drain_tts()
        self._schedule_memory()

    def _schedule_stress(self) -> None:
        self._cancel(self._job_stress)
        self._job_stress = self.after(self.opts.stress_interval_ms, self._tick_stress)

    def _tick_stress(self) -> None:
        if self._closing or not self._stress_on or self._paused:
            return
        self.ctrl.stress_tick()
        self._schedule_stress()

    def _on_deadline(self) -> None:
        self._log("OK", "Автостоп по таймеру: формирую отчёт и закрываю окно")
        self.close()

    def _cancel(self, job: str | None) -> None:
        if job:
            try:
                self.after_cancel(job)
            except Exception:  # noqa: BLE001
                pass

    # ============================================================== закрытие
    def close(self) -> None:
        if self._closing:
            return
        self._closing = True

        for job in (self._job_mem, self._job_stress, self._job_deadline):
            self._cancel(job)
        self._job_mem = self._job_stress = self._job_deadline = None

        try:
            text, paths = self.ctrl.finish()
            print("\n" + text)
            print(f"\nФайлы: {paths}")
        except Exception:  # noqa: BLE001
            print(traceback.format_exc())

        self.speech.close()
        self.ctrl.shutdown()
        self.signals.clear()

        # Сервер живого графика держит поток — закрываем до уничтожения окна.
        if getattr(self, "_live", None) is not None:
            self._live.stop()

        try:
            self.fig.clear()
            self.canvas_widget.destroy()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()


# ===================================================================== CLI
def make_options(args) -> SessionOptions:
    return SessionOptions(
        toolkit="Tkinter",
        canvas_name="FigureCanvasTkAgg",
        log_dir=args.log_dir,
        n_points=args.points,
        sample_interval_ms=args.interval,
        stress_interval_ms=args.stress_interval,
        duration_s=args.duration,
        seed=args.seed,
        auto_stress=args.stress,
        growth=args.growth,
        growth_step=args.growth_step,
        distortion=getattr(args, "distortion", 0.0),
    )


def main(argv: list[str] | None = None) -> int:
    theme.enable_windows_dpi_awareness()
    args = build_parser("Matplotlib GUI Compare — Tkinter + TkAgg").parse_args(argv)
    logging_setup.setup(args.log_dir, level=args.log_level)
    TkCompareApp(make_options(args)).mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
