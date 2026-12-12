# ═══ ui_qt.py ════════════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : окно №2 — PyQt6 + FigureCanvasQTAgg
# ЗАВИСИТ ОТ : session_controller, chart_render, cli_options, theme
# ИСПОЛЬЗУЮТ  : запускается как python -m ui_qt
# ──────────────────────────────────────────────────────────────────────
"""Приложение №2 — PyQt6 + ``matplotlib.backends.backend_qtagg``.

Особенности реализации
----------------------
* **Нативные сигналы Qt.** Кнопки используют ``clicked.connect(slot)``,
  слоты помечены ``@pyqtSlot``. Шина контроллера (наш ``Signal``)
  транслируется в ``pyqtSignal`` через объект-мост :class:`Bridge`,
  поэтому GUI-поток и логика остаются развязанными.
* **Жёсткая рамка.** Canvas лежит в ``QFrame#plotFrame`` с layout-полями
  2 px; Qt физически не позволяет ребёнку выйти за родителя
  (``WA_ClipsChildren`` включён по умолчанию).
* **Без утечек.** Один ``Line2D`` + ``set_data``; таймеры —
  ``QTimer`` с родителем (умирают вместе с окном); ``QPlainTextEdit``
  с ``setMaximumBlockCount`` (журнал не растёт).
"""

from __future__ import annotations

import html
import os
import sys
import time
import traceback
from typing import TypeVar

import matplotlib

matplotlib.use("QtAgg", force=True)

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg  # noqa: E402
from matplotlib.figure import Figure                             # noqa: E402

from PyQt6.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot  # noqa: E402
from PyQt6.QtGui import QDesktopServices, QFont                          # noqa: E402
from PyQt6.QtWidgets import (                                            # noqa: E402
    QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QMainWindow, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QScrollBar, QSizePolicy, QVBoxLayout, QWidget,
)

import logging_setup
import theme                                                 # noqa: E402
from cli_options import build_parser                                      # noqa: E402
from chart_data import DISTORTION_CHOICES, GRAPH_TYPES, describe        # noqa: E402
from chart_model import ViewPayload                                     # noqa: E402
from session_controller import SessionController, SessionOptions              # noqa: E402
import chart_grid                                                       # noqa: E402
import chart_live                                                       # noqa: E402
import ui_dpi                                                           # noqa: E402
from chart_render import configure_matplotlib                    # noqa: E402


QSS = f"""
QMainWindow, #root, #side, #left {{ background: {theme.BG}; }}
QFrame#card {{ background: {theme.PANEL_ALT}; border: 1px solid #262b35; border-radius: 4px; }}
QFrame#plotFrame {{ background: {theme.PLOT_BG}; border: 1px solid {theme.BORDER}; }}
QLabel {{ color: {theme.FG}; background: transparent; }}
QLabel#section {{ color: {theme.ACCENT}; font-size: 8pt; font-weight: bold; }}
QLabel#muted {{ color: {theme.MUTED}; font-size: 8pt; }}
QLabel#value {{ color: {theme.FG}; font-family: Consolas; font-size: 10pt; font-weight: bold; }}
QLabel#hint {{ color: {theme.MUTED}; font-size: 7.5pt; }}
QPushButton {{
    background: {theme.PANEL_ALT}; color: {theme.FG};
    border: 1px solid {theme.BORDER}; border-radius: 4px; padding: 6px 8px;
}}
QPushButton:hover {{ background: #2b3242; }}
QPushButton#accent {{
    background: {theme.ACCENT}; color: #08111c; font-weight: bold;
    border: none; padding: 7px;
}}
QPushButton#accent:hover {{ background: #74bcff; }}
QComboBox {{
    background: {theme.PANEL_ALT}; color: {theme.FG};
    border: 1px solid {theme.BORDER}; border-radius: 4px; padding: 4px 6px;
}}
QComboBox QAbstractItemView {{ background: {theme.PANEL_ALT}; color: {theme.FG};
    selection-background-color: #2f6fb3; }}
QProgressBar {{ background: {theme.PANEL_ALT}; border: none; border-radius: 3px; }}
QProgressBar::chunk {{ background: {theme.ACCENT}; border-radius: 3px; }}
QCheckBox {{ color: {theme.FG}; font-size: 8.5pt; }}
QCheckBox::indicator {{
    width: 14px; height: 14px; border: 1px solid #3a4250; border-radius: 3px;
    background: {theme.PANEL_ALT};
}}
QCheckBox::indicator:hover {{ border-color: {theme.ACCENT}; }}
QCheckBox::indicator:checked {{ background: {theme.ACCENT}; border-color: {theme.ACCENT}; }}
QPlainTextEdit {{
    background: {theme.PLOT_BG}; color: {theme.MUTED};
    border: 1px solid {theme.BORDER}; font-family: Consolas; font-size: 8pt;
}}
QScrollBar:vertical {{ background: {theme.PLOT_BG}; width: 10px; }}
QScrollBar::handle:vertical {{ background: {theme.BORDER}; border-radius: 4px; }}
"""


