# ═══ signal_ml.py ═══════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : сравнивает полученный сигнал с эталоном: выравнивание по
#              сдвигу, метрики похожести, DTW, детектор отклонений, вердикт
# ЗАВИСИТ ОТ : numpy (scikit-learn — необязательно, если установлен)
# ИСПОЛЬЗУЮТ  : run.py (--ml-compare), tools/ml_check.py, ui_dashboard
# ──────────────────────────────────────────────────────────────────────
"""Сравнение «эталон против полученного».

Метрики подобраны так, чтобы отвечать на разные вопросы, а не дублировать
друг друга:

======================  =========================================================
Метрика                 Что показывает
======================  =========================================================
``lag``                 на сколько точек сигнал сдвинут относительно эталона
``corr``                форму (форма волны совпадает?), инвариантна к сдвигу
``rmse`` / ``mae``      абсолютную ошибку в единицах сигнала
``dtw``                 расстояние по динамической трансформации времени
``anomaly_share``       долю окон, выбивающихся из эталонной статистики
``score``               0…1, сводная похожесть (1 = идентичны)
======================  =========================================================

DTW реализован с полосой Сакоэ–Чибa: полный DTW на 4096 точках — это 16 млн
ячеек и секунды счёта, а полоса ``|i - j| <= band`` даёт линейную сложность
и тот же результат для сигналов без больших сдвигов.

«ML-часть» — детектор отклонений на оконных признаках: для эталона считаются
среднее и разброс средних/дисперсий по окнам, затем каждое окно полученного
сигнала проверяется робастным z-score (медиана + MAD). Если установлен
scikit-learn, дополнительно считается IsolationForest на тех же признаках —
он полезен, когда распределение окон немонотонное; без него модуль работает
полностью на numpy.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

#: Полуширина полосы DTW в точках.
DTW_BAND = 64

#: Размер окна для оконных признаков (среднее/дисперсия).
WINDOW = 64

#: Порог робастного z-score, после которого окно считается аномальным.
ANOMALY_Z = 3.5


@dataclass
class Comparison:
    """Результат сравнения одного сигнала с эталоном."""

    label: str
    lag: int = 0
    corr: float = 0.0
    rmse: float = 0.0
    mae: float = 0.0
    dtw: float = 0.0
    anomaly_share: float = 0.0
    score: float = 0.0
    verdict: str = ""
    notes: list[str] = field(default_factory=list)
    #: Все посчитанные метрики: имя → значение (см. :data:`METRICS`).
    metrics: dict[str, float] = field(default_factory=dict)

    def row(self) -> str:
        return (
            f"{self.label:<26} {self.lag:>+5} {self.corr:>7.3f} {self.rmse:>8.4f} "
            f"{self.mae:>8.4f} {self.dtw:>9.3f} {self.anomaly_share * 100:>7.1f}% "
            f"{self.score:>6.3f}  {self.verdict}"
        )


# ─────────────────────────────────────────────────────────────── утилиты
def _as_1d(signal) -> np.ndarray:
    arr = np.asarray(signal, dtype=np.float64).ravel()
    if arr.size == 0:
        raise ValueError("Пустой сигнал")
    if not np.all(np.isfinite(arr)):
        arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    return arr


def best_lag(reference: np.ndarray, signal: np.ndarray, max_lag: int | None = None) -> int:
    """Сдвиг сигнала, при котором нормированная корреляция максимальна.

    Поиск ограничен ±``max_lag`` (по умолчанию 5% длины). Без ограничения
    FFT-корреляция на случайном блуждании находит «лучший» сдвиг где угодно,
    включая полный оборот, — и выравнивание сравнивает разные куски ряда.
    """
    n = min(reference.size, signal.size)
    limit = max(8, n // 20) if max_lag is None else max(1, int(max_lag))
    limit = min(limit, n - 2)
    a = reference[:n] - reference[:n].mean()
    b = signal[:n] - signal[:n].mean()
    if not np.any(a) or not np.any(b):
        return 0

    size = 1 << int(np.ceil(np.log2(2 * n)))
    spec = np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size))
    corr = np.fft.irfft(spec, size)

    # Лаг со знаком: >0 — сигнал отстаёт, <0 — опережает.
    lags = np.arange(size)
    lags = np.where(lags > size // 2, lags - size, lags)
    mask = np.abs(lags) <= limit
    return int(lags[mask][int(np.argmax(corr[mask]))])


def aligned(reference: np.ndarray, signal: np.ndarray, lag: int) -> tuple[np.ndarray, np.ndarray]:
    """Обрезает оба сигнала так, чтобы они совпадали по времени при данном сдвиге."""
    if lag > 0:
        r, s = reference[:-lag], signal[lag:]
    elif lag < 0:
        r, s = reference[-lag:], signal[:lag]
    else:
        r, s = reference, signal
    n = min(r.size, s.size)
    return r[:n], s[:n]


def dtw_distance(reference: np.ndarray, signal: np.ndarray, band: int = DTW_BAND) -> float:
    """DTW с полосой; нормирован на длину пути."""
    r = (reference - reference.mean()) / (reference.std() or 1.0)
    s = (signal - signal.mean()) / (signal.std() or 1.0)
    n, m = r.size, s.size
    band = max(1, min(band, max(n, m)))
    inf = np.inf

    prev = np.full(m + 1, inf)
    prev[0] = 0.0
    for i in range(1, n + 1):
        cur = np.full(m + 1, inf)
        lo = max(1, i - band)
        hi = min(m, i + band)
        cost = np.abs(r[i - 1] - s[lo - 1 : hi])
        for j in range(lo, hi + 1):
            cur[j] = cost[j - lo] + min(prev[j], prev[j - 1], cur[j - 1])
        prev = cur
    path_len = max(n, m)
    return float(prev[m] / path_len) if np.isfinite(prev[m]) else float("nan")


def window_features(signal: np.ndarray, window: int = WINDOW) -> np.ndarray:
    """Признаки по окнам: (среднее, стандартное отклонение)."""
    if signal.size < window:
        window = max(4, signal.size // 2)
    count = signal.size // window
    trimmed = signal[: count * window].reshape(count, window)
    return np.column_stack([trimmed.mean(axis=1), trimmed.std(axis=1)])


def anomaly_share(reference: np.ndarray, signal: np.ndarray, window: int = WINDOW) -> tuple[float, str]:
    """Доля окон сигнала, выбивающихся из эталонной статистики."""
    ref_f = window_features(reference, window)
    sig_f = window_features(signal, window)
    if ref_f.size == 0 or sig_f.size == 0:
        return 0.0, "оконных признаков нет"

    med = np.median(ref_f, axis=0)
    mad = np.median(np.abs(ref_f - med), axis=0)
    scale = np.where(mad > 1e-12, mad * 1.4826, ref_f.std(axis=0) + 1e-12)
    z = np.abs(sig_f - med) / scale
    flags = np.any(z > ANOMALY_Z, axis=1)
    share = float(flags.mean())

    by_stats, note = share, "робастный z-score по окнам"
    try:  # необязательная ветка: если стоит scikit-learn
        from sklearn.ensemble import IsolationForest  # type: ignore

        model = IsolationForest(random_state=0, contamination="auto")
        model.fit(ref_f)
        by_forest = float((model.predict(sig_f) == -1).mean())
        note += f", IsolationForest {by_forest * 100:.0f}%"
        by_stats = max(share, by_forest)
    except Exception:  # noqa: BLE001 - sklearn может отсутствовать
        pass
    return by_stats, note


# ───────────────────────────────────────────────────────── дополнительные
#                        метрики: каждый метод отвечает на свой вопрос
# ──────────────────────────────────────────────────────────────────────
def _rankdata(values: np.ndarray) -> np.ndarray:
    """Ранги с усреднением при совпадениях (как scipy.stats.rankdata)."""
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(values.size, dtype=np.float64)
    ranks[order] = np.arange(1, values.size + 1, dtype=np.float64)
    # Совпадающие значения получают средний ранг.
    _, inverse, counts = np.unique(values, return_inverse=True, return_counts=True)
    if np.any(counts > 1):
        sums = np.zeros(counts.size, dtype=np.float64)
        np.add.at(sums, inverse, ranks)
        ranks = (sums / counts)[inverse]
    return ranks


def metric_pearson(r: np.ndarray, s: np.ndarray) -> float:
    """Линейная корреляция форм: чувствительна к форме, инвариантна к сдвигу."""
    if r.std() < 1e-12 or s.std() < 1e-12:
        return 0.0
    return float(np.clip(np.corrcoef(r, s)[0, 1], -1.0, 1.0))


def metric_spearman(r: np.ndarray, s: np.ndarray) -> float:
    """Ранговая корреляция: устойчива к выбросам и нелинейности."""
    return metric_pearson(_rankdata(r), _rankdata(s))


def metric_cosine(r: np.ndarray, s: np.ndarray) -> float:
    """Косинус угла между векторами: мера совпадения направления."""
    nr, ns = float(np.linalg.norm(r)), float(np.linalg.norm(s))
    if nr < 1e-12 or ns < 1e-12:
        return 0.0
    return float(np.clip(float(r @ s) / (nr * ns), -1.0, 1.0))


def metric_rmse(r: np.ndarray, s: np.ndarray) -> float:
    """Среднеквадратичная ошибка в единицах сигнала."""
    return float(np.sqrt(np.mean((s - r) ** 2)))


def metric_mae(r: np.ndarray, s: np.ndarray) -> float:
    """Средняя абсолютная ошибка в единицах сигнала."""
    return float(np.mean(np.abs(s - r)))


def metric_mape(r: np.ndarray, s: np.ndarray) -> float:
    """Средняя относительная ошибка, % (нули эталона заменяются на 1e-6)."""
    denom = np.maximum(np.abs(r), 1e-6)
    return float(np.mean(np.abs(s - r) / denom) * 100.0)


def metric_dtw(r: np.ndarray, s: np.ndarray) -> float:
    """DTW с полосой Сакоэ–Чиба (длинные ряды предварительно ужимаются)."""
    step = max(1, r.size // 2048)
    return dtw_distance(r[::step], s[::step])


def metric_coherence(r: np.ndarray, s: np.ndarray, segment: int | None = None) -> float:
    """Спектральная когерентность 0…1 по Уэлчу: совпадают ли частоты.

    Важно считать именно усреднение по сегментам. Для одного отрезка
    ``|X·conj(Y)|² / (|X|²·|Y|²)`` тождественно равно единице — формула
    вырождается, и метрика «врёт», показывая 1.0 даже для чужих сигналов.
    Поэтому делим ряд на сегменты с перекрытием 50 %, усредняем взаимный
    спектр и плотности мощности, и только потом берём отношение.
    """
    n = min(r.size, s.size)
    if n < 32:
        return 0.0
    seg = int(segment or max(64, min(1024, n // 4)))
    if seg > n:
        seg = n
    step = max(1, seg // 2)
    window = np.hanning(seg)

    sxy = np.zeros(seg // 2 + 1, dtype=np.complex128)
    sxx = np.zeros_like(sxy, dtype=np.float64)
    syy = np.zeros_like(sxy, dtype=np.float64)
    count = 0
    for start in range(0, n - seg + 1, step):
        a = r[start : start + seg]
        b = s[start : start + seg]
        a = (a - a.mean()) * window
        b = (b - b.mean()) * window
        fa = np.fft.rfft(a)
        fb = np.fft.rfft(b)
        sxy += fa * np.conj(fb)
        sxx += np.abs(fa) ** 2
        syy += np.abs(fb) ** 2
        count += 1
    if count == 0:
        return 0.0

    num = np.abs(sxy) ** 2
    den = sxx * syy
    mask = den > 1e-18
    if not np.any(mask):
        return 0.0
    return float(np.clip(np.mean(num[mask] / den[mask]), 0.0, 1.0))


def metric_mutual_info(r: np.ndarray, s: np.ndarray, bins: int = 24) -> float:
    """Взаимная информация, нормированная в 0…1 (1 = полная зависимость).

    Ловит нелинейную связь, которую корреляция Пирсона пропускает:
    например, сигнал, искажённый по амплитуде ступенькой.
    """
    if r.size < 16:
        return 0.0
    hist, _, _ = np.histogram2d(r, s, bins=bins)
    total = hist.sum()
    if total <= 0:
        return 0.0
    pxy = hist / total
    px = pxy.sum(axis=1, keepdims=True)
    py = pxy.sum(axis=0, keepdims=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(pxy > 0, pxy / (px @ py), 1.0)
        mi = float(np.nansum(np.where(pxy > 0, pxy * np.log(ratio), 0.0)))
    hx = float(-np.nansum(np.where(px > 0, px * np.log(px), 0.0)))
    hy = float(-np.nansum(np.where(py > 0, py * np.log(py), 0.0)))
    norm = min(hx, hy)
    return float(np.clip(mi / norm, 0.0, 1.0)) if norm > 1e-12 else 0.0


def metric_envelope(r: np.ndarray, s: np.ndarray, window: int = 32) -> float:
    """Корреляция огибающих (|сигнал| со сглаживанием).

    Показывает, совпадает ли «громкость» сигнала, даже если фаза внутри
    периода разъехалась: полезно для модулированных рядов.
    """
    window = max(2, min(window, max(2, r.size // 4)))
    kernel = np.ones(window) / window
    env_r = np.convolve(np.abs(r), kernel, mode="same")
    env_s = np.convolve(np.abs(s), kernel, mode="same")
    return metric_pearson(env_r, env_s)


#: Реестр методов сравнения: имя → функция ``(эталон, сигнал) -> float``.
METRICS: dict[str, "callable"] = {
    "corr": metric_pearson,
    "spearman": metric_spearman,
    "cosine": metric_cosine,
    "rmse": metric_rmse,
    "mae": metric_mae,
    "mape": metric_mape,
    "dtw": metric_dtw,
    "coherence": metric_coherence,
    "mutual_info": metric_mutual_info,
    "envelope": metric_envelope,
}

#: Что показывать по умолчанию (остальное — по запросу через --ml-methods).
DEFAULT_METHODS = ("corr", "spearman", "cosine", "rmse", "dtw", "coherence")


def available_metrics() -> list[str]:
    """Имена всех поддерживаемых методов сравнения."""
    return list(METRICS)


def resolve_methods(names=None) -> list[str]:
    """Принимает список/строку имён и возвращает проверенный список."""
    if not names:
        return list(DEFAULT_METHODS)
    if isinstance(names, str):
        names = [part.strip() for part in names.replace(";", ",").split(",")]
    unknown = [n for n in names if n not in METRICS]
    if unknown:
        raise ValueError(
            f"неизвестные методы {unknown}; доступны: {', '.join(METRICS)}"
        )
    # Порядок — как в реестре, чтобы таблицы были сравнимы между прогонами.
    return [name for name in METRICS if name in names]


def compute_metrics(r: np.ndarray, s: np.ndarray, methods=None) -> dict[str, float]:
    """Считает выбранные метрики на уже выровненных сигналах."""
    result: dict[str, float] = {}
    for name in resolve_methods(methods):
        try:
            result[name] = float(METRICS[name](r, s))
        except Exception:  # noqa: BLE001 — одна метрика не должна ронять отчёт
            result[name] = float("nan")
    return result


def _verdict(score: float) -> str:
    if score >= 0.95:
        return "идентичен эталону"
    if score >= 0.85:
        return "совпадает, незначительные отклонения"
    if score >= 0.65:
        return "похож, есть заметные отличия"
    if score >= 0.40:
        return "слабое совпадение"
    return "не соответствует эталону"


# ─────────────────────────────────────────────────────────────── главное
def compare(reference, signal, label: str = "полученный", methods=None) -> Comparison:
    """Сравнивает ``signal`` с эталоном ``reference`` и возвращает метрики.

    ``methods`` — какие методы из :data:`METRICS` посчитать (строка через
    запятую или список). По умолчанию :data:`DEFAULT_METHODS`.
    """
    ref = _as_1d(reference)
    sig = _as_1d(signal)

    lag = best_lag(ref, sig)
    r, s = aligned(ref, sig, lag)
    if r.size < 4:
        raise ValueError("После выравнивания осталось меньше 4 точек — сигналы несовместимы")

    diff = s - r
    rmse = float(np.sqrt(np.mean(diff ** 2)))
    mae = float(np.mean(np.abs(diff)))
    corr = float(np.corrcoef(r, s)[0, 1]) if r.std() > 1e-12 and s.std() > 1e-12 else 0.0
    corr = 0.0 if not np.isfinite(corr) else corr

    # Набор методов: DTW и остальные считаются на выровненных сигналах,
    # длинные ряды внутри metric_dtw ужимаются до 2048 точек.
    metrics = compute_metrics(r, s, methods)
    dtw = metrics.get("dtw", metric_dtw(r, s))

    share, note = anomaly_share(r, s)
    scale = float(ref.std() or 1.0)

    # Сводная похожесть: 45% форма (corr), 35% относительная ошибка, 20% DTW.
    # Ошибку нормируем не «щедро» (3σ), а по 0.5σ: иначе изменение амплитуды
    # на 20% даёт score 0.98 и вердикт «идентичен», хотя это уже другой сигнал.
    err_term = max(0.0, 1.0 - (rmse / scale) / 0.5)
    dtw_term = max(0.0, 1.0 - dtw / 1.2)
    corr_term = max(0.0, (corr + 1.0) / 2.0)
    score = float(np.clip(0.45 * corr_term + 0.35 * err_term + 0.20 * dtw_term, 0.0, 1.0))
    if share > 0.25:
        score *= 1.0 - min(0.35, share)

    # Ключевые значения дублируем в реестр, чтобы таблица методов была полной
    # даже если пользователь ограничил набор через --ml-methods.
    metrics.setdefault("corr", corr)
    metrics.setdefault("rmse", rmse)
    metrics.setdefault("mae", mae)
    metrics.setdefault("dtw", dtw)

    result = Comparison(
        label=label, lag=lag, corr=corr, rmse=rmse, mae=mae, dtw=dtw,
        anomaly_share=share, score=score, verdict=_verdict(score),
        notes=[note], metrics=metrics,
    )
    if abs(lag) > 0:
        result.notes.append(f"сигнал сдвинут на {lag:+d} точек — выровнен перед сравнением")
    return result


def format_table(results: list[Comparison]) -> str:
    head = (
        f"{'сигнал':<26} {'лаг':>5} {'corr':>7} {'rmse':>8} {'mae':>8} "
        f"{'dtw':>9} {'аном.':>8} {'score':>6}  вердикт"
    )
    return "\n".join([head, "─" * len(head)] + [r.row() for r in results])


def format_metrics(results: list[Comparison], methods=None) -> str:
    """Вторая таблица: каждая выбранная метрика отдельной колонкой.

    Нужна, когда сравнивают не «похоже ли вообще», а «какой именно метод
    что показывает»: корреляция может быть высокой, а спектральная
    когерентность — низкой, и это разные диагнозы.
    """
    names = resolve_methods(methods)
    if not names:
        return ""
    width = max(26, *(len(r.label) for r in results)) if results else 26
    head = f"{'сигнал':<{width}} " + " ".join(f"{n:>10}" for n in names)
    lines = [head, "─" * len(head)]
    for item in results:
        cells = []
        for name in names:
            value = item.metrics.get(name)
            cells.append("—".rjust(10) if value is None or not np.isfinite(value)
                         else f"{value:>10.4f}")
        lines.append(f"{item.label:<{width}} " + " ".join(cells))
    return "\n".join(lines)


METRIC_HINTS = {
    "corr": "корреляция Пирсона: совпадает ли форма",
    "spearman": "ранговая корреляция: устойчива к выбросам",
    "cosine": "косинус между векторами сигналов",
    "rmse": "среднеквадратичная ошибка, единицы сигнала",
    "mae": "средняя абсолютная ошибка, единицы сигнала",
    "mape": "средняя относительная ошибка, %",
    "dtw": "DTW с полосой: расстояние с растяжением времени",
    "coherence": "спектральная когерентность 0…1: общие частоты",
    "mutual_info": "взаимная информация 0…1: любая, в т.ч. нелинейная связь",
    "envelope": "корреляция огибающих: совпадает ли амплитуда",
}


def build_report(reference_label: str, results: list[Comparison], methods=None) -> str:
    """Текстовый отчёт по всем сравнениям — пишется рядом с остальными логами."""
    names = resolve_methods(methods)
    lines = [
        "СРАВНЕНИЕ С ЭТАЛОНОМ",
        "─" * 78,
        f"Эталон: {reference_label}",
        "",
        format_table(results),
        "",
        "МЕТОДЫ СРАВНЕНИЯ",
        format_metrics(results, names),
        "",
        "Как читать:",
        "  corr  — корреляция форм после выравнивания (1.0 = форма та же);",
        "  lag   — сдвиг в точках, который был скомпенсирован;",
        "  dtw   — расстояние по динамической трансформации времени;",
        "  аном. — доля окон, выбивающихся из статистики эталона;",
        "  score — сводная похожесть 0…1 (0.95+ = идентичен).",
        "",
        "Методы:",
    ]
    lines += [f"  {name:<12} — {METRIC_HINTS.get(name, '')}" for name in names]
    lines += ["", "Примечания:"]
    for item in results:
        detail = "; ".join(item.notes) if item.notes else "—"
        lines.append(f"  {item.label:<26} {detail}")
    return "\n".join(lines)
