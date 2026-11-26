# ═══ chart_data.py ═══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : генераторы данных Random / Meander / Saw и описания типов
# ЗАВИСИТ ОТ : numpy
# ИСПОЛЬЗУЮТ  : chart_model, cli_options, окна
# ──────────────────────────────────────────────────────────────────────
"""Генераторы тестовых рядов.

Ключевая идея для 1-часового теста: массив данных фиксированной длины
(``N_POINTS``) создаётся один раз на кадр и полностью заменяется новым.
Никакого накопления в списках, никаких ``append`` в цикле — только
векторизованные операции NumPy, которые возвращают новый буфер, а старый
освобождает сборщик мусора. Это исключает рост памяти от самих данных.
"""

from __future__ import annotations

import numpy as np

#: Идентичные для всех трёх приложений типы графиков.
GRAPH_TYPES = ("Random", "Meander", "Saw")

#: Количество точек на кадр. 4096 — компромисс: ряд выглядит плотным,
#: а кадр на 860×720 px рисуется ~40 мс на всех трёх бэкендах
#: (8 192 точки дают ~55–110 мс — заметно для интерактивного зума).
#: Меняется флагом ``--points`` без правки кода.
N_POINTS = 4096

#: Домены по X (условные единицы).
X_MIN, X_MAX = 0.0, 100.0


def generate(kind: str, n: int = N_POINTS, rng: np.random.Generator | None = None):
    """Возвращает ``(x, y)`` — два новых массива float64 длины ``n``.

    Parameters
    ----------
    kind : str
        Один из :data:`GRAPH_TYPES`.
    n : int
        Число точек (>= 64).
    rng : numpy.random.Generator | None
        Внешний генератор — чтобы можно было воспроизводить картинку.
    """
    if kind not in GRAPH_TYPES:
        raise ValueError(f"Неизвестный тип графика: {kind!r}")
    n = max(64, int(n))
    rng = rng or np.random.default_rng()

    # x — равномерная сетка, создаётся заново (старый буфер уходит в GC).
    x = np.linspace(X_MIN, X_MAX, n, dtype=np.float64)

    if kind == "Random":
        # Чистый гауссов шум: ноль тренда, постоянная дисперсия.
        y = rng.standard_normal(n)

    elif kind == "Meander":
        # Случайное блуждание: кумулятивная сумма шагов, нормировка в [-1, 1].
        walk = np.cumsum(rng.standard_normal(n))
        walk -= walk.mean()
        peak = np.max(np.abs(walk)) or 1.0
        y = walk / peak

    else:  # "Saw"
        # Пилообразная волна: 8 периодов на весь диапазон X.
        periods = 8.0
        phase = (x - X_MIN) / (X_MAX - X_MIN) * periods
        y = 2.0 * (phase - np.floor(phase)) - 1.0

    # ascontiguousarray: гарантирует непрерывный буфер → быстрый set_data.
    return x, np.ascontiguousarray(y, dtype=np.float64)


def expected_range(kind: str) -> tuple[float, float]:
    """Теоретический диапазон значений ряда — стартовый домен по Y.

    Зачем: если домен строить только по первым точкам, то у меандра он выходит
    уже реального (например ±0.75), и первые же новые точки расширяют шкалу —
    подписи «дёргаются» на старте. Здесь диапазон известен заранее:

    * ``Random`` — нормальное распределение, ±4.5σ покрывает практически всё;
    * ``Meander`` — после ``tanh`` значения строго в [-1, 1];
    * ``Saw`` — пила по построению в [-1, 1].
    """
    if kind == "Random":
        return -4.5, 4.5
    return -1.05, 1.05


def describe(kind: str) -> str:
    """Человекочитаемое описание ряда — используется в подсказках UI."""
    return {
        "Random": "Гауссов шум, нулевое среднее",
        "Meander": "Случайное блуждание (меандр)",
        "Saw": "Пилообразная волна, 8 периодов",
    }.get(kind, kind)


# ──────────────────────────────────────────────────────────────────────
#  Растущий ряд: дописываем точки вместо полной перерисовки
# ──────────────────────────────────────────────────────────────────────
#: Сколько процентов от исходной длины добавляется за один шаг роста.
GROWTH_STEP = 0.07

#: Во сколько раз можно вырасти относительно стартовой длины.
#: 4096 × 4 = 16 384 точки — дальше кадр начинает стоить дороже, чем даёт
#: информацию, и час стресса превратился бы в рост памяти «из самих данных».
GROWTH_MAX_FACTOR = 4


