# ═══ tools/interactive_check.py ═════════════════════════════════════════
# ЧТО ДЕЛАЕТ : проверяет, что все три интерактивные библиотеки реально рисуют
#              HTML, и по флагу --open показывает их в браузере
# ЗАВИСИТ ОТ : chart_model, chart_interactive, chart_plotly/bokeh/altair
# ИСПОЛЬЗУЮТ  : запускается вручную и из проверок
# ──────────────────────────────────────────────────────────────────────
"""Проверка интерактивных графиков без GUI.

    python tools/interactive_check.py            # три HTML в logs/, браузер не трогаем
    python tools/interactive_check.py --open     # дополнительно открыть в браузере
    python tools/interactive_check.py --kind Saw --points 2048
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import chart_data
import chart_interactive
import logging_setup
from chart_model import PlotModel


def main(argv: list[str] | None = None) -> int:
    logging_setup.setup(ROOT / "logs", level="INFO")
    parser = argparse.ArgumentParser(description="Проверка интерактивных графиков")
    parser.add_argument("--kind", default="Random", choices=list(chart_data.GRAPH_TYPES))
    parser.add_argument("--points", type=int, default=4096)
    parser.add_argument("--log-dir", default="logs")
    parser.add_argument("--open", action="store_true", help="открыть результат в браузере")
    args = parser.parse_args(argv)

    model = PlotModel(n_points=args.points, seed=1)
    payload = model.generate(args.kind)

    libs = chart_interactive.available()
    missing = [lib for lib in chart_interactive.libraries() if lib not in libs]
    print(f"Доступны: {', '.join(libs) or '—'}")
    if missing:
        print(f"Не установлены: {', '.join(missing)}")

    failed = 0
    for lib in libs:
        try:
            path = chart_interactive.render(
                payload, lib, log_dir=args.log_dir, open_browser=args.open
            )
            size_kb = path.stat().st_size / 1024
            print(f"[OK  ] {lib:<7} {size_kb:8.0f} КБ  {path}")
        except Exception as exc:
            failed += 1
            print(f"[FAIL] {lib:<7} {type(exc).__name__}: {exc}")

    print(f"\nИтог: {len(libs) - failed}/{len(libs)} библиотек отрисовали график")
    if not libs:
        # Интерактив ставится отдельно (requirements-interactive.txt): пустой
        # список — это пропуск проверки, а не провал.
        print("Пропущено: ни plotly, ни bokeh, ни altair не установлены.\n"
              "          python -m pip install -r requirements-interactive.txt")
        return 0
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