_W = TypeVar("_W", bound=QWidget)


def _named(widget: _W, name: str) -> _W:
    """Задаёт objectName (селектор QSS).

    PyQt позволяет ``QWidget(objectName="x")`` в рантайме, но в стабах Qt
    такого параметра нет — поэтому выставляем имя явно.
    """
    widget.setObjectName(name)
    return widget


class Bridge(QObject):
    """Мост «наш Signal» → «нативный pyqtSignal».

    Все четыре канала объявлены как ``pyqtSignal``: Qt гарантирует доставку
    в поток владельца, а мы получаем типобезопасные слоты.
    """

    # arguments=() указан явно: в стабах PyQt6 у pyqtSignal этот параметр
    # объявлен обязательным, хотя в рантайме он необязателен.
    render = pyqtSignal(object, arguments=())        # ViewPayload
    memory = pyqtSignal(dict, arguments=())
    diag_event = pyqtSignal(str, str, arguments=())  # level, message
    report = pyqtSignal(str, str, arguments=())      # text, path


class ZoomCanvas(FigureCanvasQTAgg):
    """Canvas с зумом колесом мыши (без встроенного toolbar-пана)."""

    def __init__(self, figure: Figure, on_wheel) -> None:
        super().__init__(figure)
        self._on_wheel = on_wheel
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(420, 280)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def wheelEvent(self, event) -> None:  # noqa: N802 — API Qt
        delta = event.angleDelta().y()
        if delta:
            self._on_wheel(1 if delta > 0 else -1)
        event.accept()