class GrowingSeries:
    """Ряд фиксированной ёмкости, который умеет дописывать точки в конец.

    Зачем не ``np.append``: буфер выделяется один раз (ёмкость = ``n * factor``),
    новые точки пишутся в готовое место, а в matplotlib уходит **срез-вид**
    ``buf[:size]``. Поэтому:

    * старые точки не пересоздаются и не теряются — линия продолжается;
    * ``set_data`` получает непрерывный буфер без копирования;
    * число аллокаций на кадр равно нулю, память не «пилит» вверх.

    Продолжение сигнала стыкуется с последним значением (меандр идёт от
    ``y[-1]``, пила продолжает фазу), поэтому разрывов в линии нет.
    """

    def __init__(
        self,
        kind: str = GRAPH_TYPES[0],
        n: int = N_POINTS,
        rng: np.random.Generator | None = None,
        max_factor: int = GROWTH_MAX_FACTOR,
    ) -> None:
        self.kind = kind
        self.n0 = max(64, int(n))
        self.max_factor = max(1, int(max_factor))
        self.capacity = self.n0 * self.max_factor
        self.rng = rng or np.random.default_rng()

        self.x = np.empty(self.capacity, dtype=np.float64)
        self.y = np.empty(self.capacity, dtype=np.float64)
        self.size = 0
        self.dx = (X_MAX - X_MIN) / (self.n0 - 1)

        self._last_y = 0.0
        self._phase = 0.0
        self.reset(kind)

    # ------------------------------------------------------------ создание
    def reset(self, kind: str | None = None) -> None:
        """Стартовый отрезок: ровно ``n0`` точек, как раньше."""
        if kind is not None:
            self.kind = kind
        x, y = generate(self.kind, self.n0, self.rng)
        self.x[: self.n0] = x
        self.y[: self.n0] = y
        self.size = self.n0
        self._last_y = float(y[-1])
        self._phase = self._phase_at(self.size - 1)

    # ------------------------------------------------------------ рост
    @property
    def full(self) -> bool:
        return self.size >= self.capacity

    def append(self, fraction: float = GROWTH_STEP) -> int:
        """Дописывает ``fraction`` от ``n0`` точек. Возвращает, сколько добавилось."""
        step = max(1, int(round(self.n0 * float(fraction))))
        step = min(step, self.capacity - self.size)
        if step <= 0:
            return 0

        i0 = self.size
        idx = np.arange(i0, i0 + step, dtype=np.float64)
        self.x[i0 : i0 + step] = X_MIN + idx * self.dx

        if self.kind == "Random":
            self.y[i0 : i0 + step] = self.rng.standard_normal(step)

        elif self.kind == "Meander":
            # Продолжаем блуждание от последней точки; tanh держит ряд
            # в тех же пределах, что и стартовый отрезок ([-1, 1]),
            # иначе автоподгонка Y «съезжала» бы и график уползал из кадра.
            walk = self._last_y + np.cumsum(self.rng.standard_normal(step))
            block = np.tanh(walk)
            self.y[i0 : i0 + step] = block
            self._last_y = float(block[-1])

        else:  # "Saw"
            # Фаза считается от индекса, а не «накопительно»: так продолжение
            # идеально стыкуется с уже нарисованным отрезком и не даёт сдвига.
            phase = idx * self.dx * self._periods_per_unit()
            frac = phase - np.floor(phase)
            self.y[i0 : i0 + step] = 2.0 * frac - 1.0
            self._phase = float(phase[-1])

        self.size = i0 + step
        return step

    def roll(self, drop: int) -> int:
        """Сдвигает содержимое буфера влево, освобождая место справа.

        Это и есть «прокрутка»: старые точки уходят за левый край, а не
        пересоздаются. Память при этом не растёт — буфер тот же самый.
        """
        drop = int(drop)
        if drop <= 0 or drop >= self.size:
            return 0
        keep = self.size - drop
        # y сдвигаем, x пересобираем как обычную сетку от нуля: иначе после
        # сдвига значения уехали бы вправо и вышли за домен.
        self.y[:keep] = self.y[drop : self.size]
        self.x[:keep] = X_MIN + np.arange(keep, dtype=np.float64) * self.dx
        self.size = keep
        if self.kind == "Meander":
            self._last_y = float(self.y[keep - 1]) if keep else 0.0
        return drop

    # ------------------------------------------------------------ доступ
    def _periods_per_unit(self) -> float:
        return 8.0 / (X_MAX - X_MIN)

    def _phase_at(self, index: int) -> float:
        return float(max(0, index) * self.dx * self._periods_per_unit())

    def x_view(self) -> np.ndarray:
        return self.x[: self.size]

    def y_view(self) -> np.ndarray:
        return self.y[: self.size]
