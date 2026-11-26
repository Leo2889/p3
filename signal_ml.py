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
def compare(reference, signal, label: str = "полученный") -> Comparison:
    """Сравнивает ``signal`` с эталоном ``reference`` и возвращает метрики."""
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

    # Сначала ужимаем длинные ряды: DTW на 16 тыс. точек не нужен для оценки.
    step = max(1, r.size // 2048)
    dtw = dtw_distance(r[::step], s[::step])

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

    result = Comparison(
        label=label, lag=lag, corr=corr, rmse=rmse, mae=mae, dtw=dtw,
        anomaly_share=share, score=score, verdict=_verdict(score),
        notes=[note],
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


def build_report(reference_label: str, results: list[Comparison]) -> str:
    """Текстовый отчёт по всем сравнениям — пишется рядом с остальными логами."""
    lines = [
        "СРАВНЕНИЕ С ЭТАЛОНОМ",
        "─" * 78,
        f"Эталон: {reference_label}",
        "",
        format_table(results),
        "",
        "Как читать:",
        "  corr  — корреляция форм после выравнивания (1.0 = форма та же);",
        "  lag   — сдвиг в точках, который был скомпенсирован;",
        "  dtw   — расстояние по динамической трансформации времени;",
        "  аном. — доля окон, выбивающихся из статистики эталона;",
        "  score — сводная похожесть 0…1 (0.95+ = идентичен).",
        "",
        "Примечания:",
    ]
    for item in results:
        detail = "; ".join(item.notes) if item.notes else "—"
        lines.append(f"  {item.label:<26} {detail}")
    return "\n".join(lines)
