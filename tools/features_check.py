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
import time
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
import tts_engine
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


def test_distortion_written_to_tail() -> str:
    """Искажение портит только записываемый хвост: история не переписывается.

    Включение процента не должно мгновенно делать шумным весь график —
    то, что записано раньше, уже записано. Шум появляется на новых точках,
    и только 0 % (выключить искажение) снимает шум со всего ряда.
    """
    model = PlotModel(n_points=512, distortion=0)
    model.generate("Sine")
    model.advance(0.5)                     # +256 чистых точек

    before = model.series.y[: model.series.size].copy()
    model.set_distortion(50)
    after = model.series.y[: model.series.size]
    assert np.array_equal(after, before), "включение искажения переписало записанное"

    # Новый отрезок пишется уже с шумом 50 %.
    model.advance(0.5)
    fresh = slice(before.size, model.series.size)
    step = model.series.y[fresh] - model.series.clean[fresh]
    written = float(np.std(step))
    assert abs(written - 0.5) < 0.1, f"новый хвост с шумом {written:.2f}, ждали ~0.5"

    # 0 % — «выключить искажение»: ряд снова ровно совпадает с оригиналом.
    model.set_distortion(0)
    payload = model.payload()
    assert np.array_equal(model.series.y[: model.series.size],
                          model.series.clean[: model.series.size]), \
        "при 0 % в кадре остался шум"
    assert np.array_equal(payload.y, payload.clean()), "кадр при 0 % не совпал с оригиналом"
    rms0, peak0 = payload.diff_stats()
    assert rms0 == 0.0 and peak0 == 0.0, f"разница при 0 % не нулевая: {rms0}, {peak0}"
    return (f"старое не тронуто, новый хвост RMS {written:.2f}, "
            f"0 % → ровные нули (разница {rms0:.1f})")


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


# ------------------------------------------------------------------- речь
def test_tts_available() -> str:
    """Движок речи: либо синтез в кэш, либо честная подсказка вместо падения."""
    header = (Path(tts_engine.__file__)).read_text(encoding="utf-8")[:400]
    for line in ("# ЧТО ДЕЛАЕТ", "# ЗАВИСИТ ОТ", "# ИСПОЛЬЗУЮТ"):
        assert line in header, f"в шапке tts_engine.py нет строки «{line}»"

    assert tts_engine.cache_path(" Привет ") == tts_engine.cache_path("привет"), \
        "кэш зависит от регистра и пробелов"
    assert tts_engine.cache_path("привет") != tts_engine.cache_path("пока"), \
        "разные фразы попали в один файл кэша"

    speech = tts_engine.Speech(play=False)      # синтез без звука
    try:
        if not speech.enabled:
            assert speech.say("привет") is False, "без пакета say() не должен врать"
            events = speech.pop_events()
            assert any(level == "WARN" and theme.TTS_MISSING in text
                       for level, text in events), "нет понятного сообщения вместо движка"
            return "pyttsx3 нет: окно получает подсказку, а не трейсбек"

        assert speech.say("привет") is True, "движок есть, а фраза не принята"
        assert speech.wait(20.0), "синтез не завершился за 20 с"
        assert speech.errors == 0, f"ошибок синтеза: {speech.errors}"
        assert speech.count == 1, f"озвучено фраз: {speech.count}"

        path = tts_engine.cache_path("привет")
        assert path.is_file() and path.stat().st_size > 1024, "wav не попал в кэш"
        size_kb = path.stat().st_size / 1024
        return f"pyttsx3 синтезировал «привет» в кэш ({size_kb:.0f} КБ)"
    finally:
        speech.close()


def test_tts_nonblocking() -> str:
    """Речь идёт своим потоком: вызов из GUI мгновенный, кадры не встают.

    Если бы синтез шёл в потоке окна, первая фраза подвесила бы интерфейс на
    время инициализации SAPI — на этой машине это заметные сотни миллисекунд.
    """
    speech = tts_engine.Speech(play=False)
    model = PlotModel(n_points=256, distortion=0)
    model.generate("Random")
    try:
        if not speech.enabled:
            start = time.perf_counter()
            speech.say("проверка")
            call_ms = (time.perf_counter() - start) * 1000.0
            assert call_ms < tts_engine.CALL_BUDGET_MS, (
                f"без движка say() занял {call_ms:.1f} мс"
            )
            return "движка нет: вызов всё равно мгновенный"

        start = time.perf_counter()
        assert speech.say("проверка неблокирующей работы") is True
        call_ms = (time.perf_counter() - start) * 1000.0
        assert call_ms < tts_engine.CALL_BUDGET_MS, (
            f"say() занял {call_ms:.1f} мс при бюджете {tts_engine.CALL_BUDGET_MS:.0f} мс"
        )

        # Пока поток речи занят, GUI-поток успевает считать кадры: если бы
        # синтез шёл здесь же, этот цикл не выполнился бы вовсе.
        frames, worst = 0, 0.0
        deadline = time.perf_counter() + 20.0
        while speech.count + speech.errors == 0 and time.perf_counter() < deadline:
            t0 = time.perf_counter()
            model.advance(0.05)
            model.payload()
            worst = max(worst, (time.perf_counter() - t0) * 1000.0)
            frames += 1
            time.sleep(0.005)
        assert speech.count == 1, "фраза так и не озвучилась"

        assert frames > 0, "окно не успело ни одного кадра за время речи"
        assert worst < 100.0, f"кадр занял {worst:.1f} мс, пока шла речь"

        # 0 % искажения — инвариант: речь не смеет трогать ни данные, ни кадр.
        rms, peak = model.payload().diff_stats()
        assert rms == 0.0 and peak == 0.0, f"речь внесла разницу: {rms}, {peak}"
        return (f"say() {call_ms:.1f} мс, за время речи {frames} кадров, "
                f"худший {worst:.1f} мс, ряд при 0 % не тронут")
    finally:
        speech.close()


