# ═══ ui_launcher.py ══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : окно лаунчера: три приложения, интерактивный график, горячая перезагрузка
# ЗАВИСИТ ОТ : app_registry, comparison_report, theme, chart_interactive, module_reloader, logging_setup
# ИСПОЛЬЗУЮТ  : run.py (ленивый импорт, нужен tkinter)
# ──────────────────────────────────────────────────────────────────────
"""Лаунчер на Tkinter: три приложения, интерактивный график, перезагрузка модуля.

Импортируется лениво из ``run.py`` — если в интерпретаторе нет tkinter,
CLI-режим (``--app``/``--compare``/``--interactive``/``--reload``) продолжает
работать.

Кнопки нижнего ряда — то, ради чего лаунчер переделан:

* **Интерактивный график** — plotly / bokeh / altair в браузере, мышь и колесо;
* **Перезагрузить модуль** — выгрузка выбранного модуля графиков из памяти и
  повторный импорт с показом дельты RSS.

Все действия идут через loguru: строки одновременно попадают в панель окна,
в консоль и в ``logs/app_YYYY-MM-DD.log``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import ttk

import chart_data
import chart_interactive
import chart_live
import logging_setup
import module_reloader
import theme as th
import ui_dpi
from app_registry import APPS, ORDER, ROOT, child_cmd
from chart_data import N_POINTS
from chart_model import PlotModel
from comparison_report import (
    best_per_toolkit,
    format_conclusions,
    format_table,
    load_summaries,
    write_markdown,
)

LOG = logging_setup.log


class Launcher(tk.Tk):
    """Окно запуска трёх приложений и сборки сводного отчёта."""

    def __init__(self) -> None:
        super().__init__()
        self.title(th.APP_TITLE + " — лаунчер")
        self.configure(bg=th.BG)
        self._screen = ui_dpi.apply_tk(self)
        self.geometry(f"{ui_dpi.scaled(1060, self._screen.scale)}"
                      f"x{ui_dpi.scaled(740, self._screen.scale)}")
        self.minsize(ui_dpi.scaled(1024, self._screen.scale),
                     ui_dpi.scaled(660, self._screen.scale))

        self.procs: dict[str, subprocess.Popen] = {}
        self.var_duration = tk.StringVar(value="3600")
        self.var_points = tk.StringVar(value=str(N_POINTS))
        self.var_stress = tk.BooleanVar(value=True)
        self.status_labels: dict[str, tk.StringVar] = {}
        # Логи дочерних процессов: путь + открытый файл, чтобы показать причину падения.
        self._child_logs: dict[str, tuple[Path, object]] = {}
        self._reported: set[str] = set()

        # Интерактив и перезагрузка: библиотеки берём те, что реально стоят.
        libs = chart_interactive.available() or chart_interactive.libraries()
        self._libs = libs
        self.var_lib = tk.StringVar(value=libs[0])
        self.var_interactive = tk.StringVar(value=self._interactive_hint())
        self.var_reload = tk.StringVar(value="модуль ещё не перезагружался")
        self._sink_id: int | None = None
        self._closed = False

        if not logging_setup.is_configured():
            logging_setup.setup(ROOT / "logs")

        self._build_styles()
        self._build()
        self._attach_logging()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_job = self.after(1000, self._poll)

    # ------------------------------------------------------------- оформление
    def _build_styles(self) -> None:
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", background=th.BG, foreground=th.FG, font=("Segoe UI", 9))
        st.configure("TFrame", background=th.BG)
        st.configure("Card.TFrame", background=th.PANEL, relief="flat")
        st.configure("TLabel", background=th.BG, foreground=th.FG)
        st.configure("Title.TLabel", background=th.BG, foreground=th.FG,
                     font=("Segoe UI", 16, "bold"))
        st.configure("Sub.TLabel", background=th.BG, foreground=th.MUTED, font=("Segoe UI", 9))
        st.configure("CardTitle.TLabel", background=th.PANEL, foreground=th.ACCENT,
                     font=("Segoe UI", 11, "bold"))
        st.configure("CardText.TLabel", background=th.PANEL, foreground=th.MUTED,
                     font=("Segoe UI", 8))
        st.configure("Status.TLabel", background=th.PANEL, foreground=th.OK,
                     font=("Segoe UI", 8, "bold"))
        st.configure("TButton", background=th.PANEL_ALT, foreground=th.FG,
                     borderwidth=0, padding=(8, 5), focusthickness=0)
        st.map("TButton", background=[("active", "#2b3242")])
        st.configure("Accent.TButton", background=th.ACCENT, foreground="#08111c",
                     font=("Segoe UI", 9, "bold"), padding=(8, 6))
        st.map("Accent.TButton", background=[("active", "#74bcff")])
        st.configure("TCheckbutton", background=th.BG, foreground=th.FG)
        st.configure("TEntry", fieldbackground=th.PANEL_ALT, foreground=th.FG,
                     insertcolor=th.FG, borderwidth=0)

    def _build(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(6, weight=1)

        head = ttk.Frame(self)
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        ttk.Label(head, text=th.APP_TITLE, style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            head,
            text="Три GUI-библиотеки · одинаковый функционал · жёсткая рамка графика · "
                 "часовой тест памяти",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        cards = ttk.Frame(self)
        cards.grid(row=1, column=0, sticky="ew", padx=16, pady=8)
        for i, key in enumerate(ORDER):
            cards.grid_columnconfigure(i, weight=1, uniform="cards")
            self._build_card(cards, key).grid(row=0, column=i, sticky="nsew",
                                              padx=(0 if i == 0 else 8, 0))

        controls = ttk.Frame(self)
        controls.grid(row=2, column=0, sticky="ew", padx=16, pady=(4, 8))
        ttk.Label(controls, text="Длительность, с:").pack(side="left")
        ttk.Entry(controls, textvariable=self.var_duration, width=7).pack(side="left", padx=(6, 14))
        ttk.Label(controls, text="Точек на кадр:").pack(side="left")
        ttk.Entry(controls, textvariable=self.var_points, width=7).pack(side="left", padx=(6, 14))
        ttk.Checkbutton(controls, text="Стресс-тест (авто-перерисовка)",
                        variable=self.var_stress).pack(side="left", padx=(0, 14))
        ttk.Button(controls, text="Запустить все три", style="Accent.TButton",
                   command=self.start_all).pack(side="left")
        ttk.Button(controls, text="Остановить все", command=self.stop_all).pack(side="left", padx=6)
        ttk.Button(controls, text="Собрать сравнение", command=self.compare).pack(side="left")
        ttk.Button(controls, text="Открыть логи", command=self.open_logs).pack(side="left", padx=6)

        # ---- ряд «интерактив + горячая перезагрузка» ---------------------
        # Три ряда вместо одного: в один они требовали 1520 px при 1028
        # доступных, и подпись про зум сжималась до нечитаемых 62 px.
        tools = ttk.Frame(self)
        tools.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 6))
        ttk.Label(tools, text="Интерактив:").pack(side="left")
        combo = ttk.Combobox(tools, textvariable=self.var_lib, values=self._libs,
                             state="readonly", width=9)
        combo.pack(side="left", padx=(6, 6))
        combo.bind("<<ComboboxSelected>>", lambda _e: self.var_interactive.set(self._interactive_hint()))
        ttk.Button(tools, text="Показать в браузере", style="Accent.TButton",
                   command=self.show_interactive).pack(side="left")
        ttk.Button(tools, text="Живой график",
                   command=self.show_live).pack(side="left", padx=(6, 0))
        ttk.Button(tools, text="Перезагрузить модуль",
                   command=self.reload_chart_module).pack(side="left", padx=6)

        # Отдельные окна — своя задача, свой ряд, чтобы не мешаться с браузером.
        extra = ttk.Frame(self)
        extra.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 6))
        ttk.Label(extra, text="Отдельные окна:").pack(side="left")
        ttk.Button(extra, text="Осциллограф (3 графика)",
                   command=self.open_dashboard).pack(side="left", padx=(6, 0))
        ttk.Button(extra, text="Бюджет банка (TTS)",
                   command=self.open_bank).pack(side="left", padx=6)

        # Подписи-состояния отдельной строкой: они длинные и в ряду кнопок
        # обрезались первыми.
        status = ttk.Frame(self)
        status.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 8))
        ttk.Label(status, textvariable=self.var_interactive, style="Sub.TLabel").pack(side="left")
        ttk.Label(status, textvariable=self.var_reload, style="Sub.TLabel").pack(
            side="left", padx=(14, 0))

        self.txt = tk.Text(self, height=13, wrap="none", bd=0, highlightthickness=1,
                           highlightbackground=th.BORDER, bg=th.PLOT_BG, fg=th.MUTED,
                           insertbackground=th.FG, font=("Consolas", 9), padx=8, pady=6,
                           state="disabled")
        self.txt.grid(row=6, column=0, sticky="nsew", padx=16, pady=(0, 14))

        self._log("Готово. Выберите библиотеку или «Запустить все три».")
        self._log("Часовой тест: длительность 3600 + стресс-тест. Отчёт печатается в консоль "
                  "приложения (при закрытии окна) и сохраняется в logs/.")

    def _build_card(self, parent: ttk.Frame, key: str) -> ttk.Frame:
        card = ttk.Frame(parent, style="Card.TFrame", padding=12)
        ttk.Label(card, text=APPS[key]["title"], style="CardTitle.TLabel").pack(anchor="w")
        ttk.Label(card, text=APPS[key]["canvas"], style="CardText.TLabel").pack(anchor="w")
        ttk.Label(card, text=APPS[key]["note"], style="CardText.TLabel",
                  justify="left", wraplength=232).pack(anchor="w", pady=(6, 8))
        var = tk.StringVar(value="○ остановлено")
        self.status_labels[key] = var
        ttk.Label(card, textvariable=var, style="Status.TLabel").pack(anchor="w", pady=(0, 8))
        row = ttk.Frame(card, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="Запустить", style="Accent.TButton",
                   command=lambda k=key: self.start(k)).pack(side="left", expand=True, fill="x")
        ttk.Button(row, text="Стоп",
                   command=lambda k=key: self.stop(k)).pack(side="left", padx=(6, 0))
        return card

    # --------------------------------------------------------------- действия
    def _duration(self) -> float:
        try:
            return max(0.0, float(self.var_duration.get().strip() or 0))
        except ValueError:
            return 0.0

    def _points(self) -> int:
        try:
            return max(64, int(self.var_points.get().strip() or N_POINTS))
        except ValueError:
            return N_POINTS

    def start(self, key: str) -> None:
        proc = self.procs.get(key)
        if proc is not None and proc.poll() is None:
            LOG.info("{}: уже запущено (pid {})", APPS[key]['title'], proc.pid)
            return
        cmd = child_cmd(key, self._duration(), self.var_stress.get(), self._points())
        # Вывод дочернего процесса уводим в файл: у GUI-лаунчера нет консоли,
        # и без этого любая ошибка запуска выглядит как «ничего не произошло».
        log_path = ROOT / "logs" / f"child_{key}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._reported.discard(key)
        try:
            handle = open(log_path, "w", encoding="utf-8")
            self.procs[key] = subprocess.Popen(
                cmd, cwd=str(ROOT), stdout=handle, stderr=subprocess.STDOUT,
            )
            self._child_logs[key] = (log_path, handle)
            LOG.info("{}: запуск → {} (cwd {})",
                     APPS[key]['title'], " ".join(cmd[1:]), ROOT)
        except Exception as exc:  # noqa: BLE001
            LOG.error("{}: ОШИБКА запуска — {}", APPS[key]['title'], exc)

    def start_all(self) -> None:
        for key in ORDER:
            self.start(key)

    def stop(self, key: str) -> None:
        proc = self.procs.get(key)
        if proc is None or proc.poll() is not None:
            LOG.warning("{}: не запущено", APPS[key]['title'])
            return
        proc.terminate()
        LOG.info("{}: остановка (закрытие окна сохранит отчёт)", APPS[key]['title'])
        self._close_child_log(key)

    def stop_all(self) -> None:
        for key in ORDER:
            self.stop(key)

    def compare(self) -> None:
        best = best_per_toolkit(load_summaries(ROOT / "logs"))
        self._log("")
        self._log("── СВОДКА " + "─" * 50)
        for line in format_table(best).splitlines():
            self._log(line)
        self._log("")
        for line in format_conclusions(best).splitlines():
            self._log(line)
        if best:
            path = write_markdown(best, ROOT / "logs" / "comparison.md")
            self._log(f"\nMarkdown сохранён: {path}")

    def open_logs(self) -> None:
        path: Path = ROOT / "logs"
        path.mkdir(exist_ok=True)
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            self._log(f"Каталог: {path}")

    # ------------------------------------------- интерактив и перезагрузка
    def _interactive_hint(self) -> str:
        """Подсказка по управлению мышью для выбранной библиотеки."""
        lib = self.var_lib.get()
        if not chart_interactive.installed(lib):
            return f"{lib}: пакет не установлен — запустите setup.cmd"
        return chart_interactive.describe(lib) or "—"

    def open_dashboard(self) -> None:
        """Отдельное окно с тремя графиками (ui_dashboard)."""
        try:
            subprocess.Popen([sys.executable, "-m", "ui_scope"], cwd=str(ROOT))
            LOG.info("Дашборд: окно с тремя графиками запущено")
        except Exception as exc:  # noqa: BLE001
            LOG.error("Дашборд не запустился: {}", exc)

    def open_bank(self) -> None:
        """График бюджета голосового банка (ui_bank)."""
        try:
            subprocess.Popen([sys.executable, "-m", "ui_bank"], cwd=str(ROOT))
            LOG.info("Бюджет банка: окно с графиком запущено")
        except Exception as exc:  # noqa: BLE001
            LOG.error("Бюджет банка не запустился: {}", exc)

    def show_interactive(self) -> None:
        """Строит интерактивный график и открывает его в браузере."""
        lib = self.var_lib.get()
        try:
            payload = PlotModel(n_points=self._points()).generate(chart_data.GRAPH_TYPES[0])
            path = Path(chart_interactive.render(
                payload, lib, log_dir=ROOT / "logs", open_browser=True
            ))
        except Exception as exc:
            LOG.exception("{}: интерактивный график не построен", lib)
            self.var_interactive.set(f"{lib}: ошибка — {exc}")
            return
        size_mb = path.stat().st_size / (1024 * 1024)
        self.var_interactive.set(f"{lib}: {size_mb:.1f} МБ · {path.name} · открыт в браузере")

    def show_live(self) -> None:
        """Живой график в браузере: страница растёт сама, файлы не пишутся.

        В отличие от «Показать в браузере» (снимок в HTML), здесь поднимается
        локальный сервер, и вкладка обновляется, пока окно шлёт кадры.
        """
        try:
            if getattr(self, "_live", None) is None:
                self._live_model = PlotModel(n_points=self._points())
                self._live_model.generate(chart_data.GRAPH_TYPES[0])
                self._live = chart_live.LiveChart(title="живой график", interval_ms=350)
            url = self._live.start()
            self._live.update(self._live_model.payload())
            self._live.open()
        except Exception as exc:
            LOG.exception("Живой график не запустился")
            self.var_interactive.set(f"живой график: ошибка — {exc}")
            return
        self.var_interactive.set(f"живой график: {url}")
        self._log(f"Живой график в браузере: {url} — обновляется каждые 350 мс")
        self._pump_live()

    def _pump_live(self) -> None:
        """Тик живого графика: дописываем точки и отдаём кадр странице."""
        if getattr(self, "_live", None) is None or not self._live.running:
            return
        self._live_model.advance(0.07)
        self._live.update(self._live_model.payload())
        self._live_job = self.after(350, self._pump_live)

    def reload_chart_module(self) -> None:
        """Выгружает модуль графиков из памяти и импортирует заново."""
        import shutil
        import tempfile

        lib = self.var_lib.get()
        target = f"chart_{lib}"
        result = module_reloader.reload_module(target)
        if not result.ok:
            self.var_reload.set(f"{target}: ошибка — {result.error}")
            return

        # Проверяем не только импорт, но и работу: маленький кадр после перезагрузки.
        probe_dir = Path(tempfile.mkdtemp(prefix="gcompare_ui_reload_"))
        try:
            payload = PlotModel(n_points=512, seed=3).generate(chart_data.GRAPH_TYPES[0])
            chart_interactive.render(payload, lib, log_dir=probe_dir, open_browser=False)
            works = "рендер ок"
        except Exception as exc:
            works = f"рендер упал: {exc}"
            LOG.exception("{}: после перезагрузки рендер не работает", lib)
        finally:
            shutil.rmtree(probe_dir, ignore_errors=True)

        state = "новый объект" if result.object_changed else "объект тот же"
        self.var_reload.set(
            f"{target}: {state} · RSS {result.rss_before_mb:.1f}→{result.rss_after_mb:.1f} МБ "
            f"({result.rss_delta_mb:+.1f}) · {result.seconds * 1000:.0f} мс · {works}"
        )

    # ------------------------------------------------------- loguru → окно
    def _attach_logging(self) -> None:
        """Подключает панель окна как sink loguru: одно сообщение — три адреса."""
        self._sink_id = logging_setup.add_sink(self._from_log, level="INFO",
                                               name="launcher-window")
        LOG.info("Лаунчер готов. Лог: {}", (ROOT / "logs" / "app_YYYY-MM-DD.log").name)

    def _from_log(self, message) -> None:
        if self._closed:
            return
        self._log(str(message).rstrip())

    def _on_close(self) -> None:
        self._closed = True
        for key in ORDER:
            proc = self.procs.get(key)
            if proc is not None and proc.poll() is None:
                proc.terminate()
        for attr in ("_live_job", "_poll_job"):
            job = getattr(self, attr, None)
            if job is not None:
                self.after_cancel(job)
                setattr(self, attr, None)
        if getattr(self, "_live", None) is not None:
            self._live.stop()
        LOG.info("Лаунчер закрыт")
        logging_setup.remove_sink(self._sink_id)
        self.destroy()

    def _log(self, message: str) -> None:
        self.txt.configure(state="normal")
        self.txt.insert("end", message + "\n")
        if int(self.txt.index("end-1c").split(".")[0]) > 400:
            self.txt.delete("1.0", "100.0")
        self.txt.see("end")
        self.txt.configure(state="disabled")

    def _close_child_log(self, key: str) -> None:
        entry = self._child_logs.pop(key, None)
        if not entry:
            return
        try:
            entry[1].close()   # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass

    def _report_child(self, key: str, code: int | None) -> None:
        """Один раз сообщает, чем закончился дочерний процесс, и почему."""
        if key in self._reported:
            return
        self._reported.add(key)
        entry = self._child_logs.get(key)
        self._close_child_log(key)

        if code == 0:
            self._log(f"{APPS[key]['title']}: закрыто штатно")
            return

        tail: list[str] = []
        if entry:
            try:
                tail = entry[0].read_text(encoding="utf-8", errors="replace").splitlines()[-12:]
            except Exception:  # noqa: BLE001
                tail = []
        LOG.error("{}: процесс завершился с кодом {} — вот почему окно не открылось",
                  APPS[key]['title'], code)
        for line in tail:
            LOG.error("  {}", line)
        if entry:
            LOG.error("  полный вывод: {}", entry[0])

    def _poll(self) -> None:
        if getattr(self, "_closed", False):
            # Окно уже закрыто, а задачи after продолжают звонить в виджеты —
            # это и есть тот самый TclError после выхода.
            return
        for key, var in self.status_labels.items():
            proc = self.procs.get(key)
            if proc is None:
                var.set("○ остановлено")
            elif proc.poll() is None:
                var.set(f"● работает · pid {proc.pid}")
            else:
                var.set(f"○ завершено · код {proc.returncode}")
                self._report_child(key, proc.returncode)
        self._poll_job = self.after(1000, self._poll)


def main() -> int:
    th.enable_windows_dpi_awareness()
    Launcher().mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
