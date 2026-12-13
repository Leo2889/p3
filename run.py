# ═══ run.py ═════════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : точка входа: GUI-лаунчер, CLI-запуск трёх окон, интерактивные
#              графики, горячая перезагрузка модуля, сводка по сессиям
# ЗАВИСИТ ОТ : app_registry, comparison_report, logging_setup, ui_launcher
# ИСПОЛЬЗУЮТ  : человек из терминала, start.cmd, setup.cmd
# ──────────────────────────────────────────────────────────────────────
"""Точка входа проекта: лаунчер, CLI и две проверки.

GUI-лаунчер (нужен tkinter — он есть в стандартной сборке python.org)::

    python run.py

Три окна по отдельности и сводка::

    python run.py --app tk --duration 3600 --stress
    python run.py --app qt --duration 600
    python run.py --app all --duration 3600 --stress
    python run.py --compare

Интерактивные графики (браузер, мышь и колесо)::

    python run.py --interactive plotly
    python run.py --interactive all --no-open      # только файлы, без браузера

Горячая перезагрузка модуля графиков (выгрузка из памяти + повторный импорт)::

    python run.py --reload 10                       # 10 циклов chart_plotly
    python run.py --reload 5 --reload-target chart_bokeh
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import chart_data
import chart_interactive
import logging_setup
import module_reloader
from app_registry import APPS, ORDER, child_cmd
from chart_model import PlotModel
from comparison_report import (
    best_per_toolkit,
    format_conclusions,
    format_table,
    load_summaries,
    write_markdown,
)

LOG = logging_setup.log


# ============================================================ три окна
def cli_mode(app: str, duration: float, stress: bool, points: int) -> int:
    keys = ORDER if app == "all" else (app,)
    procs: list[subprocess.Popen] = []
    for key in keys:
        cmd = child_cmd(key, duration, stress, points)
        LOG.info("Запуск {}: {}", APPS[key]["title"], " ".join(cmd))
        procs.append(subprocess.Popen(cmd, cwd=str(ROOT)))
    codes = [p.wait() for p in procs]
    LOG.info("Процессы завершены, коды: {}", codes)
    return 0 if all(c == 0 for c in codes) else 1


# ============================================================ сводка
def compare_mode() -> int:
    best = best_per_toolkit(load_summaries(ROOT / "logs"))
    print(format_table(best))
    print()
    print(format_conclusions(best))
    if best:
        path = write_markdown(best, ROOT / "logs" / "comparison.md")
        print(f"\nMarkdown: {path}")
    return 0


# ============================================================ интерактив
def interactive_mode(library: str, kind: str, points: int, open_browser: bool) -> int:
    model = PlotModel(n_points=points)
    payload = model.generate(kind)
    try:
        if library == "all":
            made = chart_interactive.render_all(
                payload, log_dir=ROOT / "logs", open_browser=open_browser
            )
            for lib, path in made.items():
                print(f"[OK  ] {lib:<7} {path}")
            return 0 if made else 1
        path = chart_interactive.render(
            payload, library, log_dir=ROOT / "logs", open_browser=open_browser
        )
        print(f"[OK  ] {library:<7} {path}")
        return 0
    except ModuleNotFoundError as exc:
        # plotly/bokeh/altair живут в отдельном файле: подсказываем, чего не хватает.
        print(f"[FAIL] {library}: нет модуля {exc.name}. Поставьте интерактив:\n"
              "       python -m pip install -r requirements-interactive.txt")
        return 2
    except Exception as exc:
        LOG.exception("Интерактивный график не построен: {}", exc)
        print(f"[FAIL] {library}: {exc}")
        return 1


# ============================================================ перезагрузка
def reload_mode(cycles: int, target: str, kind: str, points: int) -> int:
    """Гоняет перезагрузку модуля и каждый раз проверяет, что он снова работает."""
    import shutil
    import tempfile

    module_name = {"chart_plotly": "plotly", "chart_bokeh": "bokeh",
                   "chart_altair": "altair"}.get(target)
    if module_name and not chart_interactive.installed(module_name):
        print(f"[FAIL] {target}: нужен {module_name}, а его нет.\n"
              "       python -m pip install -r requirements-interactive.txt\n"
              "       или выберите другую цель: --reload-target chart_bokeh")
        return 2

    model = PlotModel(n_points=points, seed=7)
    payload = model.generate(kind)
    failed = 0
    # Кадры проверки пишем во временный каталог: 10 циклов plotly — это ~50 МБ,
    # держать их в logs/ незачем.
    probe_dir = Path(tempfile.mkdtemp(prefix="gcompare_reload_"))
    LOG.info("Горячая перезагрузка: {} × {} (цель — {})", cycles, "циклов", target)

    try:
        for i in range(1, cycles + 1):
            result = module_reloader.reload_module(target)
            if not result.ok:
                failed += 1
                print(f"[FAIL] цикл {i}: {result.error}")
                continue
            # Проверяем не только импорт, но и работу: рисуем кадр после перезагрузки.
            try:
                chart_interactive.render(
                    payload, target.removeprefix("chart_"), log_dir=probe_dir,
                    open_browser=False,
                )
                work = "ок"
            except Exception as exc:  # noqa: BLE001
                failed += 1
                work = f"ошибка рендера: {exc}"
            print(f"[{'OK  ' if work == 'ок' else 'FAIL'}] цикл {i}: "
                  f"{'новый объект' if result.object_changed else 'объект тот же'}, "
                  f"RSS {result.rss_before_mb:.1f} → {result.rss_after_mb:.1f} МБ "
                  f"({result.rss_delta_mb:+.1f}), {result.seconds * 1000:.0f} мс, рендер: {work}")
    finally:
        shutil.rmtree(probe_dir, ignore_errors=True)

    print(f"\nИтог: {cycles - failed}/{cycles} успешных перезагрузок")
    return 0 if failed == 0 else 1


# ================================================================ ML / эталон
def ml_mode(reference_kind: str, points: int, methods=None) -> int:
    """Строит эталон и сравнивает с ним несколько искажённых вариантов."""
    import time as _time

    import numpy as np

    import signal_ml

    rng = np.random.default_rng(2026)
    _ref_x, ref = chart_data.generate(reference_kind, points, rng)
    n = ref.size

    # Сдвиг по-настоящему: хвост уезжает за край и заменяется продолжением
    # последнего значения (np.roll дал бы «шов» из хвоста в начало).
    shift = max(1, n // 33)                          # ~3% длины
    shifted = np.concatenate([ref[shift:], np.full(shift, ref[-1])])
    scaled = ref * 1.2
    inverted = -ref
    other = chart_data.generate(
        next(k for k in chart_data.GRAPH_TYPES if k != reference_kind), points, rng
    )[1]

    # Искажение задано в тех же процентах, что и ползунок в окне: 100 % —
    # шум с амплитудой сигнала. Так цифра в отчёте совпадает с тем, что
    # пользователь видит на экране.
    cases = [
        ("эталон (копия)", ref.copy()),
        ("шум 5%", chart_data.add_distortion(ref, 5, rng)),
        ("сдвиг 3%", shifted),
        ("масштаб ×1.2", scaled),
        ("шум 20%", chart_data.add_distortion(ref, 20, rng)),
        ("шум 50%", chart_data.add_distortion(ref, 50, rng)),
        ("инверсия", inverted),
        (f"другой тип ({'не ' + reference_kind})", other),
    ]
    results = [signal_ml.compare(ref, sig, label=label, methods=methods)
               for label, sig in cases]

    print(signal_ml.format_table(results))
    print()
    table = signal_ml.format_metrics(results, methods)
    if table:
        print("МЕТОДЫ СРАВНЕНИЯ")
        print(table)
        print()
    report = signal_ml.build_report(
        f"{reference_kind}, {points} точек", results,
        methods=signal_ml.resolve_methods(methods),
    )
    out = ROOT / "logs" / f"ml_compare_{_time.strftime('%Y%m%d_%H%M%S')}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    print(f"Отчёт: {out}")
    LOG.info("Сравнение с эталоном: {} вариантов, отчёт {}", len(results), out.name)
    return 0


# ============================================================ main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="GUI-библиотеки Python + Matplotlib и интерактивные графики")
    p.add_argument("--app", choices=[*ORDER, "all"], help="запустить окна без GUI-лаунчера")
    p.add_argument("--duration", type=float, default=0.0,
                   help="автостоп через N секунд (3600 = часовой прогон)")
    p.add_argument("--stress", action="store_true", help="включить авто-перерисовку")
    p.add_argument("--points", type=int, default=chart_data.N_POINTS, help="точек на кадр")
    p.add_argument("--compare", action="store_true", help="только сводка по logs/")
    p.add_argument("--interactive", choices=[*chart_interactive.libraries(), "all"],
                   help="построить интерактивный график в браузере")
    p.add_argument("--no-open", action="store_true", help="не открывать браузер")
    p.add_argument("--kind", default=chart_data.GRAPH_TYPES[0],
                   choices=list(chart_data.GRAPH_TYPES), help="тип графика")
    p.add_argument("--reload", type=int, metavar="N", default=0,
                   help="N циклов горячей перезагрузки модуля графиков")
    p.add_argument("--reload-target", default="chart_plotly",
                   choices=[f"chart_{lib}" for lib in chart_interactive.libraries()],
                   help="какой модуль перезагружать")
    p.add_argument("--bank", action="store_true",
                   help="график бюджета голосового банка: варианты против 1 МБ Flash")
    p.add_argument("--scope", "--dashboard", dest="scope", action="store_true",
                   help="окно-осциллограф: три графика, линия дописывается, вид не сбрасывается")
    p.add_argument("--ml-compare", action="store_true",
                   help="сравнить полученные сигналы с эталоном (ML-метрики)")
    p.add_argument("--ml-ref", default="Meander", choices=list(chart_data.GRAPH_TYPES),
                   help="тип эталонного сигнала для --ml-compare")
    p.add_argument("--ml-methods", default=None, metavar="СПИСОК",
                   help="методы сравнения через запятую: corr, spearman, cosine, rmse, "
                        "mae, mape, dtw, coherence, mutual_info, envelope "
                        "(по умолчанию corr, spearman, cosine, rmse, dtw, coherence)")
    p.add_argument("--log-level", default="INFO",
                   help="уровень логирования loguru (DEBUG/INFO/WARNING/ERROR)")
    args = p.parse_args(argv)

    logging_setup.setup(ROOT / "logs", level=args.log_level)
    LOG.debug("Аргументы: {}", vars(args))

    if args.compare:
        return compare_mode()
    if args.ml_compare:
        return ml_mode(args.ml_ref, args.points, args.ml_methods)
    if args.bank:
        from ui_bank import main as bank_main
        return bank_main()

    if args.scope:
        from ui_scope import main as scope_main
        return scope_main()
    if args.reload:
        return reload_mode(args.reload, args.reload_target, args.kind, args.points)
    if args.interactive:
        return interactive_mode(args.interactive, args.kind, args.points, not args.no_open)
    if args.app:
        return cli_mode(args.app, args.duration, args.stress, args.points)

    try:
        from ui_launcher import main as launcher_main
    except ModuleNotFoundError as exc:
        print("GUI-лаунчер требует tkinter, которого нет в этом интерпретаторе.\n"
              f"{exc}\n"
              "Работают без tkinter:\n"
              "  python run.py --interactive plotly\n"
              "  python run.py --app qt --duration 3600 --stress\n"
              "  python run.py --compare\n"
              "или поставьте Python с сайта python.org (в нём tkinter есть).")
        return 2
    return launcher_main()


if __name__ == "__main__":
    raise SystemExit(main())