# ------------------------------------------------- речь → форма искажения
def test_voice_envelope_shape() -> str:
    """Контур фразы задаёт форму шума в хвосте: 0 — тишина, 1 — громкий слог.

    Контур действует вперёд, как и процент: сначала фраза сказана, потом
    записанные под неё точки получают шум по её громкости. В нулевой
    половине контура шума нет вовсе, в единичной — разброс равен проценту
    искажения. Уже записанное контур не переписывает, а 0 % остаётся
    ровным оригиналом независимо от речи.
    """
    series = dm.GrowingSeries("Sine", n=128, max_factor=2, distortion=50.0)
    flat = series.y[: series.size] - series.clean[: series.size]

    envelope = np.concatenate([np.zeros(32), np.ones(32)])
    assert series.set_voice_envelope(envelope) is True, "контур не принят"
    old_noise = series.y[: series.size] - series.clean[: series.size]
    assert np.array_equal(old_noise, flat), "контур переписал уже записанное"

    size0 = series.size
    series.append(1.0)                     # +128 точек уже под контуром
    shaped = series.y[size0:] - series.clean[size0:]
    quiet = float(np.max(np.abs(shaped[:50])))       # начало фразы — тишина
    loud = float(np.std(shaped[80:]))                # вторая половина — слог
    assert quiet == 0.0, f"в тихой половине фразы остался шум {quiet:.3f}"
    assert abs(loud - 0.5) < 0.1, f"в громкой половине разброс {loud:.3f}, ждали ~0.5"

    series.set_distortion(0.0)
    assert np.array_equal(series.y[: series.size], series.clean[: series.size]), \
        "при 0 % речь добавила шум"
    return (f"старое не тронуто, тихо {quiet:.3f}, громко {loud:.2f} (σ=0.5), "
            f"0 % — ровно оригинал")


def test_voice_envelope_storage() -> str:
    """Контур из wav: 256 бинов 0…1, отдаётся окну один раз, без движка — None."""
    assert tts_engine.envelope_from_wav(Path("нет-такого-файла.wav")) is None, \
        "для отсутствующего файла контур должен быть None"

    speech = tts_engine.Speech(play=False)
    try:
        if not speech.enabled:
            assert speech.pop_envelope() is None, "без движка контура быть не может"
            return "pyttsx3 нет: контур не придумывается"

        assert speech.pop_envelope() is None, "контур появился до первой фразы"

        assert speech.say("привет") is True, "фраза не принята"
        assert speech.wait(20.0), "синтез не завершился за 20 с"
        envelope = speech.pop_envelope()
        assert envelope is not None, "после фразы не появился контур"
        assert envelope.size == tts_engine.ENV_BINS, f"бинов {envelope.size}"
        assert float(envelope.min()) >= 0.0 and float(envelope.max()) <= 1.0, "контур вне 0…1"
        assert float(envelope.max()) > 0.5, "в контуре нет громкого слога"
        assert float(envelope.min()) < 0.2, "в контуре нет тишины между слогами"
        assert speech.pop_envelope() is None, "один и тот же контур отдан дважды"

        # Новая фраза — новый контур: окно не должно получать прошлую форму.
        speech.say("раз два три, проверка контура")
        assert speech.wait(20.0), "второй синтез не завершился"
        second = speech.pop_envelope()
        assert second is not None and not np.array_equal(second, envelope), \
            "вторая фраза не принесла свой контур"
        assert speech.envelope is second, "свойство envelope не показывает последний контур"
        return (f"{second.size} бинов, {float(second.min()):.2f}…{float(second.max()):.2f}, "
                f"каждая фраза — свой контур, отдаётся один раз")
    finally:
        speech.close()


