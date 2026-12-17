# ═══ ui_wx.py ════════════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : окно №3 — wxPython + FigureCanvasWxAgg
# ЗАВИСИТ ОТ : session_controller, chart_render, cli_options, theme
# ИСПОЛЬЗУЮТ  : запускается как python -m ui_wx
# ──────────────────────────────────────────────────────────────────────
"""Приложение №3 — wxPython + ``matplotlib.backends.backend_wxagg``.

Особенности реализации
----------------------
* **Жёсткая рамка.** Canvas лежит в ``wx.Panel`` с ``wx.SIMPLE_BORDER``
  и добавляется в ``wx.BoxSizer`` с ``wx.EXPAND``. Родной для wx
  ``wxAUI``-подобный менеджер раскладки не даёт виджету выйти за панель,
  а сам canvas рисует только в своём клиентском прямоугольнике.
* **События.** Кнопки используют ``Bind(wx.EVT_BUTTON, slot)`` — это
  канонический аналог Slot/Signal в wxPython; шина контроллера
  подключается к методам-слотам ``_render/_on_memory``.
* **Без утечек.** Один ``Line2D`` + ``set_data``; таймеры
  ``wx.Timer`` останавливаются в ``EVT_CLOSE``, журнал обрезается
  по длине, ``Figure`` очищается перед ``Destroy``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import traceback

import matplotlib

matplotlib.use("WXAgg", force=True)

import wx
from matplotlib.backends.backend_wxagg import FigureCanvasWxAgg
from matplotlib.figure import Figure
from wx.lib.buttons import GenButton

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

LOG_MAX_CHARS = 60_000   # жёсткий предел журнала диагностики


def _font(size: int = 9, *, bold: bool = False, mono: bool = False) -> wx.Font:
    family = wx.FONTFAMILY_TELETYPE if mono else wx.FONTFAMILY_DEFAULT
    weight = wx.FONTWEIGHT_BOLD if bold else wx.FONTWEIGHT_NORMAL
    return wx.Font(size, family, wx.FONTSTYLE_NORMAL, weight)


def _caption(parent: wx.Window, label: str) -> wx.StaticText:
    """Подпись слева от списка: ширина фиксирована.

    wx считает лучшее место под текст до того, как мы поставим шрифт темы,
    поэтому «Скорость» и «Искажение» обрезались на последней букве.
    """
    lbl = _bg(wx.StaticText(parent, label=label), parent)
    lbl.SetForegroundColour(theme.MUTED)   # без этого текст чёрный на тёмном
    lbl.SetFont(_font(8))
    lbl.SetMinSize((72, -1))
    return lbl


def _bg(widget, parent: wx.Window):
    """Фон как у родителя: на Windows цвет панели не наследуется.

    StaticText, CheckBox и ComboBox остаются системно светло-серыми, а текст
    у нас светлый — надписи на них просто пропадают. Поэтому фон ставим
    каждому контролу руками.
    """
    widget.SetBackgroundColour(parent.GetBackgroundColour())
    return widget


class WxCompareFrame(wx.Frame):
    """Главное окно wxPython-варианта."""

    def __init__(self, opts: SessionOptions) -> None:
        super().__init__(None, title=theme.title_for(opts.toolkit), size=(1280, 780))
        configure_matplotlib()
        self.opts = opts
        self.ctrl = SessionController(opts)
        # Речь: свой поток и очередь, GUI его не ждёт.
        self.speech = tts_engine.Speech()

        self._closing = False
        self._stress_on = bool(opts.auto_stress)
        self._labels: dict[str, wx.StaticText] = {}
        self._call_later: wx.CallLater | None = None

        # DPI: wx умеет FromDIP, но размер окна задаём вручную, иначе
        # на 150 % окно открывается маленьким для своих же шрифтов.
        self._screen = ui_dpi.screen_info()
        self.SetSize((ui_dpi.scaled(1280, self._screen.scale),
                      ui_dpi.scaled(780, self._screen.scale)))
        self.SetMinSize((ui_dpi.scaled(1080, self._screen.scale),
                         ui_dpi.scaled(660, self._screen.scale)))
        self.SetBackgroundColour(theme.BG)
        self._build_ui()
        self._connect_events()

        self._timer_mem = wx.Timer(self)
        self._timer_stress = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._tick_memory, self._timer_mem)
        self.Bind(wx.EVT_TIMER, self._tick_stress, self._timer_stress)
        self.Bind(wx.EVT_CLOSE, self._on_close)

        wx.CallLater(60, self._start_session)
    # =================================================================== UI
    def _build_ui(self) -> None:
        root = wx.Panel(self)
        root.SetBackgroundColour(theme.BG)
        outer = wx.BoxSizer(wx.HORIZONTAL)

        outer.Add(self._build_plot_area(root), 1, wx.EXPAND | wx.ALL, 8)
        outer.Add(self._build_side_panel(root), 0, wx.EXPAND | wx.TOP | wx.BOTTOM | wx.RIGHT, 8)
        root.SetSizer(outer)

    def _build_plot_area(self, parent: wx.Window) -> wx.Window:
        left = wx.Panel(parent)
        left.SetBackgroundColour(theme.BG)
        lay = wx.BoxSizer(wx.VERTICAL)

        self.lbl_head = _bg(wx.StaticText(left, label="ожидание первого кадра…"), left)
        self.lbl_head.SetForegroundColour(theme.FG)
        self.lbl_head.SetFont(_font(9, bold=True))
        lay.Add(self.lbl_head, 0, wx.BOTTOM, 6)

        # --- Жёсткая рамка графика -------------------------------------
        self.plot_panel = wx.Panel(left, style=wx.SIMPLE_BORDER)
        self.plot_panel.SetBackgroundColour(theme.PLOT_BG)
        plot_sizer = wx.BoxSizer(wx.VERTICAL)

        self.fig = Figure(figsize=(8.4, 5.2), dpi=100, facecolor=theme.PLOT_BG)
        # Три графика и режим «один график + разница» — общий модуль chart_grid:
        # раскладка и цвета те же, что в Tk- и Qt-вариантах.
        self.grid = chart_grid.ChartGrid(self.fig)

        self.canvas = FigureCanvasWxAgg(self.plot_panel, -1, self.fig)
        self.canvas.SetMinSize((420, 260))
        # Клик по графику открывает сравнение, повторный — возвращает сетку.
        self.grid.connect(self.canvas, self._on_view_mode, self._on_grid_scroll)

        # Полосы прокрутки: справа и снизу от графика, внутри той же рамки.
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self.canvas, 1, wx.EXPAND | wx.ALL, 2)
        self.vbar = wx.ScrollBar(self.plot_panel, style=wx.SB_VERTICAL)
        self.vbar.SetScrollbar(0, 1000, 1000, 100)
        self.vbar.Bind(wx.EVT_SCROLL, lambda e: self._scroll_to("y", e.GetPosition() / 1000.0))
        row.Add(self.vbar, 0, wx.EXPAND | wx.TOP | wx.BOTTOM | wx.RIGHT, 2)
        plot_sizer.Add(row, 1, wx.EXPAND)

        self.hbar = wx.ScrollBar(self.plot_panel, style=wx.SB_HORIZONTAL)
        self.hbar.SetScrollbar(0, 1000, 1000, 100)
        self.hbar.Bind(wx.EVT_SCROLL, lambda e: self._scroll_to("x", e.GetPosition() / 1000.0))
        plot_sizer.Add(self.hbar, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 2)
        self.plot_panel.SetSizer(plot_sizer)
        lay.Add(self.plot_panel, 1, wx.EXPAND)

        # Подпись под графиком: вид, Δ RMS и напоминание про клиппинг.
        self.lbl_hint = _bg(wx.StaticText(left, label=theme.HINT_CLIP), left)
        self.lbl_hint.SetForegroundColour(theme.MUTED)
        self.lbl_hint.SetFont(_font(8))
        lay.Add(self.lbl_hint, 0, wx.TOP, 6)

        left.SetSizer(lay)
        return left

    # ------------------------------------------------- полосы прокрутки
    def _on_grid_scroll(self, lo: float) -> None:
        """Полоса под графиком: дробное lo, кадр без полной пересборки."""
        ctrl = getattr(self, "ctrl", None)
        if ctrl is None or getattr(self, "_syncing", False):
            return
        payload = ctrl.model.set_view_frac("x", lo)
        self.grid.render(payload)
        self.grid.sync_x(*ctrl.model.view_frac("x"))
        self._last_payload = payload
        if hasattr(self, "chk_follow"):
            self.chk_follow.SetValue(ctrl.model.follow)
        self.canvas.draw_idle()

    def _scroll_to(self, axis: str, frac: float) -> None:
        """Прокрутка двигает окно просмотра, данные не трогаются."""
        ctrl = getattr(self, "ctrl", None)
        if ctrl is None or getattr(self, "_syncing", False):
            return
        ctrl.model.set_view_frac(axis, frac)

    def _sync_scrollbars(self) -> None:
        ctrl = getattr(self, "ctrl", None)
        if ctrl is None or not hasattr(self, "hbar"):
            return
        self._syncing = True
        try:
            lo, hi = ctrl.model.view_frac("x")
            self.hbar.SetScrollbar(int(lo * 1000), max(10, int((hi - lo) * 1000)), 1000, 100)
            lo, hi = ctrl.model.view_frac("y")
            self.vbar.SetScrollbar(int(lo * 1000), max(10, int((hi - lo) * 1000)), 1000, 100)
            self.grid.sync_x(*ctrl.model.view_frac("x"))
            if hasattr(self, "chk_follow"):
                self.chk_follow.SetValue(ctrl.model.follow)
        finally:
            self._syncing = False

    def _build_side_panel(self, parent: wx.Window) -> wx.Window:
        # Панель прокручивается: содержимого на 848 px, а окно 800 — без
        # прокрутки последняя карточка обрезалась и журнал схлопывался в ноль.
        side = wx.ScrolledWindow(parent, style=wx.VSCROLL)
        side.SetBackgroundColour(theme.BG)
        side.SetMinSize((380, -1))
        side.SetScrollRate(0, 12)
        lay = wx.BoxSizer(wx.VERTICAL)

        # Телеметрия: строки и порядок из ui_common, как в Tk и Qt.
        for sec in ui_common.TOP_SECTIONS:
            block, grid, card = self._card(side, sec.title)
            for row, (label, key) in enumerate(sec.rows):
                self._row(grid, card, row, label, key)
            if sec.bar:
                self.gauge = wx.Gauge(card, range=100, size=(-1, 6), style=wx.GA_HORIZONTAL)
                self.gauge.SetBackgroundColour(theme.PANEL_ALT)
                grid.Add(self.gauge, (len(sec.rows), 0), (1, 2), wx.EXPAND | wx.TOP, 4)
            lay.Add(block, 0, wx.EXPAND | wx.BOTTOM, 8)

        block, grid, card = self._card(side, theme.SEC_GRAPH)
        self.combo = _bg(wx.ComboBox(card, choices=list(GRAPH_TYPES), style=wx.CB_READONLY), card)
        self.combo.SetSelection(0)
        grid.Add(self.combo, (0, 0), (1, 2), wx.EXPAND)
        self.lbl_kind_hint = _bg(wx.StaticText(card, label=describe(GRAPH_TYPES[0])), card)
        self.lbl_kind_hint.SetForegroundColour(theme.MUTED)
        self.lbl_kind_hint.SetFont(_font(8))
        grid.Add(self.lbl_kind_hint, (1, 0), (1, 2), wx.TOP, 4)

        # Вид: три графика сразу или один крупный с полосой разницы.
        view_row = wx.BoxSizer(wx.HORIZONTAL)
        view_row.Add(_caption(card, "Вид"), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.cmb_view = _bg(wx.ComboBox(
            card, choices=[chart_grid.label_for(m) for m in chart_grid.MODE_CHOICES],
            style=wx.CB_READONLY), card)
        self.cmb_view.SetSelection(0)
        self.cmb_view.Bind(wx.EVT_COMBOBOX, self._on_view_changed)
        view_row.Add(self.cmb_view, 1, wx.EXPAND)
        grid.Add(view_row, (2, 0), (1, 2), wx.EXPAND | wx.TOP, 6)

        # Скорость появления точек: период таймера авто-перерисовки.
        speed_row = wx.BoxSizer(wx.HORIZONTAL)
        speed_row.Add(_caption(card, "Скорость"), 0,
                      wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.cmb_speed = _bg(wx.ComboBox(card, choices=list(ui_common.SPEED_CHOICES),
                                        style=wx.CB_READONLY), card)
        self.cmb_speed.SetValue(f"{self.opts.stress_interval_ms} мс")
        self.cmb_speed.Bind(wx.EVT_COMBOBOX, self._on_speed_changed)
        speed_row.Add(self.cmb_speed, 1, wx.EXPAND)
        grid.Add(speed_row, (3, 0), (1, 2), wx.EXPAND | wx.TOP, 6)

        # Искажение в процентах: шум накладывается только на новые точки.
        dist_row = wx.BoxSizer(wx.HORIZONTAL)
        dist_row.Add(_caption(card, "Искажение"), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.cmb_distortion = _bg(wx.ComboBox(
            card, choices=[f"{p}%" for p in DISTORTION_CHOICES], style=wx.CB_READONLY), card)
        self.cmb_distortion.SetValue(f"{self.opts.distortion:.0f}%")
        self.cmb_distortion.Bind(wx.EVT_COMBOBOX, self._on_distortion_changed)
        dist_row.Add(self.cmb_distortion, 1, wx.EXPAND)
        grid.Add(dist_row, (4, 0), (1, 2), wx.EXPAND | wx.TOP, 6)

        self.chk_follow = _bg(wx.CheckBox(card, label="Следить за графиком"), card)
        self.chk_follow.SetValue(True)
        self.chk_follow.SetForegroundColour(theme.FG)
        self.chk_follow.Bind(wx.EVT_CHECKBOX, self._on_follow_toggled)
        grid.Add(self.chk_follow, (5, 0), (1, 2), wx.TOP, 6)

        # Пауза: таймер кадров встаёт, окно остаётся живым для просмотра.
        self.btn_pause = self._button(card, "Пауза")
        self.btn_pause.Bind(wx.EVT_BUTTON, self._on_pause)
        grid.Add(self.btn_pause, (6, 0), (1, 2), wx.EXPAND | wx.TOP, 6)

        self.btn_show = self._button(card, theme.BTN_SHOW, accent=True)
        grid.Add(self.btn_show, (7, 0), (1, 2), wx.EXPAND | wx.TOP, 6)

        self.btn_live = self._button(card, theme.BTN_LIVE)
        self.btn_live.Bind(wx.EVT_BUTTON, self._on_live_browser)
        grid.Add(self.btn_live, (8, 0), (1, 2), wx.EXPAND | wx.TOP, 4)
        lay.Add(block, 0, wx.EXPAND | wx.BOTTOM, 8)

        block, grid, card = self._card(side, theme.SEC_ZOOM)
        self.btn_in = self._button(card, theme.BTN_ZOOM_IN)
        self.btn_out = self._button(card, theme.BTN_ZOOM_OUT)
        self.btn_reset = self._button(card, theme.BTN_RESET)
        for i, btn in enumerate((self.btn_in, self.btn_out, self.btn_reset)):
            grid.Add(btn, (0, i), (1, 1), wx.EXPAND)
            if i:                       # колонка 0 уже сделана растягиваемой в _card
                grid.AddGrowableCol(i, 1)
        self.lbl_zoom = _bg(wx.StaticText(card, label="Масштаб 1× · весь ряд"), card)
        self.lbl_zoom.SetForegroundColour(theme.MUTED)
        self.lbl_zoom.SetFont(_font(8))
        grid.Add(self.lbl_zoom, (1, 0), (1, 3), wx.TOP, 5)
        lay.Add(block, 0, wx.EXPAND | wx.BOTTOM, 8)

        # Речь (TTS): подписи, поле и кнопка — из ui_common и theme.
        sec = ui_common.TTS_SECTION
        block, grid, card = self._card(side, sec.title)
        for row, (label, key) in enumerate(sec.rows):
            self._row(grid, card, row, label, key)
        base = len(sec.rows)

        # Способ вывода голоса: главное — выбор способа, текст вторичен.
        engine_row = wx.BoxSizer(wx.HORIZONTAL)
        engine_row.Add(_caption(card, theme.TTS_ROW_ENGINE), 0,
                       wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.cmb_tts_engine = _bg(wx.ComboBox(
            card, choices=[tts_engine.ENGINE_LABELS[e] for e in tts_engine.ENGINES],
            style=wx.CB_READONLY), card)
        self.cmb_tts_engine.SetSelection(0)
        self.cmb_tts_engine.Bind(wx.EVT_COMBOBOX, self._on_tts_engine)
        engine_row.Add(self.cmb_tts_engine, 1, wx.EXPAND)
        grid.Add(engine_row, (base, 0), (1, 2), wx.EXPAND | wx.TOP, 6)

        play_row = wx.BoxSizer(wx.HORIZONTAL)
        play_row.Add(_caption(card, theme.TTS_ROW_PLAYBACK), 0,
                     wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.cmb_tts_play = _bg(wx.ComboBox(
            card, choices=[tts_engine.PLAYBACK_LABELS[p] for p in tts_engine.PLAYBACKS],
            style=wx.CB_READONLY), card)
        self.cmb_tts_play.SetSelection(0)
        self.cmb_tts_play.Bind(wx.EVT_COMBOBOX, self._on_tts_play)
        play_row.Add(self.cmb_tts_play, 1, wx.EXPAND)
        grid.Add(play_row, (base + 1, 0), (1, 2), wx.EXPAND | wx.TOP, 6)

        self.edit_tts = _bg(wx.TextCtrl(card, value=ui_common.TTS_DEFAULT,
                                        style=wx.TE_PROCESS_ENTER), card)
        self.edit_tts.SetBackgroundColour(theme.PLOT_BG)
        self.edit_tts.SetForegroundColour(theme.FG)
        self.edit_tts.SetFont(_font(9))
        self.edit_tts.Bind(wx.EVT_TEXT_ENTER, self._on_speak)
        grid.Add(self.edit_tts, (base + 2, 0), (1, 2), wx.EXPAND | wx.TOP, 6)

        self.btn_tts = self._button(card, ui_common.TTS_BUTTON, accent=True)
        self.btn_tts.Bind(wx.EVT_BUTTON, self._on_speak)
        grid.Add(self.btn_tts, (base + 3, 0), (1, 2), wx.EXPAND | wx.TOP, 4)

        hint = _bg(wx.StaticText(card, label=ui_common.TTS_HINT), card)
        hint.SetForegroundColour(theme.MUTED)
        hint.SetFont(_font(7))
        grid.Add(hint, (base + 4, 0), (1, 2), wx.TOP, 3)

        self.chk_tts_events = _bg(wx.CheckBox(card, label=theme.CHK_TTS_EVENTS), card)
        self.chk_tts_events.SetForegroundColour(theme.FG)
        self.chk_tts_events.SetFont(_font(8))
        self.chk_tts_events.Bind(wx.EVT_CHECKBOX, self._on_tts_events)
        grid.Add(self.chk_tts_events, (base + 5, 0), (1, 2), wx.TOP, 5)

        # Речь → график: громкость фразы становится формой искажения.
        self.chk_tts_voice = _bg(wx.CheckBox(card, label=ui_common.TTS_VOICE), card)
        self.chk_tts_voice.SetForegroundColour(theme.FG)
        self.chk_tts_voice.SetFont(_font(8))
        self.chk_tts_voice.Bind(wx.EVT_CHECKBOX, self._on_tts_voice)
        grid.Add(self.chk_tts_voice, (base + 6, 0), (1, 2), wx.TOP, 3)
        lay.Add(block, 0, wx.EXPAND | wx.BOTTOM, 8)

        for sec in ui_common.BOTTOM_SECTIONS:
            block, grid, card = self._card(side, sec.title)
            for row, (label, key) in enumerate(sec.rows):
                self._row(grid, card, row, label, key)
            lay.Add(block, 0, wx.EXPAND | wx.BOTTOM, 8)

        self.chk_stress = _bg(wx.CheckBox(side, label=theme.CHK_STRESS), side)
        self.chk_stress.SetValue(self._stress_on)
        self.chk_stress.SetForegroundColour(theme.FG)
        lay.Add(self.chk_stress, 0, wx.BOTTOM, 4)

        self.btn_report = self._button(side, theme.BTN_REPORT)
        lay.Add(self.btn_report, 0, wx.EXPAND | wx.BOTTOM, 4)

        self.btn_logs = self._button(side, theme.BTN_LOGS)
        lay.Add(self.btn_logs, 0, wx.EXPAND | wx.BOTTOM, 10)

        sec = _bg(wx.StaticText(side, label=theme.SEC_DIAG), side)
        sec.SetForegroundColour(theme.ACCENT)
        sec.SetFont(_font(8, bold=True))
        lay.Add(sec, 0, wx.BOTTOM, 4)

        self.txt = wx.TextCtrl(
            side, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2 | wx.BORDER_SIMPLE,
        )
        self.txt.SetBackgroundColour(theme.PLOT_BG)
        self.txt.SetForegroundColour(theme.MUTED)
        self.txt.SetFont(_font(8, mono=True))
        lay.Add(self.txt, 1, wx.EXPAND)

        side.SetSizer(lay)
        # Карточки получили строки уже после _card(), поэтому «подогнать по
        # содержимому» можно только сейчас: иначе панель выше клиентской
        # области, и wx молча обрезает последнюю карточку.
        for block in side.GetChildren():
            if isinstance(block, wx.Panel):
                block.Fit()
        lay.Layout()
        side.FitInside()
        self._side = side
        return side

    def _button(self, parent: wx.Window, label: str, *, accent: bool = False) -> GenButton:
        """Кнопка с собственным рисованием: нативные wx.Button игнорируют цвета."""
        btn = GenButton(parent, -1, label)
        btn.SetBezelWidth(0)
        btn.SetBackgroundColour(theme.ACCENT if accent else theme.PANEL_ALT)
        btn.SetForegroundColour("#08111c" if accent else theme.FG)
        btn.SetFont(_font(9, bold=accent))
        return btn

    def _card(self, parent: wx.Window, title: str):
        """Секция: заголовок + карточка с сеткой «подпись/значение»."""
        block = wx.Panel(parent)
        block.SetBackgroundColour(theme.BG)
        v = wx.BoxSizer(wx.VERTICAL)

        lbl = _bg(wx.StaticText(block, label=title), block)
        lbl.SetForegroundColour(theme.ACCENT)
        lbl.SetFont(_font(8, bold=True))
        v.Add(lbl, 0, wx.BOTTOM, 3)

        card = wx.Panel(block)
        card.SetBackgroundColour(theme.PANEL_ALT)
        grid = wx.GridBagSizer(vgap=2, hgap=6)
        grid.AddGrowableCol(0, 1)   # одна колонка «подпись» тянется всегда
        wrap = wx.BoxSizer(wx.VERTICAL)
        wrap.Add(grid, 1, wx.EXPAND | wx.ALL, 8)
        card.SetSizer(wrap)
        v.Add(card, 0, wx.EXPAND)

        block.SetSizer(v)
        return block, grid, card

    def _row(self, grid: wx.GridBagSizer, card: wx.Window, row: int,
             label: str, key: str) -> None:
        lbl = _bg(wx.StaticText(card, label=label), card)
        lbl.SetForegroundColour(theme.MUTED)
        lbl.SetFont(_font(8))
        val = _bg(wx.StaticText(card, label="—", style=wx.ALIGN_RIGHT), card)
        val.SetForegroundColour(theme.FG)
        val.SetFont(_font(10, bold=True, mono=True))
        # Фиксированная ширина: StaticText не пересчитывает размер при
        # смене текста, иначе «42.1 мс» обрезалось бы до «42».
        val.SetMinSize((145, -1))
        grid.Add(lbl, (row, 0), (1, 1), wx.ALIGN_CENTER_VERTICAL)
        grid.Add(val, (row, 1), (1, 1), wx.ALIGN_RIGHT | wx.ALIGN_CENTER_VERTICAL)
        self._labels[key] = val

    # ============================================================= события
    def _connect_events(self) -> None:
        # wx-события → слоты
        self.btn_show.Bind(wx.EVT_BUTTON, self._on_show)
        self.btn_in.Bind(wx.EVT_BUTTON, self._on_zoom_in)
        self.btn_out.Bind(wx.EVT_BUTTON, self._on_zoom_out)
        self.btn_reset.Bind(wx.EVT_BUTTON, self._on_reset_zoom)
        self.btn_report.Bind(wx.EVT_BUTTON, self._on_report)
        self.btn_logs.Bind(wx.EVT_BUTTON, self._on_open_logs)
        self.combo.Bind(wx.EVT_COMBOBOX, self._on_kind)
        self.chk_stress.Bind(wx.EVT_CHECKBOX, self._on_stress_toggled)

        self.canvas.Bind(wx.EVT_MOUSEWHEEL, self._on_wheel)
        # шина контроллера → слоты
        self.ctrl.render_request.connect(self._render)
        self.ctrl.memory_update.connect(self._on_memory)
        self.ctrl.diag.event_signal.connect(self._on_event)
        self.ctrl.report_ready.connect(self._on_report_ready)

    def _on_show(self, _evt) -> None:
        self.ctrl.show_graph(self.combo.GetStringSelection())

    def _on_zoom_in(self, _evt=None) -> None:
        self.ctrl.zoom_in()

    def _on_zoom_out(self, _evt=None) -> None:
        self.ctrl.zoom_out()

    def _on_reset_zoom(self, _evt=None) -> None:
        self.ctrl.reset_zoom()

    def _on_kind(self, _evt) -> None:
        kind = self.combo.GetStringSelection()
        self.lbl_kind_hint.SetLabel(describe(kind))
        self.ctrl.show_graph(kind)
        self._speak_event(tts_engine.kind_phrase(kind))

    def _on_wheel(self, evt) -> None:
        if evt.GetWheelRotation() > 0:
            self._on_zoom_in()
        else:
            self._on_zoom_out()

    def _on_follow_toggled(self, _evt=None) -> None:
        """Камера идёт за правым краем линии."""
        ctrl = getattr(self, "ctrl", None)
        if ctrl is None:
            return
        ctrl.model.follow = self.chk_follow.GetValue()
        self._log("INFO", "Слежение за графиком: "
                  + ("вкл" if ctrl.model.follow else "выкл"))

    # --------------------------------------------------------------- речь
    def _on_speak(self, _evt=None) -> None:
        """Кнопка и Enter: фраза уходит в очередь, окно не замирает."""
        self.speech.say(self.edit_tts.GetValue())
        self._drain_tts()

    def _on_tts_engine(self, evt) -> None:
        """Способ синтеза: переключение на лету, следующая фраза — новым."""
        name = tts_engine.engine_for_label(self.cmb_tts_engine.GetValue())
        self.speech.set_engine(name)
        self._drain_tts()

    def _on_tts_play(self, evt) -> None:
        """Путь вывода готового файла: winsound, MCI или SoundPlayer."""
        name = tts_engine.playback_for_label(self.cmb_tts_play.GetValue())
        self.speech.set_playback(name)
        self._drain_tts()

    def _on_tts_events(self, evt) -> None:
        self._log("INFO", theme.TTS_EVENTS_ON if evt.IsChecked() else theme.TTS_EVENTS_OFF)

    def _on_tts_voice(self, evt) -> None:
        """Галочка «искажение по речи»: включить/выключить контур фразы."""
        on = evt.IsChecked()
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
        if envelope is None or not self.chk_tts_voice.IsChecked():
            return
        self.ctrl.set_voice_envelope(envelope)   # контур → шум → кадр

    def _speak_event(self, phrase: str) -> None:
        """Озвучка события — только если флажок включён."""
        if not self.chk_tts_events.IsChecked():
            return
        self.speech.say(phrase)
        self._drain_tts()

    def _drain_tts(self) -> None:
        """События движка в журнал + строка состояния. Только GUI-поток."""
        if getattr(self, "_closing", False):
            return
        for level, message in self.speech.pop_events():
            self._log(level, message)
        self._apply_voice()
        self._set("tts", theme.TTS_SPEAKING if self.speech.is_speaking
                  else tts_engine.status_text(self.speech.engine))

    def _on_pause(self, _evt=None) -> None:
        """Пауза: перестаём дописывать точки, вид остаётся доступным."""
        self._paused = not getattr(self, "_paused", False)
        if self._paused:
            self._timer_stress.Stop()
        elif self._stress_on:
            self._timer_stress.Start(self.opts.stress_interval_ms)
        self.btn_pause.SetLabel("Продолжить" if self._paused else "Пауза")
        self._log("INFO", "Пауза: поток точек остановлен" if self._paused
                  else "Продолжаем: новые точки пошли")
        if self._paused:
            self._speak_event(tts_engine.diff_phrase(getattr(self, "_last_payload", None)))

    def _on_speed_changed(self, event) -> None:
        """Меняет период кадров без перезапуска окна."""
        try:
            ms = max(30, int(self.cmb_speed.GetValue().split()[0]))
        except ValueError:
            return
        self.opts.stress_interval_ms = ms
        if self._timer_stress.IsRunning():
            self._timer_stress.Start(ms)
        self._log("INFO", f"Скорость появления точек: {ms} мс")

    def _on_distortion_changed(self, _evt=None) -> None:
        """Искажение в процентах: новые точки шумные, старые не переписаны."""
        try:
            percent = float(self.cmb_distortion.GetValue().replace("%", "").strip())
        except ValueError:
            return
        self.ctrl.set_distortion(percent)
        self._log("INFO", f"Искажение сигнала: {percent:.0f}% · история не переписана")

    def _on_live_browser(self, _evt=None) -> None:
        """Живой график в браузере: страница обновляется сама."""
        if getattr(self, "_live", None) is None:
            self._live = chart_live.LiveChart(title=theme.title_for(self.opts.toolkit))
        self._live.interval_ms = max(100, int(self.opts.stress_interval_ms))
        url = self._live.start()
        self._live.update(self.ctrl.model.payload())
        self._live.open()
        self._log("OK", f"Живой график в браузере: {url} — обновляется сам")

    def _on_stress_toggled(self, _evt) -> None:
        self._stress_on = self.chk_stress.GetValue()
        if self._stress_on and getattr(self, "_paused", False):
            return          # на паузе чекбокс не должен возобновлять поток
        if self._stress_on:
            self._timer_stress.Start(self.opts.stress_interval_ms)
            self._log("INFO", f"Стресс-тест включён: кадр каждые "
                              f"{self.opts.stress_interval_ms} мс")
        else:
            self._timer_stress.Stop()
            self._log("INFO", "Стресс-тест выключен")

    def _on_view_changed(self, _evt=None) -> None:
        """Селектор «Вид»: переключение раскладки без перезапуска окна."""
        mode = chart_grid.mode_for_label(self.cmb_view.GetValue())
        self.grid.set_mode(mode)
        self._log("INFO", f"Вид: {chart_grid.MODE_HINTS[mode]}")
        self._redraw()

    def _on_view_mode(self, mode: str) -> None:
        """Клик по графику: синхронизирует селектор и перерисовывает кадр.

        ``set_mode`` идемпотентен, поэтому повторный вызов безопасен и
        состояние сетки совпадает с подписью в любом случае.
        """
        self.grid.set_mode(mode)
        self.cmb_view.SetSelection(chart_grid.MODE_CHOICES.index(mode))
        self._log("INFO", f"Вид: {chart_grid.MODE_HINTS[mode]}")
        self._redraw()

    def _redraw(self) -> None:
        """Перерисовать последний кадр в новом виде (данные не трогаются)."""
        payload = getattr(self, "_last_payload", None)
        if payload is None and getattr(self, "ctrl", None) is not None:
            payload = self.ctrl.model.payload()
        if payload is not None:
            self._render(payload)

    def _on_report(self, _evt) -> None:
        self.ctrl.build_report()
        self._on_report_ready(self.ctrl.report_text, self.ctrl.paths.get("report", ""))

    def _on_open_logs(self, _evt) -> None:
        path = os.path.abspath(self.ctrl.log.dir)
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception:  # noqa: BLE001
            self._log("WARN", f"Не удалось открыть каталог: {path}")

    # =========================================================== отрисовка
    def _render(self, payload: ViewPayload) -> None:
        try:
            t0 = time.perf_counter()
            self._last_payload = payload

            # Кадр уходит во все графики текущего вида: пределы, заголовки,
            # клиппинг и численная проверка — внутри chart_grid.
            self._sync_scrollbars()
            violations = self.grid.render(payload)
            self.lbl_hint.SetLabel(f"{self.grid.summary()} · {theme.HINT_CLIP}")

            self.canvas.draw()
            ms = (time.perf_counter() - t0) * 1000.0

            self.ctrl.record_render(ms, payload.points_visible, violations)
            size = self.canvas.GetClientSize()
            self.ctrl.opts.extra["canvas_px"] = f"{size.width}×{size.height}"
            if getattr(self, "_live", None) is not None and self._live.running:
                self._live.update(payload)
            self.lbl_head.SetLabel(
                f"{payload.kind} · {payload.points_total} точек · зум {payload.zoom_label} "
                f"· в кадре {payload.points_visible} · {payload.distortion_label} "
                f"· {ms:.1f} мс"
            )
            self.lbl_zoom.SetLabel(
                f"Масштаб {payload.zoom_label} · окно {payload.points_visible} из "
                f"{payload.points_total} точек"
            )
            self._set("renders", str(self.ctrl.diag.renders))
            self._set("render_ms", f"{ms:.1f} мс")
            self._set("clip", str(self.ctrl.diag.clip_violations))
        except Exception:  # noqa: BLE001
            self.ctrl.diag.error("Ошибка отрисовки кадра")
            self._log("ERROR", traceback.format_exc(limit=3))

    # ============================================================== память
    def _on_memory(self, m: dict) -> None:
        self._set("rss", f"{m['rss_mb']:.1f} МБ")
        self._set("delta", f"{m['rss_delta_mb']:+.1f} МБ")
        self._set("slope", f"{m['slope_mb_h']:+.2f} МБ/ч")
        self._set("threads", str(m["threads"]))
        self._set("ram", f"{m['sys_used_pct']:.1f}% · {m['sys_avail_gb']:.2f} ГБ")
        self._drain_tts()
        self.gauge.SetValue(int(m["sys_used_pct"]))
        self._set("uptime", theme.fmt_uptime(m["uptime"]))
        self._set("renders", str(m["renders"]))
        self._set("render_ms", f"{m['render_ms']:.1f} мс")
        # Раз в секунду (не на каждый кадр) — выравниваем панель под новый текст.
        self._side.Layout()

    def _set(self, key: str, text: str) -> None:
        widget = self._labels.get(key)
        if widget is not None and widget:
            widget.SetLabel(text)

    # ========================================================= диагностика
    def _on_event(self, level: str, message: str) -> None:
        self._log(level, message)

    def _on_report_ready(self, text: str, path: str) -> None:
        self._log("HEAD", "── ИТОГОВЫЙ ОТЧЁТ " + "─" * 24)
        for line in text.splitlines():
            self._log("INFO", line)
        if path:
            self._log("OK", f"Сохранено: {path}")

    def _log(self, level: str, message: str) -> None:
        color = wx.Colour(
            {"INFO": theme.MUTED, "OK": theme.OK, "WARN": theme.WARN,
             "ERROR": theme.ERR, "HEAD": theme.ACCENT}.get(level, theme.MUTED)
        )
        prefix = {"INFO": "·", "OK": "✓", "WARN": "!", "ERROR": "×", "HEAD": "»"}.get(level, "·")
        self.txt.SetDefaultStyle(wx.TextAttr(color))
        self.txt.AppendText(f"{prefix} {message}\n")
        # Обрезка журнала по символам: TextCtrl не умеет ограничивать строки.
        if self.txt.GetLastPosition() > LOG_MAX_CHARS:
            self.txt.Remove(0, self.txt.GetLastPosition() - int(LOG_MAX_CHARS * 0.7))

    # ============================================================== таймеры
    def _start_session(self) -> None:
        self.ctrl.start()
        self._set("screen", self._screen.label())
        self._timer_mem.Start(self.opts.sample_interval_ms)
        if self._stress_on:
            self._timer_stress.Start(self.opts.stress_interval_ms)
        if self.opts.duration_s > 0:
            self._log("INFO", f"Автостоп через {self.opts.duration_s:.0f} с")
            self._call_later = wx.CallLater(int(self.opts.duration_s * 1000), self.Close)

    def _tick_memory(self, _evt=None) -> None:
        if not self._closing:
            self.ctrl.tick()

    def _tick_stress(self, _evt=None) -> None:
        if getattr(self, "_paused", False):
            return
        if not self._closing:
            self.ctrl.stress_tick()

    # ============================================================== закрытие
    def _on_close(self, _evt) -> None:
        if self._closing:
            return
        self._closing = True

        self._timer_mem.Stop()
        self._timer_stress.Stop()
        if self._call_later is not None:
            self._call_later.Stop()
            self._call_later = None

        try:
            text, paths = self.ctrl.finish()
            print("\n" + text)
            print(f"\nФайлы: {paths}")
        except Exception:  # noqa: BLE001
            print(traceback.format_exc())

        self.speech.close()
        self.ctrl.shutdown()
        if getattr(self, "_live", None) is not None:
            self._live.stop()
        try:
            self.fig.clear()
        except Exception:  # noqa: BLE001
            pass
        self.Destroy()


# ===================================================================== CLI
def make_options(args) -> SessionOptions:
    return SessionOptions(
        toolkit="wxPython",
        canvas_name="FigureCanvasWxAgg",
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
    ui_dpi.enable_awareness()      # до wx.App: иначе Windows зафиксирует режим
    args = build_parser("Matplotlib GUI Compare — wxPython + WXAgg").parse_args(argv)
    logging_setup.setup(args.log_dir, level=args.log_level)
    app = wx.App(False)
    frame = WxCompareFrame(make_options(args))
    frame.Show()
    app.MainLoop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
