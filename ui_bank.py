# ═══ ui_bank.py ══════════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : окно «бюджет голосового банка» — столбики МБ по вариантам
# ЗАВИСИТ ОТ : chart_bank, theme, ui_dpi, logging_setup, matplotlib
# ИСПОЛЬЗУЮТ  : run.py (--bank), ui_launcher (кнопка)
# ──────────────────────────────────────────────────────────────────────
"""Отдельное окно с графиком бюджета банка.

Почему отдельное окно, а не ещё один вид в трёх главных: главные окна
сравнивают GUI-библиотеки на одинаковом потоке данных, и подмешивать туда
данные другой задачи значит ломать «при прочих равных». Здесь задача другая —
показать, какой вариант голосового банка влезает в 1 МБ, — поэтому и окно своё,
хотя canvas, тема и оформление те же.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

import chart_bank
import logging_setup
import theme
import ui_dpi

LOG = logging_setup.logger


class BankWindow(tk.Tk):
    """График «вариант банка → МБ» с переключателем логарифмической шкалы."""

    def __init__(self) -> None:
        super().__init__()
        self._screen = ui_dpi.apply_tk(self)
        self.title(f"{theme.APP_TITLE} — бюджет голосового банка")
        self.configure(bg=theme.BG)
        self.geometry(
            f"{ui_dpi.scaled(1000, self._screen.scale)}"
            f"x{ui_dpi.scaled(640, self._screen.scale)}"
        )

        self.var_log = tk.BooleanVar(value=False)
        self.var_hint = tk.StringVar(value=chart_bank.summary())

        self._build_styles()
        self._build()
        self._render()
        LOG.info("Открыт график бюджета голосового банка")

    # --------------------------------------------------------------- стили
    def _build_styles(self) -> None:
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=theme.BG, foreground=theme.FG,
                     font=("Segoe UI", 9))
        st.configure("TFrame", background=theme.BG)
        st.configure("TLabel", background=theme.BG, foreground=theme.FG)
        st.configure("Head.TLabel", background=theme.BG, foreground=theme.FG,
                     font=("Segoe UI", 9, "bold"))
        st.configure("Hint.TLabel", background=theme.BG, foreground=theme.MUTED,
                     font=("Segoe UI", 8))
        st.configure("TCheckbutton", background=theme.BG, foreground=theme.FG)
        st.map("TCheckbutton", background=[("active", theme.BG)])

    # ------------------------------------------------------------ построение
    def _build(self) -> None:
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        head = ttk.Frame(self, style="TFrame")
        head.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        ttk.Label(head, text="Бюджет голосового банка", style="Head.TLabel").pack(side="left")
        ttk.Checkbutton(head, text="логарифмическая шкала",
                        variable=self.var_log,
                        command=self._render).pack(side="right")

        frame = tk.Frame(self, bg=theme.PLOT_BG, bd=0,
                         highlightthickness=1, highlightbackground=theme.BORDER,
                         highlightcolor=theme.BORDER)
        frame.grid(row=1, column=0, sticky="nsew", padx=14)
        self.fig = Figure(figsize=(9.0, 5.0), dpi=96 * self._screen.scale,
                          facecolor=theme.PLOT_BG)
        self.canvas = FigureCanvasTkAgg(self.fig, master=frame)
        widget = self.canvas.get_tk_widget()
        widget.configure(bg=theme.PLOT_BG, highlightthickness=0, bd=0)
        widget.pack(fill="both", expand=True)

        ttk.Label(self, textvariable=self.var_hint, style="Hint.TLabel").grid(
            row=2, column=0, sticky="w", padx=14, pady=(8, 2))
        ttk.Label(
            self,
            text="Размер = длительность аудио × битрейт ÷ 8. Набор: навигатор, "
                 "автодиагностика, ответы GSM; 310 фраз по 2 с. "
                 "Всё выше красной линии в 1 МБ внутреннего Flash не влезает.",
            style="Hint.TLabel",
        ).grid(row=3, column=0, sticky="w", padx=14, pady=(0, 12))

    # -------------------------------------------------------------- отрисовка
    def _render(self) -> None:
        chart_bank.draw(self.fig, log_scale=bool(self.var_log.get()))
        self.var_hint.set(chart_bank.summary())
        self.canvas.draw_idle()


def main(argv: list[str] | None = None) -> int:
    logging_setup.setup("logs", level="INFO")
    BankWindow().mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