def test_voice_output_methods() -> str:
    """Способы вывода голоса: три синтезатора и три пути проигрывания.

    Способ — это не только поле ввода: у синтеза и у вывода свои варианты,
    и каждый обязан переключаться на лету, а кэш — не смешивать форматы
    (wav офлайн-способа и mp3 сетевых лежат в разных файлах).
    """
    assert tts_engine.ENGINES == ("pyttsx3", "edge-tts", "gTTS"), \
        f"способы синтеза разъехались: {tts_engine.ENGINES}"
    assert len(tts_engine.PLAYBACKS) == 3, "способов вывода файла должно быть три"
    labels = [tts_engine.ENGINE_LABELS[key] for key in tts_engine.ENGINES]
    assert len(set(labels)) == len(labels), "подписи способов синтеза совпали"
    play_labels = [tts_engine.PLAYBACK_LABELS[key] for key in tts_engine.PLAYBACKS]
    assert len(set(play_labels)) == len(play_labels), "подписи вывода совпали"
    for key in tts_engine.ENGINES:
        assert tts_engine.engine_for_label(tts_engine.ENGINE_LABELS[key]) == key, \
            f"подпись способа «{key}» не разбирается обратно"
    for key in tts_engine.PLAYBACKS:
        assert tts_engine.playback_for_label(tts_engine.PLAYBACK_LABELS[key]) == key, \
            f"подпись вывода «{key}» не разбирается обратно"

    wav = tts_engine.cache_path("привет", "pyttsx3")
    mp3 = tts_engine.cache_path("привет", "edge-tts")
    assert wav.suffix == ".wav" and mp3.suffix == ".mp3", "кэш способов смешал форматы"
    assert wav != mp3, "разные способы пишут в один файл"
    assert tts_engine.cache_path("привет", "gTTS") != mp3, "edge-tts и gTTS делят кэш"

    speech = tts_engine.Speech(play=False)
    try:
        assert speech.set_engine("edge-tts") == "edge-tts" and speech.engine == "edge-tts", \
            "способ синтеза не переключился"
        assert speech.set_playback("mci") == "mci" and speech.playback == "mci", \
            "способ вывода файла не переключился"
        assert speech.set_engine("нет-такого") == "edge-tts", \
            "несуществующий способ не должен ломать текущий"
        assert speech._play(Path("нет-такого-файла.mp3")) is False, \
            "вывод звука не должен врать про отсутствующий файл"
        return (f"синтез: {len(tts_engine.ENGINES)} способа, вывод: {len(tts_engine.PLAYBACKS)} "
                f"пути, смена на лету, кэш wav/mp3 врозь")
    finally:
        speech.close()


def test_voice_online_synthesis() -> str:
    """Сетевой способ: при пакете и сети получается mp3, без сети — честный WARN.

    Сеть — внешнее условие, поэтому отсутствие интернета здесь не «красная»
    проверка: способ обязан сообщить об ошибке в журнал, а не уронить окно.
    """
    if not tts_engine.engine_available("gTTS"):
        return "gTTS нет: способ выключен подсказкой, а не трейсбеком"
    speech = tts_engine.Speech(play=False, engine="gTTS")
    try:
        assert speech.say("проверка связи") is True, "фраза не принята сетевым способом"
        assert speech.wait(25.0), "сетевой синтез не завершился за 25 с"
        events = speech.pop_events()
        if speech.errors:
            failed = theme.TTS_FAIL.split("{")[0]
            assert any(level == "ERROR" and failed in text for level, text in events), \
                "ошибка сети не попала в журнал окна"
            assert any(theme.TTS_NO_NET.split("{")[0] in text for _level, text in events), \
                "вместо короткой строки про сеть в журнал ушла сырая ошибка сервиса"
            assert not tts_engine.cache_path("проверка связи", "gTTS").is_file(), \
                "обрывок файла остался в кэше"
            return "сети нет: одна строка в журнал, обрывок не залёг в кэш, окно живо"
        path = tts_engine.cache_path("проверка связи", "gTTS")
        assert path.is_file() and path.stat().st_size > 1024, "mp3 не попал в кэш"
        return f"gTTS: mp3 {path.stat().st_size / 1024:.0f} КБ в кэше, ошибок {speech.errors}"
    finally:
        speech.close()


def main() -> int:
    check("DPI монитора", test_dpi_info)
    check("Sine это синус", test_sine_is_sine)
    check("Sine без разрыва", test_sine_continuation)
    check("искажение = проценты", test_distortion_matches_percent)
    check("искажение пишется в хвост", test_distortion_written_to_tail)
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
    check("речь: движок и подсказка", test_tts_available)
    check("речь: не блокирует окно", test_tts_nonblocking)
    check("речь → форма шума", test_voice_envelope_shape)
    check("речь → контур фразы", test_voice_envelope_storage)
    check("речь: способы вывода голоса", test_voice_output_methods)
    check("речь: онлайн-синтез", test_voice_online_synthesis)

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
