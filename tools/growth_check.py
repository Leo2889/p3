# ═══ tools/growth_check.py ══════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : проверяет режим роста: точки только дописываются, шва нет,
#              шаг по X постоянный, все точки видны в кадре, предел соблюдается
# ЗАВИСИТ ОТ : chart_model, chart_data
# ИСПОЛЬЗУЮТ  : запускается вручную и в общем прогоне проверок
# ──────────────────────────────────────────────────────────────────────
"""Проверки инкрементального рисования (без GUI).

    python tools/growth_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import chart_data  # noqa: E402
from chart_model import PlotModel  # noqa: E402

FAILED: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"[{'OK  ' if ok else 'FAIL'}] {name:<34} {detail}")
    if not ok:
        FAILED.append(name)


def test_append_only() -> None:
    model = PlotModel(n_points=1024, seed=3)
    before = model._y.copy()
    payload = model.advance()
    after = model._y

    check("рост: старые точки не изменились", np.array_equal(before, after[: before.size]),
          f"{before.size} → {after.size} точек")
    check("рост: кадр отдан в GUI", payload is not None)
    check("рост: число точек растёт на ~7%",
          after.size - before.size == max(1, round(1024 * chart_data.GROWTH_STEP)),
          f"+{after.size - before.size}")


def test_no_gaps() -> None:
    model = PlotModel(n_points=512, seed=5)
    for _ in range(6):
        model.advance()
    x = model._x
    steps = np.diff(x)
    check("шаг по X постоянный (нет разрывов)",
          np.allclose(steps, steps[0]), f"шаг {steps[0]:.5f}")
    check("X строго возрастает", bool(np.all(steps > 0)))


def test_seam() -> None:
    """Стык старого и нового отрезка не должен давать скачка в линии.

    У пилы «ступенька» на конце периода — это её собственная форма, а не шов.
    Поэтому для Saw проверяется аналитически: значения после стыка обязаны
    лежать на той же фазовой прямой, что и до него. Иначе продолжение
    «съехало» бы по фазе, и линия пошла бы не туда.
    """
    for kind in chart_data.GRAPH_TYPES:
        model = PlotModel(n_points=1024, seed=9)
        model.generate(kind)
        n0 = model._y.size
        model.advance()
        y = model._y

        if kind == "Saw":
            series = model.series
            idx = np.arange(y.size, dtype=np.float64)
            phase = idx * series.dx * series._periods_per_unit()
            expected = 2.0 * (phase - np.floor(phase)) - 1.0
            good = np.allclose(y, expected, atol=1e-9)
            check(f"стык без сдвига фазы · {kind}", good,
                  f"проверено {y.size} точек по формуле")
            continue

        step = np.abs(np.diff(y))
        seam = max(abs(y[n0] - y[n0 - 1]), abs(y[n0 - 1] - y[n0 - 2]))
        typical = float(np.percentile(step, 99))
        check(f"стык без разрыва · {kind}", seam <= typical * 1.5,
              f"скачок {seam:.3f} при 99-м перцентиле {typical:.3f}")


def test_bounds() -> None:
    for kind in chart_data.GRAPH_TYPES:
        model = PlotModel(n_points=1024, seed=13)
        model.generate(kind)
        for _ in range(4):
            model.advance()
        for _ in range(6):
            model.zoom_in()
        payload = model.payload()
        inside_x = payload.x.min() >= payload.xlim[0] - 1e-9 and payload.x.max() <= payload.xlim[1] + 1e-9
        inside_y = payload.y.min() >= payload.ylim[0] - 1e-9 and payload.y.max() <= payload.ylim[1] + 1e-9
        check(f"все точки в кадре после роста · {kind}", inside_x and inside_y,
              f"{payload.points_visible} точек, зум {payload.zoom_label}")


def test_full_view() -> None:
    """При зуме 1× видно весь ряд: ничего не обрезано по X."""
    model = PlotModel(n_points=512, seed=17)
    for _ in range(5):
        model.advance()
    payload = model.payload()
    check("зум 1× показывает весь ряд",
          payload.points_visible == payload.points_total,
          f"{payload.points_visible}/{payload.points_total}")
    check("пределы Y покрывают все точки",
          payload.y.min() > payload.ylim[0] and payload.y.max() < payload.ylim[1])


def test_capacity() -> None:
    model = PlotModel(n_points=256, seed=19)
    cap = model.series.capacity
    for _ in range(80):
        model.advance()
    check("буфер не превышает ёмкость", model._y.size <= cap,
          f"{model._y.size} ≤ {cap} точек")
    check("предел = 4× стартовой длины", cap == 256 * chart_data.GROWTH_MAX_FACTOR)

    # Заполненный буфер прокручивается: старые точки уходят, новые приходят.
    tail_before = model._y[-4:].copy()
    model.advance()
    check("на пределе ряд прокручивается, а не встаёт",
          model._y.size <= cap and not np.array_equal(model._y[-4:], tail_before),
          f"{model._y.size} точек, хвост обновился")


def test_memory_flat() -> None:
    """Рост в пределах ёмкости не должен аллоцировать новые массивы."""
    model = PlotModel(n_points=1024, seed=23)
    base = model.series.y.ctypes.data
    for _ in range(5):
        model.advance()
    check("буфер не перевыделяется", model.series.y.ctypes.data == base,
          "адрес массива тот же")


def test_history_untouched() -> None:
    """История линии: уже нарисованное не меняется ни на одном кадре."""
    for kind in chart_data.GRAPH_TYPES:
        model = PlotModel(n_points=1024, seed=31)
        model.generate(kind)
        history = model._y.copy()
        worst = 0.0
        for _ in range(8):
            model.advance()
            cur = model._y[: history.size]
            worst = max(worst, float(np.max(np.abs(cur - history))))
        check(f"история не меняется · {kind}", worst == 0.0, f"макс. отклонение {worst:.1e}")


def test_view_stable() -> None:
    """Пределы осей не должны зависеть от того, сколько точек уже пришло."""
    model = PlotModel(n_points=1024, seed=37)
    model.generate("Meander")
    xs, ys = [], set()
    for _ in range(6):
        model.advance()
        p = model.payload()
        xs.append((round(p.xlim[0], 9), round(p.xlim[1], 9)))
        ys.add((round(p.ylim[0], 9), round(p.ylim[1], 9)))
    # По X окно при 1× равно всему ряду: левый край неподвижен, правый растёт
    # вместе с данными — это и есть «график идёт дальше», без прыжков.
    grows = all(b[1] > a[1] for a, b in zip(xs, xs[1:]))
    anchored = all(abs(x[0] - xs[0][0]) < 1e-9 for x in xs)
    check("пределы X едут вместе с данными", grows and anchored,
          f"правый край {xs[0][1]:.1f} → {xs[-1][1]:.1f}")
    check("пределы Y не зависят от кадров", len(ys) == 1, f"{len(ys)} вариантов")

    # Зум: включаем, потом кадры — окно должно остаться тем же.
    # Камеру выключаем: с ней окно обязано ехать за данными (проверяется ниже).
    model.follow = False
    for _ in range(3):
        model.zoom_in()
    zoomed = model.payload()
    xs = []
    for _ in range(6):
        model.advance()
        xs.append((round(model.payload().xlim[0], 9), round(model.payload().xlim[1], 9)))
    check("зум не сбрасывается на новых кадрах", len(set(xs)) == 1,
          f"{zoomed.zoom_label}, окно {zoomed.xlim[0]:.1f}…{zoomed.xlim[1]:.1f}")

    # Камера: включаем следование — правый край окна держится за данными.
    model.follow = True
    gaps = []
    for _ in range(4):
        model.advance()
        gaps.append(abs(model.payload().xlim[1] - float(model._x[-1])))
    check("камера едет за концом линии", max(gaps) < 1e-6,
          f"отставание {max(gaps):.1e}")

    # Ручная прокрутка выключает камеру — иначе историю не посмотреть.
    model.set_view_frac("x", 0.0)
    check("ручная прокрутка выключает камеру", model.follow is False)
    window = model.payload().xlim
    model.advance()
    check("окно осталось на месте после ручной прокрутки",
          model.payload().xlim == window, f"{window[0]:.1f}…{window[1]:.1f}")

    # И после роста все точки по-прежнему внутри кадра.
    p = model.payload()
    inside = (p.x >= p.xlim[0] - 1e-9).all() and (p.x <= p.xlim[1] + 1e-9).all() \
        and (p.y >= p.ylim[0] - 1e-9).all() and (p.y <= p.ylim[1] + 1e-9).all()
    check("в зуме после роста нет точек вне рамки", bool(inside),
          f"{p.points_visible} точек")


def main() -> int:
    test_append_only()
    test_history_untouched()
    test_view_stable()
    test_no_gaps()
    test_seam()
    test_bounds()
    test_full_view()
    test_capacity()
    test_memory_flat()

    print()
    if FAILED:
        print(f"Провалено: {len(FAILED)} — {', '.join(FAILED)}")
        return 1
    print("Итог: рост, стыки и границы в порядке")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