class QtCompareWindow(QMainWindow):
    """Главное окно PyQt6-варианта."""

    def __init__(self, opts: SessionOptions) -> None:
        super().__init__()
        configure_matplotlib()
        self.opts = opts
        self.ctrl = SessionController(opts)
        self.bridge = Bridge()

        self._closing = False
        self._stress_on = bool(opts.auto_stress)
        self._labels: dict[str, QLabel] = {}

        self.setWindowTitle(theme.title_for(opts.toolkit))
        # Qt 6 сам масштабирует под devicePixelRatio; здесь только читаем
        # реальный DPI монитора, чтобы показать его и не мельчить на 4K.
        self._screen = ui_dpi.screen_info()
        self.resize(ui_dpi.scaled(1280, self._screen.scale),
                    ui_dpi.scaled(780, self._screen.scale))
        self.setMinimumSize(ui_dpi.scaled(1080, self._screen.scale),
                            ui_dpi.scaled(660, self._screen.scale))
        self.setStyleSheet(QSS)

        self._build_ui()
        self._connect()

        self._timer_mem = QTimer(self)
        self._timer_mem.setInterval(opts.sample_interval_ms)
        self._timer_mem.timeout.connect(self._tick_memory)

        self._timer_stress = QTimer(self)
        self._timer_stress.setInterval(opts.stress_interval_ms)
        self._timer_stress.timeout.connect(self._tick_stress)

        QTimer.singleShot(60, self._start_session)

    # =================================================================== UI
    def _build_ui(self) -> None:
        root = _named(QWidget(), "root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)

        outer.addWidget(self._build_plot_area(), 1)
        # Панель в прокручиваемой области: на низком окне ничего не обрежется.
        side_scroll = QScrollArea()
        side_scroll.setWidget(self._build_side_panel())
        side_scroll.setWidgetResizable(True)
        side_scroll.setFrameShape(QFrame.Shape.NoFrame)
        side_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side_scroll.setFixedWidth(396)
        outer.addWidget(side_scroll, 0)

    def _build_plot_area(self) -> QWidget:
        left = _named(QWidget(), "left")
        lay = QVBoxLayout(left)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.lbl_head = _named(QLabel("ожидание первого кадра…"), "head")
        f = QFont("Segoe UI", 9)
        f.setBold(True)
        self.lbl_head.setFont(f)
        lay.addWidget(self.lbl_head)

        frame = _named(QFrame(), "plotFrame")
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        # Раскладка создаётся ниже (QGridLayout), чтобы влезли полосы прокрутки.

        self.fig = Figure(figsize=(8.4, 5.2), dpi=100, facecolor=theme.PLOT_BG)
        # Три графика и режим «один график + разница» — общий модуль chart_grid,
        # поэтому раскладка и цвета совпадают с Tk- и wx-вариантами.
        self.grid = chart_grid.ChartGrid(self.fig)

        self.canvas = ZoomCanvas(self.fig, self._wheel_zoom)
        # Клик по графику открывает сравнение, повторный — возвращает сетку.
        self.grid.connect(self.canvas, self._on_view_mode, self._on_grid_scroll)
        # Сетка вместо вертикального слоя: canvas + две полосы прокрутки.
        grid = QGridLayout(frame)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(0)
        grid.addWidget(self.canvas, 0, 0)

        self.hbar = QScrollBar(Qt.Orientation.Horizontal, frame)
        self.hbar.setRange(0, 1000)
        self.hbar.valueChanged.connect(lambda v: self._scroll_to("x", v / 1000.0))
        grid.addWidget(self.hbar, 1, 0)

        self.vbar = QScrollBar(Qt.Orientation.Vertical, frame)
        self.vbar.setRange(0, 1000)
        self.vbar.valueChanged.connect(lambda v: self._scroll_to("y", v / 1000.0))
        grid.addWidget(self.vbar, 0, 1)
        grid.setRowStretch(0, 1)
        grid.setColumnStretch(0, 1)
        lay.addWidget(frame, 1)

        # Подпись под графиком: вид, Δ RMS и напоминание про клиппинг.
        self.lbl_hint = _named(QLabel(theme.HINT_CLIP), "hint")
        lay.addWidget(self.lbl_hint)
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
            self.chk_follow.setChecked(ctrl.model.follow)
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
            self.hbar.setPageStep(max(1, int((hi - lo) * 1000)))
            self.hbar.setValue(int(lo * 1000))
            lo, hi = ctrl.model.view_frac("y")
            self.vbar.setPageStep(max(1, int((hi - lo) * 1000)))
            self.vbar.setValue(int(lo * 1000))
            self.grid.sync_x(*ctrl.model.view_frac("x"))
            if hasattr(self, "chk_follow"):
                self.chk_follow.setChecked(ctrl.model.follow)
        finally:
            self._syncing = False

    def _build_side_panel(self) -> QWidget:
        side = _named(QWidget(), "side")
        side.setFixedWidth(380)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # --- управление: всё, что влияет на картинку, в одной карточке ----
        body, grid = self._card(lay, theme.SEC_GRAPH)
        self.combo = QComboBox()
        self.combo.addItems(list(GRAPH_TYPES))
        self.combo.currentTextChanged.connect(self._on_kind_changed)
        grid.addWidget(self.combo, 0, 0, 1, 2)

        self.lbl_kind_hint = _named(QLabel(describe(GRAPH_TYPES[0])), "hint")
        grid.addWidget(self.lbl_kind_hint, 1, 0, 1, 2)

        # Вид: три графика сразу или один крупный с полосой разницы.
        grid.addWidget(QLabel("Вид"), 2, 0)
        self.cmb_view = QComboBox()
        self.cmb_view.addItems([chart_grid.label_for(m) for m in chart_grid.MODE_CHOICES])
        self.cmb_view.currentTextChanged.connect(self._on_view_changed)
        grid.addWidget(self.cmb_view, 2, 1)

        grid.addWidget(QLabel("Скорость"), 3, 0)
        self.cmb_speed = QComboBox()
        self.cmb_speed.addItems(["60 мс", "100 мс", "200 мс", "350 мс", "500 мс", "1000 мс"])
        self.cmb_speed.setCurrentText(f"{self.opts.stress_interval_ms} мс")
        self.cmb_speed.currentTextChanged.connect(self._on_speed_changed)
        grid.addWidget(self.cmb_speed, 3, 1)

        grid.addWidget(QLabel("Искажение"), 4, 0)
        self.cmb_distortion = QComboBox()
        self.cmb_distortion.addItems([f"{p}%" for p in DISTORTION_CHOICES])
        self.cmb_distortion.setCurrentText(f"{self.opts.distortion:.0f}%")
        self.cmb_distortion.currentTextChanged.connect(self._on_distortion_changed)
        grid.addWidget(self.cmb_distortion, 4, 1)

        self.chk_follow = QCheckBox("Следить за графиком")
        self.chk_follow.setChecked(True)
        self.chk_follow.toggled.connect(self._on_follow_toggled)
        grid.addWidget(self.chk_follow, 5, 0, 1, 2)

        self.btn_pause = QPushButton("Пауза")
        self.btn_pause.clicked.connect(self._on_pause_clicked)
        grid.addWidget(self.btn_pause, 6, 0, 1, 2)

        self.chk = QCheckBox(theme.CHK_STRESS)
        self.chk.setChecked(self._stress_on)
        self.chk.toggled.connect(self._on_stress_toggled)
        grid.addWidget(self.chk, 7, 0, 1, 2)

        btn_show = _named(QPushButton(theme.BTN_SHOW), "accent")
        btn_show.clicked.connect(self._on_show_clicked)
        grid.addWidget(btn_show, 8, 0, 1, 2)

        btn_live = QPushButton(theme.BTN_LIVE)
        btn_live.clicked.connect(self._on_live_browser)
        grid.addWidget(btn_live, 9, 0, 1, 2)
        grid.setColumnStretch(1, 1)

        # --- масштаб -----------------------------------------------------
        body, grid = self._card(lay, theme.SEC_ZOOM)
        btn_in = QPushButton(theme.BTN_ZOOM_IN)
        btn_out = QPushButton(theme.BTN_ZOOM_OUT)
        btn_reset = QPushButton(theme.BTN_RESET)
        btn_in.clicked.connect(self._on_zoom_in)
        btn_out.clicked.connect(self._on_zoom_out)
        btn_reset.clicked.connect(self._on_reset_zoom)
        grid.addWidget(btn_in, 0, 0)
        grid.addWidget(btn_out, 0, 1)
        grid.addWidget(btn_reset, 0, 2)
        for col in range(3):
            grid.setColumnStretch(col, 1)
        self.lbl_zoom = _named(QLabel("Масштаб 1× · весь ряд"), "hint")
        grid.addWidget(self.lbl_zoom, 1, 0, 1, 3)

        # --- телеметрия --------------------------------------------------
        body, grid = self._card(lay, theme.SEC_MEM)
        self._row(grid, 0, "RSS процесса", "rss")
        self._row(grid, 1, "Δ с начала", "delta")
        self._row(grid, 2, "Тренд", "slope")
        self._row(grid, 3, "Потоков", "threads")

        body, grid = self._card(lay, theme.SEC_RAM)
        self._row(grid, 0, "Занято / свободно", "ram")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        grid.addWidget(self.bar, 1, 0, 1, 2)

        body, grid = self._card(lay, theme.SEC_SESSION)
        self._row(grid, 0, "Время работы", "uptime")
        self._row(grid, 1, "Перерисовок", "renders")
        self._row(grid, 2, "Последний кадр", "render_ms")
        self._row(grid, 3, "Нарушений клипа", "clip")
        self._row(grid, 4, "Экран", "screen")

        # --- действия: две кнопки в один ряд -----------------------------
        actions = QHBoxLayout()
        actions.setSpacing(8)
        btn_report = QPushButton(theme.BTN_REPORT)
        btn_report.clicked.connect(self._on_report_clicked)
        actions.addWidget(btn_report)
        btn_logs = QPushButton(theme.BTN_LOGS)
        btn_logs.clicked.connect(self._open_logs)
        actions.addWidget(btn_logs)
        lay.addLayout(actions)

        # --- журнал ------------------------------------------------------
        lay.addWidget(_named(QLabel(theme.SEC_DIAG), "section"))
        self.txt = QPlainTextEdit()
        self.txt.setReadOnly(True)
        self.txt.setMaximumBlockCount(600)   # жёсткий предел журнала
        lay.addWidget(self.txt, 1)
        return side

    def _card(self, parent_layout: QVBoxLayout, title: str):
        """Карточка-секция + сетка для «подпись/значение»."""
        block = QWidget()
        v = QVBoxLayout(block)
        v.setContentsMargins(0, 0, 0, 8)
        v.setSpacing(3)
        v.addWidget(_named(QLabel(title), "section"))

        body = _named(QFrame(), "card")
        grid = QGridLayout(body)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        grid.setColumnStretch(0, 1)
        v.addWidget(body)
        parent_layout.addWidget(block)
        return body, grid

    def _row(self, grid: QGridLayout, row: int, label: str, key: str) -> None:
        grid.addWidget(_named(QLabel(label), "muted"), row, 0)
        value = _named(QLabel("—"), "value")
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(value, row, 1)
        self._labels[key] = value

    # ============================================================= сигналы
    def _connect(self) -> None:
        # наш Signal → нативный сигнал Qt → слоты
        self.ctrl.render_request.connect(self.bridge.render.emit)
        self.ctrl.memory_update.connect(self.bridge.memory.emit)
        self.ctrl.diag.event_signal.connect(self.bridge.diag_event.emit)
        self.ctrl.report_ready.connect(
            lambda text, paths: self.bridge.report.emit(text, paths.get("report", ""))
        )
        self.bridge.render.connect(self._render)
        self.bridge.memory.connect(self._on_memory)
        self.bridge.diag_event.connect(self._on_event)
        self.bridge.report.connect(self._on_report_ready)

    @pyqtSlot()
    def _on_show_clicked(self) -> None:
        self.ctrl.show_graph(self.combo.currentText())

    @pyqtSlot()
    def _on_zoom_in(self) -> None:
        self.ctrl.zoom_in()

    @pyqtSlot()
    def _on_zoom_out(self) -> None:
        self.ctrl.zoom_out()

    @pyqtSlot()
    def _on_reset_zoom(self) -> None:
        self.ctrl.reset_zoom()

    @pyqtSlot(str)
    def _on_kind_changed(self, kind: str) -> None:
        self.lbl_kind_hint.setText(describe(kind))
        self.ctrl.show_graph(kind)

    def _wheel_zoom(self, direction: int) -> None:
        if direction > 0:
            self._on_zoom_in()
        else:
            self._on_zoom_out()

    @pyqtSlot(bool)
    def _on_follow_toggled(self, enabled: bool) -> None:
        """Камера идёт за правым краем линии."""
        ctrl = getattr(self, "ctrl", None)
        if ctrl is None:
            return
        ctrl.model.follow = enabled
        self._log("INFO", "Слежение за графиком: " + ("вкл" if enabled else "выкл"))

    @pyqtSlot()
    def _on_pause_clicked(self) -> None:
        """Пауза: перестаём дописывать точки, вид остаётся доступным."""
        self._paused = not getattr(self, "_paused", False)
        if self._paused:
            self._timer_stress.stop()
        elif self._stress_on:
            self._timer_stress.start(self.opts.stress_interval_ms)
        self.btn_pause.setText("Продолжить" if self._paused else "Пауза")
        self._log("INFO", "Пауза: поток точек остановлен" if self._paused
                  else "Продолжаем: новые точки пошли")

    def _on_speed_changed(self, text: str) -> None:
        """Меняет период кадров без перезапуска окна."""
        try:
            ms = max(30, int(text.split()[0]))
        except ValueError:
            return
        self.opts.stress_interval_ms = ms
        self._timer_stress.setInterval(ms)
        self._log("INFO", f"Скорость появления точек: {ms} мс")

    def _on_distortion_changed(self, text: str) -> None:
        """Искажение в процентах: применяется к новым точкам, историю не трогает."""
        try:
            percent = float(text.replace("%", "").strip())
        except ValueError:
            return
        self.ctrl.set_distortion(percent)
        self._log("INFO", f"Искажение сигнала: {percent:.0f}% · история не переписана")

    @pyqtSlot(str)
    def _on_view_changed(self, text: str) -> None:
        """Селектор «Вид»: переключение раскладки без перезапуска окна."""
        mode = chart_grid.mode_for_label(text)
        self.grid.set_mode(mode)
        self._log("INFO", f"Вид: {chart_grid.MODE_HINTS[mode]}")
        self._redraw()

    def _on_view_mode(self, mode: str) -> None:
        """Клик по графику: синхронизирует селектор и перерисовывает кадр.

        ``set_mode`` идемпотентен, поэтому повторный вызов безопасен и
        состояние сетки совпадает с подписью в любом случае.
        """
        self.grid.set_mode(mode)
        self.cmb_view.blockSignals(True)
        self.cmb_view.setCurrentText(chart_grid.label_for(mode))
        self.cmb_view.blockSignals(False)
        self._log("INFO", f"Вид: {chart_grid.MODE_HINTS[mode]}")
        self._redraw()

    def _redraw(self) -> None:
        """Перерисовать последний кадр в новом виде (данные не трогаются)."""
        payload = getattr(self, "_last_payload", None)
        if payload is None and getattr(self, "ctrl", None) is not None:
            payload = self.ctrl.model.payload()
        if payload is not None:
            self._render(payload)

    def _on_live_browser(self) -> None:
        """Живой график в браузере: страница открывается один раз."""
        if getattr(self, "_live", None) is None:
            self._live = chart_live.LiveChart(title=theme.title_for(self.opts.toolkit))
        self._live.interval_ms = max(100, int(self.opts.stress_interval_ms))
        url = self._live.start()
        self._live.update(self.ctrl.model.payload())
        self._live.open()
        self._log("OK", f"Живой график в браузере: {url} — обновляется сам")

    def _on_stress_toggled(self, enabled: bool) -> None:
        self._stress_on = enabled
        if enabled and getattr(self, "_paused", False):
            return          # на паузе чекбокс не должен возобновлять поток
        if enabled:
            self._timer_stress.start()
            self._log("INFO", f"Стресс-тест включён: кадр каждые "
                              f"{self.opts.stress_interval_ms} мс")
        else:
            self._timer_stress.stop()
            self._log("INFO", "Стресс-тест выключен")

    @pyqtSlot()
    def _on_report_clicked(self) -> None:
        self.ctrl.build_report()
        self._on_report_ready(self.ctrl.report_text, self.ctrl.paths.get("report", ""))

    @pyqtSlot()
    def _open_logs(self) -> None:
        path = os.path.abspath(self.ctrl.log.dir)
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # =========================================================== отрисовка
    @pyqtSlot(object)
    def _render(self, payload: ViewPayload) -> None:
        try:
            t0 = time.perf_counter()
            self._last_payload = payload

            # Кадр уходит во все графики текущего вида: пределы, заголовки,
            # клиппинг и численная проверка — внутри chart_grid.
            self._sync_scrollbars()
            violations = self.grid.render(payload)
            self.lbl_hint.setText(f"{self.grid.summary()} · {theme.HINT_CLIP}")

            self.canvas.draw()
            ms = (time.perf_counter() - t0) * 1000.0

            self.ctrl.record_render(ms, payload.points_visible, violations)
            dpr = self.canvas.devicePixelRatioF()
            self.ctrl.opts.extra["canvas_px"] = (
                f"{int(self.canvas.width() * dpr)}×{int(self.canvas.height() * dpr)}"
            )
            if getattr(self, "_live", None) is not None and self._live.running:
                self._live.update(payload)
            self.lbl_head.setText(
                f"{payload.kind} · {payload.points_total} точек · зум {payload.zoom_label} "
                f"· в кадре {payload.points_visible} · {payload.distortion_label} "
                f"· {ms:.1f} мс"
            )
            self.lbl_zoom.setText(
                f"Масштаб {payload.zoom_label} · окно {payload.points_visible} из "
                f"{payload.points_total} точек"
            )
            self._labels["renders"].setText(str(self.ctrl.diag.renders))
            self._labels["render_ms"].setText(f"{ms:.1f} мс")
            self._labels["clip"].setText(str(self.ctrl.diag.clip_violations))
        except Exception:  # noqa: BLE001
            self.ctrl.diag.error("Ошибка отрисовки кадра")
            self._log("ERROR", traceback.format_exc(limit=3))

    # ============================================================== память
    @pyqtSlot(dict)
    def _on_memory(self, m: dict) -> None:
        self._labels["rss"].setText(f"{m['rss_mb']:.1f} МБ")
        self._labels["delta"].setText(f"{m['rss_delta_mb']:+.1f} МБ")
        self._labels["slope"].setText(f"{m['slope_mb_h']:+.2f} МБ/ч")
        self._labels["threads"].setText(str(m["threads"]))
        self._labels["ram"].setText(f"{m['sys_used_pct']:.1f} % · {m['sys_avail_gb']:.2f} ГБ своб.")
        self.bar.setValue(int(m["sys_used_pct"]))
        self._labels["uptime"].setText(theme.fmt_uptime(m["uptime"]))
        self._labels["renders"].setText(str(m["renders"]))
        self._labels["render_ms"].setText(f"{m['render_ms']:.1f} мс")

    # ========================================================= диагностика
    @pyqtSlot(str, str)
    def _on_event(self, level: str, message: str) -> None:
        self._log(level, message)

    @pyqtSlot(str, str)
    def _on_report_ready(self, text: str, path: str) -> None:
        self._log("HEAD", "── ИТОГОВЫЙ ОТЧЁТ " + "─" * 24)
        for line in text.splitlines():
            self._log("INFO", line)
        if path:
            self._log("OK", f"Сохранено: {path}")

    def _log(self, level: str, message: str) -> None:
        color = {"INFO": theme.MUTED, "OK": theme.OK, "WARN": theme.WARN,
                 "ERROR": theme.ERR, "HEAD": theme.ACCENT}.get(level, theme.MUTED)
        prefix = {"INFO": "·", "OK": "✓", "WARN": "!", "ERROR": "×", "HEAD": "»"}.get(level, "·")
        safe = html.escape(message).replace("\n", "<br>")
        bold = " font-weight:bold;" if level == "HEAD" else ""
        self.txt.appendHtml(
            f'<span style="color:{color};{bold}">{prefix} {safe}</span>'
        )

    # ============================================================== таймеры
    def _start_session(self) -> None:
        self.ctrl.start()
        self._labels["screen"].setText(self._screen.label())
        self._timer_mem.start()
        if self._stress_on:
            self._timer_stress.start()
        if self.opts.duration_s > 0:
            self._log("INFO", f"Автостоп через {self.opts.duration_s:.0f} с")
            QTimer.singleShot(int(self.opts.duration_s * 1000), self.close)

    @pyqtSlot()
    def _tick_memory(self) -> None:
        if not self._closing:
            self.ctrl.tick()

    @pyqtSlot()
    def _tick_stress(self) -> None:
        if getattr(self, "_paused", False):
            return
        if not self._closing:
            self.ctrl.stress_tick()

    # ============================================================== закрытие
    def closeEvent(self, event) -> None:  # noqa: N802 — API Qt
        if self._closing:
            event.accept()
            return
        self._closing = True

        self._timer_mem.stop()
        self._timer_stress.stop()

        try:
            text, paths = self.ctrl.finish()
            print("\n" + text)
            print(f"\nФайлы: {paths}")
        except Exception:  # noqa: BLE001
            print(traceback.format_exc())

        self.ctrl.shutdown()
        if getattr(self, "_live", None) is not None:
            self._live.stop()
        self.bridge.blockSignals(True)
        try:
            self.fig.clear()
        except Exception:  # noqa: BLE001
            pass
        event.accept()
        super().closeEvent(event)


# ===================================================================== CLI
def make_options(args) -> SessionOptions:
    return SessionOptions(
        toolkit="PyQt6",
        canvas_name="FigureCanvasQTAgg",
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
    args = build_parser("Matplotlib GUI Compare — PyQt6 + QtAgg").parse_args(argv)
    logging_setup.setup(args.log_dir, level=args.log_level)

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Matplotlib GUI Compare — PyQt6")
    app.setFont(QFont("Segoe UI", 9))
    win = QtCompareWindow(make_options(args))
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
