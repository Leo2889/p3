# ═══ ui_tts.py ═══════════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : окно «голосовой банк» — фразы / слова / морфемы / дифоны в КБ
# ЗАВИСИТ ОТ : tts_budget, theme, ui_dpi, logging_setup
# ИСПОЛЬЗУЮТ  : run.py (--tts), ui_launcher (кнопка)
# ──────────────────────────────────────────────────────────────────────
"""Раздел про голосовой банк: сравнение вариантов по размеру Flash.

Зачем это в программе про графики: задача «сколько Flash съест речь»
считается той же арифметикой, что и всё остальное здесь — размер = время ×
битрейт, — и её удобно крутить полями, а не пересчитывать на бумаге. Меняете
число фраз или их длительность и сразу видите, где ломается бюджет.

Окно на Tkinter, как и осциллограф: раздел не про сравнение библиотек, ему
не нужен ни Qt, ни wx.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import logging_setup
import theme
import tts_budget
import ui_dpi

LOG = logging_setup.logger

#: Колонки таблицы: подпись и ширина в символах.
COLUMNS: tuple[tuple[str, str, int], ...] = (
    ("title", "Вариант", 30),
    ("units", "Единиц", 8),
    ("audio", "Аудио", 9),
    ("size", "Flash", 10),
    ("coverage", "Покрытие", 22),
    ("effort", "Разработка", 13),
)


class TtsWindow(tk.Tk):
    """Таблица «вариант → размер» с пересчётом по кнопке и по Enter."""

    def __init__(self) -> None:
        super().__init__()
        self._screen = ui_dpi.apply_tk(self)
        self.title(f"{theme.APP_TITLE} — голосовой банк (TTS)")
        self.configure(bg=theme.BG)
        self.geometry(
            f"{ui_dpi.scaled(980, self._screen.scale)}"
            f"x{ui_dpi.scaled(455, self._screen.scale)}"
        )

        self.var_phrases = tk.StringVar(value=str(tts_budget.DEFAULT_PHRASES))
        self.var_sec = tk.StringVar(value=f"{tts_budget.DEFAULT_PHRASE_SEC:.1f}")
        self.var_codec = tk.StringVar(value=tts_budget.MAIN_CODECS[1])
        self.var_head = tk.StringVar(value="")
        self.var_note = tk.StringVar(value="")

        self._build_styles()
        self._build()
        self._refresh()
        LOG.info("Открыт раздел «голосовой банк (TTS)»")

    # --------------------------------------------------------------- стили
    def _build_styles(self) -> None:
        """Те же цвета, что и в основных окнах: раздел не должен выглядеть чужим."""
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=theme.BG, foreground=theme.FG,
                     font=("Segoe UI", 9))
        st.configure("Bg.TFrame", background=theme.BG)
        st.configure("TFrame", background=theme.BG)
        st.configure("TLabel", background=theme.BG, foreground=theme.FG)
        st.configure("Head.TLabel", background=theme.BG, foreground=theme.FG,
                     font=("Segoe UI", 9, "bold"))
        st.configure("Hint.TLabel", background=theme.BG, foreground=theme.MUTED,
                     font=("Segoe UI", 8))
        st.configure("TButton", background=theme.PANEL_ALT, foreground=theme.FG,
                     borderwidth=0, padding=(8, 5))
        st.map("TButton", background=[("active", "#2b3242")])
        st.configure("Accent.TButton", background=theme.ACCENT, foreground="#08111c",
                     font=("Segoe UI", 9, "bold"), padding=(8, 6))
        st.map("Accent.TButton", background=[("active", "#74bcff")])
        for style in ("TCombobox", "TSpinbox"):
            st.configure(style, fieldbackground=theme.PANEL_ALT,
                         background=theme.PANEL_ALT, foreground=theme.FG,
                         arrowcolor=theme.FG, borderwidth=0, padding=(4, 3))
        st.map("TCombobox",
               fieldbackground=[("readonly", theme.PANEL_ALT)],
               foreground=[("readonly", theme.FG)],
               selectbackground=[("readonly", theme.PANEL_ALT)],
               selectforeground=[("readonly", theme.FG)])
        self.option_add("*TCombobox*Listbox.background", theme.PANEL_ALT)
        self.option_add("*TCombobox*Listbox.foreground", theme.FG)
        # Таблица: тёмный фон, светлый текст, тонкая рамка.
        st.configure("Tts.Treeview", background=theme.PLOT_BG, fieldbackground=theme.PLOT_BG,
                     foreground=theme.FG, borderwidth=0, rowheight=22)
        st.configure("Tts.Treeview.Heading", background=theme.PANEL_ALT,
                     foreground=theme.MUTED, font=("Segoe UI", 8, "bold"),
                     borderwidth=0, relief="flat")
        st.map("Tts.Treeview", background=[("selected", "#2f6fb3")],
               foreground=[("selected", theme.FG)])

    # ------------------------------------------------------------ построение
    def _build(self) -> None:
        self.grid_rowconfigure(3, weight=1)
        self.grid_columnconfigure(0, weight=1)

        head = ttk.Label(self, textvariable=self.var_head, style="Head.TLabel")
        head.grid(row=0, column=0, sticky="w", padx=14, pady=(12, 2))

        hint = ttk.Label(
            self,
            text="Размер = длительность × битрейт ÷ 8. Набор: GNSS-навигатор, "
                 "автодиагностика, ответы GSM-модема.",
            style="Hint.TLabel",
        )
        hint.grid(row=1, column=0, sticky="w", padx=14)

        controls = ttk.Frame(self, style="Bg.TFrame")
        controls.grid(row=2, column=0, sticky="w", padx=14, pady=(10, 8))

        ttk.Label(controls, text="Фраз", style="TLabel").pack(side="left")
        spin_phrases = ttk.Spinbox(controls, from_=10, to=5000, increment=10,
                                   width=7, textvariable=self.var_phrases,
                                   command=self._refresh)
        spin_phrases.pack(side="left", padx=(6, 14))
        spin_phrases.bind("<Return>", lambda _e: self._refresh())

        ttk.Label(controls, text="Длительность, с", style="TLabel").pack(side="left")
        spin_sec = ttk.Spinbox(controls, from_=0.3, to=8.0, increment=0.1,
                               width=6, textvariable=self.var_sec,
                               command=self._refresh, format="%.1f")
        spin_sec.pack(side="left", padx=(6, 14))
        spin_sec.bind("<Return>", lambda _e: self._refresh())

        ttk.Label(controls, text="Кодек", style="TLabel").pack(side="left")
        combo = ttk.Combobox(controls, width=18, state="readonly",
                             values=list(tts_budget.MAIN_CODECS),
                             textvariable=self.var_codec)
        combo.pack(side="left", padx=(6, 14))
        combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh())

        ttk.Button(controls, text="Пересчитать", style="Accent.TButton",
                   command=self._refresh).pack(side="left")

        self.tree = ttk.Treeview(
            self, columns=[key for key, _label, _w in COLUMNS], show="headings",
            height=6, style="Tts.Treeview",
        )
        for key, label, width in COLUMNS:
            self.tree.heading(key, text=label)
            anchor = "w" if key in ("title", "coverage") else "e"
            self.tree.column(key, width=ui_dpi.scaled(width * 7, self._screen.scale),
                             anchor=anchor, stretch=(key == "title"))
        self.tree.grid(row=3, column=0, sticky="nsew", padx=14)
        self.tree.tag_configure("best", foreground=theme.OK)
        self.tree.tag_configure("open", foreground=theme.MUTED)

        self.txt = tk.Text(
            self, height=5, wrap="word", bd=0, highlightthickness=1,
            highlightbackground=theme.BORDER, bg=theme.PLOT_BG, fg=theme.MUTED,
            font=("Consolas", 9), padx=8, pady=6,
        )
        self.txt.grid(row=4, column=0, sticky="ew", padx=14, pady=(10, 4))

        ttk.Label(
            self,
            text="Дифоны — единственный вариант с открытым словарём: он нужен, "
                 "только если придётся озвучивать произвольный текст.",
            style="Hint.TLabel",
        ).grid(row=5, column=0, sticky="w", padx=14, pady=(0, 12))

    # ------------------------------------------------------------- пересчёт
    def _numbers(self) -> tuple[int, float]:
        """Поля → числа. Мусор в поле не роняет окно: берём прошлое значение."""
        try:
            phrases = max(1, int(float(self.var_phrases.get().replace(",", "."))))
        except ValueError:
            phrases = tts_budget.DEFAULT_PHRASES
            self.var_phrases.set(str(phrases))
        try:
            seconds = max(0.1, float(self.var_sec.get().replace(",", ".")))
        except ValueError:
            seconds = tts_budget.DEFAULT_PHRASE_SEC
            self.var_sec.set(f"{seconds:.1f}")
        return phrases, seconds

    def _refresh(self) -> None:
        phrases, seconds = self._numbers()
        codec = self.var_codec.get()
        rows = tts_budget.table(codec, phrases, seconds)

        self.tree.delete(*self.tree.get_children())
        cheapest = min(rows, key=lambda row: row["size_kb"])
        for row in rows:
            tags = ()
            if row["key"] == "diphones":
                tags = ("open",)
            elif row["key"] == cheapest["key"]:
                tags = ("best",)
            self.tree.insert(
                "", "end", iid=row["key"], tags=tags,
                values=(row["title"], row["units"], row["audio"], row["size"],
                        row["coverage"], row["effort"]),
            )

        self.var_head.set(
            f"{theme.APP_TITLE} · голосовой банк · {codec} · "
            f"{tts_budget.summary_line(codec, phrases, seconds)}"
        )
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", tts_budget.recommendation(codec, phrases, seconds))
        self.txt.configure(state="disabled")
        self.var_note.set("")
        self.var_note.set(self.txt.get("1.0", "end").strip())


def main(argv: list[str] | None = None) -> int:
    logging_setup.setup("logs", level="INFO")
    TtsWindow().mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
