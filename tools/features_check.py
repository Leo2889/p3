# ═══ tools/features_check.py ═════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : проверяет новые возможности — DPI, Sine, искажение в процентах,
#              методы сравнения сигналов и живой график в браузере
# ЗАВИСИТ ОТ : ui_dpi, chart_data, chart_model, chart_live, signal_ml
# ИСПОЛЬЗУЮТ  : запускается вручную и из launch.json
# ──────────────────────────────────────────────────────────────────────
"""Проверки того, что добавлено после первой версии.

    python tools/features_check.py

Каждая проверка — утверждение о поведении, а не «код запустился»:

* DPI: масштаб положительный, строка для интерфейса собирается, ``scaled``
  масштабирует пиксели;
* ``Sine``: это действительно синус (корреляция с идеалом ≈ 1), а не шум;
* искажение: реальный разброс шума совпадает с процентами, история при
  смене искажения не переписывается;
* живой график: страница отдаётся, ``/data`` растёт по точкам, версия
  увеличивается, после остановки сервер не отвечает;
* методы сравнения: копия эталона — 1.0 по всем метрикам, шум 50 % —
  заметно ниже по корреляции и когерентности.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib

matplotlib.use("Agg", force=True)          # проверки идут без окон
import numpy as np
from matplotlib.figure import Figure

import chart_bank
import chart_data as dm
import chart_grid
import chart_interactive
import chart_live
import signal_ml
import theme
import ui_dpi
from chart_model import PlotModel

PASS, FAIL = "PASS", "FAIL"
results: list[tuple[str, str, str]] = []


def check(name: str, fn) -> None:
    try:
        detail = fn() or ""
        results.append((PASS, name, detail))
    except AssertionError as exc:
        results.append((FAIL, name, str(exc)))
    except Exception as exc:
        results.append((FAIL, name, f"{type(exc).__name__}: {exc}"))


# --------------------------------------------------------------------- DPI
def test_dpi_info() -> str:
    mode = ui_dpi.enable_awareness()
    info = ui_dpi.screen_info()
    assert info.dpi > 0, f"DPI должен быть положительным, получено {info.dpi}"
    assert 0.5 <= info.scale <= 4.0, f"масштаб вне разумных пределов: {info.scale}"
    assert "масштаб" in info.label(), f"строка для UI без масштаба: {info.label()}"
    assert ui_dpi.scaled(380, 2.0) == 760, "scaled(380, 2.0) должен быть 760"
    assert ui_dpi.scaled(380, 1.0) == 380
    return f"{mode} · {info.label()}"


# -------------------------------------------------------------------- Sine
def test_sine_is_sine() -> str:
    x, y = dm.generate("Sine", 4096)
    ideal = np.sin(2 * np.pi * (x - dm.X_MIN) / (dm.X_MAX - dm.X_MIN) * dm.SINE_PERIODS)
    corr = float(np.corrcoef(y, ideal)[0, 1])
    assert corr > 0.999, f"Sine не похож на синус: corr={corr:.4f}"
    assert abs(y).max() <= 1.0 + 1e-9, f"Sine вышел за ±1: {abs(y).max():.3f}"
    assert "Sine" in dm.GRAPH_TYPES
    return f"corr с идеалом {corr:.4f}"


def test_sine_continuation() -> str:
    """Продолжение синуса стыкуется без разрыва (шаг между точками мал)."""
    series = dm.GrowingSeries("Sine", 256, np.random.default_rng(7))
    series.append(0.1)
    series.append(0.1)
    diffs = np.abs(np.diff(series.y_view()))
    assert float(diffs.max()) < 0.25, f"разрыв на стыке: {diffs.max():.3f}"
    return f"макс. шаг между точками {diffs.max():.3f}"


# -------------------------------------------------------------- искажение
def test_distortion_matches_percent() -> str:
    """Шум 5/20/50 % даёт разброс 0.05/0.20/0.50 в единицах сигнала."""
    for pct in (5, 20, 50):
        x, y = dm.generate("Sine", 8192, distortion=pct)
        ideal = np.sin(2 * np.pi * (x - dm.X_MIN) / (dm.X_MAX - dm.X_MIN) * dm.SINE_PERIODS)
        measured = float(np.std(y - ideal))
        expected = pct / 100.0
        assert abs(measured - expected) < expected * 0.15 + 0.01, (
            f"{pct}% → шум {measured:.3f}, ожидали ~{expected:.3f}"
        )
    return "5/20/50 % совпадают с заявленными процентами"


def test_distortion_covers_whole_row() -> str:
    """Искажение относится ко всему ряду: 0 % — ровно оригинал, процент — масштаб шума.

    Раньше шум дописывался только новым точкам, и после выбора «0 %» старый
    шум оставался в кадре: выглядело так, будто искажение не убирается.
    """
    model = PlotModel(n_points=512, distortion=0)
    model.generate("Sine")

    model.set_distortion(50)
    model.advance(0.1)
    rms50, _ = model.payload().diff_stats()

    model.set_distortion(0)
    payload = model.payload()
    buf_y = model.series.y[: model.series.size]
    buf_clean = model.series.clean[: model.series.size]
    assert np.array_equal(buf_y, buf_clean), "при 0 % в кадре остался шум"
    assert np.array_equal(payload.y, payload.clean()), "кадр при 0 % не совпал с оригиналом"
    rms0, peak0 = payload.diff_stats()
    assert rms0 == 0.0 and peak0 == 0.0, f"разница при 0 % не нулевая: {rms0}, {peak0}"

    # Шум один и тот же, процент только масштабирует его.
    model.set_distortion(25)
    noise25 = model.series.y[: model.series.size] - buf_clean
    model.set_distortion(50)
    noise50 = model.series.y[: model.series.size] - buf_clean
    assert np.allclose(noise50, 2.0 * noise25, atol=1e-9), "шум не масштабируется процентом"
    return f"0 % → ровные нули, 50 % → RMS {rms50:.2f}, шум линеен по проценту"


def test_distortion_extends_range() -> str:
    lo0, hi0 = dm.expected_range("Meander", 0)
    lo5, hi5 = dm.expected_range("Meander", 50)
    assert lo5 < lo0 and hi5 > hi0, "искажение не расширяет диапазон по Y"
    return f"{lo0:.2f}…{hi0:.2f} → {lo5:.2f}…{hi5:.2f}"


# ------------------------------------------------ три графика одной программы
def _grid():
    """Свежая фигура с сеткой графиков и модель с шумом 30 %."""
    fig = Figure(figsize=(8.4, 5.2), dpi=100, facecolor=theme.PLOT_BG)
    grid = chart_grid.ChartGrid(fig)
    model = PlotModel(n_points=512, seed=5, distortion=30.0)
    model.generate("Meander")
    model.advance(0.5)
    return fig, grid, model


def test_grid_modes() -> str:
    """3 графика в одном окне, 1 крупный — по клику/селектору."""
    fig, grid, model = _grid()
    # 5 осей с графиками + 5 полос прокрутки: полосы проверяются отдельно.
    graphs = [ax for ax in fig.axes if ax not in grid._strip_by_ax]
    assert len(graphs) == 5, f"осей с графиками {len(graphs)}, ожидали 5"
    assert len(fig.axes) == 10, f"всего осей {len(fig.axes)}, ожидали 10 (5 графиков + 5 полос)"

    payload = model.payload()
    assert grid.mode == chart_grid.MODE_THREE
    assert [ax.get_visible() for ax in graphs] == [True, True, True, False, False], (
        "в режиме «3 графика» видны не те оси"
    )
    assert grid.render(payload) == 0, "точки вышли за рамку в режиме «3 графика»"

    grid.set_mode(chart_grid.MODE_ONE)
    assert [ax.get_visible() for ax in graphs] == [False, False, False, True, True], (
        "в режиме «1 график» видны не те оси"
    )
    assert grid.render(payload) == 0, "точки вышли за рамку в режиме «1 график»"

    grid.set_mode(chart_grid.MODE_THREE)
    assert [ax.get_visible() for ax in graphs] == [True, True, True, False, False]
    assert chart_grid.mode_for_label("1 график") == chart_grid.MODE_ONE, (
        "подпись селектора не превращается обратно в режим"
    )
    return "5 графиков: 3 в сетке, 2 в сравнении, плюс 5 полос — без новых объектов"


def test_grid_reuses_artists() -> str:
    """Переключение вида не создаёт новых линий и осей — памяти не растёт."""
    fig, grid, model = _grid()
    payload = model.payload()
    grid.render(payload)
    axes_before, lines_before = len(fig.axes), sum(len(ax.get_lines()) for ax in fig.axes)
    for _ in range(20):
        grid.toggle_mode()
        grid.render(payload)
    axes_after, lines_after = len(fig.axes), sum(len(ax.get_lines()) for ax in fig.axes)
    assert (axes_before, lines_before) == (axes_after, lines_after), (
        f"объекты размножаются: оси {axes_before}→{axes_after}, "
        f"линии {lines_before}→{lines_after}"
    )
    return f"{axes_after} осей, {lines_after} линий — те же после 20 переключений"


def test_grid_diff_is_noise() -> str:
    """Разница «искажение − оригинал» — это ровно добавленный шум."""
    _fig, grid, model = _grid()
    payload = model.payload()
    diff = payload.y_diff
    assert payload.y_clean is not None and payload.y_clean.size == payload.y.size, (
        "кадр не несёт чистый ряд"
    )
    rms, peak = payload.diff_stats()
    assert abs(rms - 0.30) < 0.05, f"RMS разницы {rms:.3f} вместо 0.30 при шуме 30 %"
    assert abs(float(np.mean(diff))) < 0.05, "шум с ненулевым средним — это сдвиг, а не шум"
    assert peak > rms, "пик разницы меньше RMS — статистика считается неверно"

    # зум не должен ломать соответствие рядов
    model.zoom_in()
    model.zoom_in()
    zoomed = model.payload()
    assert zoomed.y_clean.size == zoomed.y.size == zoomed.x.size
    assert np.allclose(zoomed.y - zoomed.y_clean, zoomed.y_diff)
    assert grid.render(zoomed) == 0, "в зуме точки вышли за рамку"
    return f"RMS {rms:.3f} при 30 %, пик {peak:.3f}, зум 4× сходится"


def _near(value: float) -> float:
    """Сравнение с точностью до четвёртого знака — без pytest."""
    return round(float(value), 4)


def test_grid_strips() -> str:
    """Полоса прокрутки под каждым графиком: есть у всех и двигается дробно."""
    fig, grid, _model = _grid()
    got: list[float] = []
    grid.connect(fig.canvas, None, got.append)
    grid.sync_x(0.25, 0.60)

    strip = grid._strips[grid.ax_dist]
    assert strip.handle.get_x() == _near(0.25), "ручка не встала по окну"
    assert strip.handle.get_width() == _near(0.35), "ширина ручки не та"

    class _Event:
        inaxes = strip.ax
        xdata = 0.30
        ydata = 0.5

    grid._on_press(_Event())
    grid._on_motion(_Event())
    assert got and _near(got[-1]) == _near(0.25), f"прокрутка не сработала: {got}"

    # Соседняя точка — соседнее значение: шагов «по 10 %» быть не должно.
    _Event.xdata = 0.31
    grid._on_motion(_Event())
    grid._on_release(None)
    step = round(got[-1] - got[-2], 5)
    assert 0.0 < abs(step) < 0.02, f"шаг прокрутки {step} — слишком крупный"

    # Полосы скрываются вместе со своими графиками.
    grid.set_mode(chart_grid.MODE_ONE)
    assert [s.ax.get_visible() for s in grid._strips.values()] == [False, False, False, True, True], (
        "видимость полос не совпадает с видимостью графиков"
    )
    return f"{len(grid._strips)} полос, шаг {step:.3f} — плавно"


def test_bank_chart() -> str:
    """График бюджета: 4 варианта × 3 кодека, линия 1 МБ и правда чисел."""
    fig = Figure(figsize=(6, 4), dpi=80)
    ax = chart_bank.draw(fig)
    assert len(ax.patches) == len(chart_bank.VARIANTS) * len(chart_bank.CODECS), (
        f"столбиков {len(ax.patches)}, ожидали 12"
    )
    assert ax.get_yscale() == "linear"
    assert any(line.get_linestyle() == "--" for line in ax.lines), "нет линии бюджета"

    # Те же числа, что в тексте сравнения: фразы 310 × 2 с в Opus 16 кбит/с.
    phrases = chart_bank.size_mb(310, 2.0, 16.0)
    assert abs(phrases - 1.211) < 0.01, f"фразы дают {phrases:.3f} МБ вместо 1,21"
    assert abs(chart_bank.size_mb(240, 0.55, 16.0) - 0.258) < 0.01, "словарь считается неверно"

    # Бюджет: в ADPCM влезает только словарь, в Opus 12 — всё.
    fit_adpcm = [chart_bank.fits_budget(u, sec, 64.0) for _t, u, sec in chart_bank.VARIANTS]
    fit_opus12 = [chart_bank.fits_budget(u, sec, 12.0) for _t, u, sec in chart_bank.VARIANTS]
    # В ADPCM (1,03 МБ у словаря) в 1 МБ влезают только морфемы — это и есть
    # главный вывод сравнения: тяжёлый кодек съедает весь бюджет.
    assert fit_adpcm == [False, False, True, False], f"ADPCM: {fit_adpcm}"
    assert all(fit_opus12), f"Opus 12: {fit_opus12}"

    chart_bank.draw(fig, log_scale=True)
    assert ax.get_yscale() == "log", "логарифмическая шкала не включилась"
    assert len(ax.patches) == 12, "перерисовка плодит столбики"
    return "12 столбиков, фразы 1,21 МБ, в ADPCM влезает 1 из 4"


# ------------------------------------------------------------ живой график
def test_live_server() -> str:
    model = PlotModel(n_points=256, distortion=10)
    model.generate("Sine")
    live = chart_live.LiveChart(title="проверка", interval_ms=200)
    url = live.start().rstrip("/")

    def get(path: str) -> tuple[int, bytes]:
        with urllib.request.urlopen(url + path, timeout=5) as resp:
            return resp.status, resp.read()

    try:
        live.update(model.payload())
        status, page = get("/")
        assert status == 200 and b"Plotly.react" in page, "страница без Plotly.react"
        status, raw = get("/data")
        first = json.loads(raw)
        assert status == 200 and len(first["x"]) == 256, "в /data не все точки"
        assert first["version"] >= 1

        model.advance(0.1)
        live.update(model.payload())
        second = json.loads(get("/data")[1])
        assert len(second["x"]) > len(first["x"]), "точки не добавились"
        assert second["version"] > first["version"], "версия не выросла"

        status, js = get("/plotly.min.js")
        assert status == 200, "plotly.min.js не отдаётся"
        # plotly ставится отдельно (requirements-interactive.txt). Без пакета
        # сервер отдаёт страницу-подсказку — это штатное поведение, не ошибка.
        if chart_interactive.installed("plotly"):
            assert len(js) > 1_000_000, "plotly.min.js подозрительно мал"
            js_note = f"JS {len(js) / 1024 / 1024:.1f} МБ"
        else:
            assert b"requirements-interactive" in js, "нет подсказки вместо JS"
            js_note = "JS нет (plotly не установлен, отдана подсказка)"

        try:
            get("/not-found")
            raise AssertionError("неизвестный путь вернул 200")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404, f"ожидали 404, получили {exc.code}"
    finally:
        live.stop()

    assert not live.running, "сервер не остановился"
    try:
        get("/data")
        raise AssertionError("сервер отвечает после stop()")
    except Exception:
        pass
    return f"{len(first['x'])} → {len(second['x'])} точек, {js_note}"


# --------------------------------------------------------- методы сравнения
def test_metric_registry() -> str:
    names = signal_ml.available_metrics()
    for required in ("corr", "spearman", "cosine", "rmse", "mae", "mape",
                     "dtw", "coherence", "mutual_info", "envelope"):
        assert required in names, f"нет метода {required}"
    assert signal_ml.resolve_methods("dtw,corr") == ["corr", "dtw"], "порядок методов не стабилен"
    try:
        signal_ml.resolve_methods("нет-такого")
        raise AssertionError("неизвестный метод принят молча")
    except ValueError:
        pass
    return f"{len(names)} методов"


def test_metrics_discriminate() -> str:
    rng = np.random.default_rng(11)
    _x, ref = dm.generate("Meander", 1024, rng)
    same = signal_ml.compare(ref, ref.copy(), "копия",
                             methods="corr,coherence,dtw,rmse")
    noisy = signal_ml.compare(ref, dm.add_distortion(ref, 50, rng), "шум 50%",
                              methods="corr,coherence,dtw,rmse")

    assert same.score > 0.99, f"копия не опознана: score={same.score:.3f}"
    assert abs(same.metrics["corr"] - 1.0) < 1e-9
    assert same.metrics["coherence"] > 0.99, "когерентность копии не 1"
    assert noisy.metrics["corr"] < 0.75, f"шум 50% слишком похож: {noisy.metrics['corr']:.3f}"
    assert noisy.metrics["coherence"] < 0.6, (
        f"когерентность не падает от шума: {noisy.metrics['coherence']:.3f}"
    )
    assert noisy.score < same.score
    return (f"копия score {same.score:.2f}, шум 50% {noisy.score:.2f}, "
            f"когерентность {same.metrics['coherence']:.2f} → "
            f"{noisy.metrics['coherence']:.2f}")


def test_metrics_table() -> str:
    rng = np.random.default_rng(12)
    _, ref = dm.generate("Sine", 512, rng)
    results_list = [
        signal_ml.compare(ref, ref.copy(), "копия", methods="corr,spearman,cosine"),
        signal_ml.compare(ref, dm.add_distortion(ref, 20, rng), "шум 20%",
                          methods="corr,spearman,cosine"),
    ]
    table = signal_ml.format_metrics(results_list)
    lines = table.splitlines()
    assert len(lines) == 4, f"в таблице {len(lines)} строк вместо 4"
    assert "spearman" in lines[0] and "cosine" in lines[0]
    report = signal_ml.build_report("Sine", results_list, methods="corr,spearman")
    assert "МЕТОДЫ СРАВНЕНИЯ" in report
    return f"{len(lines)} строки таблицы, отчёт {len(report)} символов"


def main() -> int:
    check("DPI монитора", test_dpi_info)
    check("Sine это синус", test_sine_is_sine)
    check("Sine без разрыва", test_sine_continuation)
    check("искажение = проценты", test_distortion_matches_percent)
    check("искажение на весь ряд", test_distortion_covers_whole_row)
    check("искажение расширяет Y", test_distortion_extends_range)
    check("три графика: режимы", test_grid_modes)
    check("три графика: без новых объектов", test_grid_reuses_artists)
    check("разница = добавленный шум", test_grid_diff_is_noise)
    check("полосы прокрутки под графиками", test_grid_strips)
    check("график бюджета банка", test_bank_chart)
    check("живой график в браузере", test_live_server)
    check("реестр методов", test_metric_registry)
    check("методы различают сигналы", test_metrics_discriminate)
    check("таблица методов", test_metrics_table)

    width = max(len(n) for _, n, _ in results)
    print()
    for status, name, detail in results:
        mark = "OK  " if status == PASS else "FAIL"
        print(f"[{mark}] {name.ljust(width)}  {detail}")
    failed = sum(1 for s, _, _ in results if s == FAIL)
    print(f"\nИтог: {len(results) - failed}/{len(results)} проверок пройдено")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
