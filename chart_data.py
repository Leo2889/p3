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
#: ``Sine`` добавлен для наглядной проверки шума: на гладком синусе
#: наложенное искажение видно сразу, в отличие от случайного блуждания.
GRAPH_TYPES = ("Random", "Meander", "Saw", "Sine")

#: Варианты искажения в процентах — то, что выбирается в интерфейсе.
DISTORTION_CHOICES = (0, 5, 10, 20, 30, 50, 80)

#: Искажение по умолчанию: чистый сигнал.
DISTORTION_DEFAULT = 0.0

#: Сколько периодов у синуса на весь диапазон X.
SINE_PERIODS = 6.0

#: Количество точек на кадр. 4096 — компромисс: ряд выглядит плотным,
#: а кадр на 860×720 px рисуется ~40 мс на всех трёх бэкендах
#: (8 192 точки дают ~55–110 мс — заметно для интерактивного зума).
#: Меняется флагом ``--points`` без правки кода.
N_POINTS = 4096

#: Домены по X (условные единицы).
X_MIN, X_MAX = 0.0, 100.0


def distortion_sigma(percent: float) -> float:
    """Искажение в процентах → сигма шума в единицах сигнала.

    Смысл процентов прямой и проверяемый: 100 % — шум с амплитудой сигнала,
    20 % — пятая часть амплитуды. Для гладких рядов (Meander, Saw, Sine)
    амплитуда принята за 1.0, у Random она и так равна 1.0 по построению.
    """
    return max(0.0, float(percent)) / 100.0


def add_distortion(
    y: np.ndarray,
    percent: float,
    rng: np.random.Generator | None = None,
) -> np.ndarray:
    """Накладывает аддитивный гауссов шум на готовый участок сигнала."""
    sigma = distortion_sigma(percent)
    if sigma <= 0.0:
        return y
    rng = rng or np.random.default_rng()
    return y + rng.normal(0.0, sigma, y.size)


def generate(
    kind: str,
    n: int = N_POINTS,
    rng: np.random.Generator | None = None,
    distortion: float = DISTORTION_DEFAULT,
):
    """Возвращает ``(x, y)`` — два новых массива float64 длины ``n``.

    Parameters
    ----------
    kind : str
        Один из :data:`GRAPH_TYPES`.
    n : int
        Число точек (>= 64).
    rng : numpy.random.Generator | None
        Внешний генератор — чтобы можно было воспроизводить картинку.
    distortion : float
        Искажение в процентах (0…100): аддитивный шум поверх чистого сигнала.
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

    if kind == "Sine":
        # Чистый синус: гладкая кривая, на которой шум читается лучше всего —
        # видно и «толщину» линии, и отдельные выбросы.
        phase = (x - X_MIN) / (X_MAX - X_MIN) * SINE_PERIODS
        y = np.sin(2.0 * np.pi * phase)

    # ascontiguousarray: гарантирует непрерывный буфер → быстрый set_data.
    y = add_distortion(y, distortion, rng)
    return x, np.ascontiguousarray(y, dtype=np.float64)


def expected_range(kind: str, distortion: float = DISTORTION_DEFAULT) -> tuple[float, float]:
    """Теоретический диапазон значений ряда — стартовый домен по Y.

    Зачем: если домен строить только по первым точкам, то у меандра он выходит
    уже реального (например ±0.75), и первые же новые точки расширяют шкалу —
    подписи «дёргаются» на старте. Здесь диапазон известен заранее:

    * ``Random`` — нормальное распределение, ±4.5σ покрывает практически всё;
    * ``Meander`` — после ``tanh`` значения строго в [-1, 1];
    * ``Saw`` — пила по построению в [-1, 1];
    * ``Sine`` — синус по построению в [-1, 1].

    Искажение расширяет диапазон на 3σ: иначе первые же шумные точки
    вылезали бы за кадр и шкала прыгала.
    """
    sigma = distortion_sigma(distortion)
    if kind == "Random":
        return -4.5 - 3 * sigma, 4.5 + 3 * sigma
    return -1.05 - 3 * sigma, 1.05 + 3 * sigma


def describe(kind: str) -> str:
    """Человекочитаемое описание ряда — используется в подсказках UI."""
    return {
        "Random": "Гауссов шум, нулевое среднее",
        "Meander": "Случайное блуждание (меандр)",
        "Saw": "Пилообразная волна, 8 периодов",
        "Sine": "Синус, 6 периодов — лучше всего видно шум",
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

    С появлением сравнения «оригинал / искажение» в буфере два ряда:
    ``clean`` — чистый сигнал, ``y`` — он же плюс шум. Разница ``y - clean``
    и есть то искажение, которое показывает третий график.
    """

    def __init__(
        self,
        kind: str = GRAPH_TYPES[0],
        n: int = N_POINTS,
        rng: np.random.Generator | None = None,
        max_factor: int = GROWTH_MAX_FACTOR,
        distortion: float = DISTORTION_DEFAULT,
    ) -> None:
        self.kind = kind
        self.n0 = max(64, int(n))
        self.max_factor = max(1, int(max_factor))
        self.capacity = self.n0 * self.max_factor
        self.rng = rng or np.random.default_rng()
        # Искажение в процентах: относится ко всему видимому ряду сразу.
        self.distortion = max(0.0, float(distortion))

        self.x = np.empty(self.capacity, dtype=np.float64)
        #: Искажённый ряд (сигнал + шум) — то, что рисовалось до появления сравнения.
        self.y = np.empty(self.capacity, dtype=np.float64)
        #: Чистый ряд без шума — эталон для наложения и разницы.
        self.clean = np.empty(self.capacity, dtype=np.float64)
        #: Единичный шум (N(0,1)) на каждую точку. Хранится отдельно, чтобы
        #: искажение можно было менять для всего ряда, а не «дописывать» шум:
        #: y = clean + σ · noise. При 0 % шум вычитается полностью, и разница
        #: на третьем графике — ровные нули, а не остатки прежнего шума.
        self.noise = np.empty(self.capacity, dtype=np.float64)
        #: Контур громкости сказанной фразы (0…1, длина — число бинов).
        #: ``None`` — речи нет, шум ровный по всему ряду. При нём шум
        #: умножается на контур: где фраза громче, там и размах больше.
        self.envelope: np.ndarray | None = None
        self.size = 0
        self.dx = (X_MAX - X_MIN) / (self.n0 - 1)

        self._last_y = 0.0
        self._phase = 0.0
        # Фаза точки с индексом 0 текущего буфера: после прокрутки она не
        # сбрасывается, иначе на стыке Saw/Sine был бы видимый разрыв.
        self._phase_base = 0.0
        self.reset(kind)

    # ------------------------------------------------------------ создание
    def reset(self, kind: str | None = None) -> None:
        """Стартовый отрезок: ровно ``n0`` точек, как раньше."""
        if kind is not None:
            self.kind = kind
        # Сначала чистый ряд, потом шум: порядок обращений к rng тот же,
        # что и раньше, поэтому --seed даёт прежнюю картинку.
        x, clean = generate(self.kind, self.n0, self.rng, 0.0)
        self.x[: self.n0] = x
        self.clean[: self.n0] = clean
        self.noise[: self.n0] = self.rng.standard_normal(self.n0)
        self._remix(0, self.n0)
        self.size = self.n0
        self._last_y = float(clean[-1])
        self._phase = self._phase_at(self.size - 1)
        self._phase_base = 0.0

    # ------------------------------------------------------------ рост
    @property
    def full(self) -> bool:
        return self.size >= self.capacity

    def append(self, fraction: float = GROWTH_STEP) -> int:
        """Дописывает ``fraction`` от ``n0`` точек. Возвращает, сколько добавилось."""
        step = max(1, round(self.n0 * float(fraction)))
        step = min(step, self.capacity - self.size)
        if step <= 0:
            return 0

        i0 = self.size
        idx = np.arange(i0, i0 + step, dtype=np.float64)
        self.x[i0 : i0 + step] = X_MIN + idx * self.dx

        if self.kind == "Random":
            block = self.rng.standard_normal(step)

        elif self.kind == "Meander":
            # Продолжаем блуждание от последней точки; tanh держит ряд
            # в тех же пределах, что и стартовый отрезок ([-1, 1]),
            # иначе автоподгонка Y «съезжала» бы и график уползал из кадра.
            # Состояние (_last_y) ведём по чистому сигналу, а шум накладываем
            # последним — иначе искажение подмешивалось бы в само блуждание
            # и ряд уползал бы от него всё сильнее с каждым шагом.
            walk = self._last_y + np.cumsum(self.rng.standard_normal(step))
            block = np.tanh(walk)
            self._last_y = float(block[-1])

        elif self.kind == "Sine":
            phase = self._phase_base + idx * self.dx * self._periods_per_unit_sine()
            block = np.sin(2.0 * np.pi * phase)
            self._phase = float(phase[-1])

        else:  # "Saw"
            # Фаза считается от индекса, а не «накопительно»: так продолжение
            # идеально стыкуется с уже нарисованным отрезком и не даёт сдвига.
            phase = self._phase_base + idx * self.dx * self._periods_per_unit()
            frac = phase - np.floor(phase)
            block = 2.0 * frac - 1.0
            self._phase = float(phase[-1])

        # Чистый участок сохраняем отдельно: он нужен для наложения и разницы.
        # Искажение накладывается только на новый участок: то, что уже
        # нарисовано, остаётся ровно таким, каким было.
        self.clean[i0 : i0 + step] = block
        self.noise[i0 : i0 + step] = self.rng.standard_normal(step)
        self._remix(i0, i0 + step)

        self.size = i0 + step
        return step

    def _remix(self, i0: int, i1: int) -> None:
        """Записывает участок: ``y = clean + σ · noise · контур речи``.

        Речь о моменте записи: берутся те процент и контур, что заданы сейчас.
        Уже записанные точки не пересобираются — их шум остаётся таким,
        каким был в момент записи. Иначе включение искажения мгновенно
        «портило» бы весь график, включая то, что записано давно.

        Один и тот же шум масштабируется процентом, поэтому ряд ведёт себя
        предсказуемо: 0 % — чистая копия оригинала, 20 % — ровно пятая часть
        амплитуды, 200 % — вдвое больше.

        Если задан контур речи, шум дополнительно умножается на него: это
        громкость сказанного слова по позициям ряда (0 — тишина между слогами,
        1 — самый громкий слог). Процент остаётся верхней границей размаха,
        поэтому при 0 % речь ничего не добавляет: ``y`` — ровно ``clean``.
        """
        sigma = distortion_sigma(self.distortion)
        if sigma <= 0.0:
            self.y[i0:i1] = self.clean[i0:i1]
            return
        envelope = self._envelope_at(i0, i1)
        if envelope is None:
            self.y[i0:i1] = self.clean[i0:i1] + sigma * self.noise[i0:i1]
        else:
            self.y[i0:i1] = (
                self.clean[i0:i1] + sigma * self.noise[i0:i1] * envelope
            )

    def _envelope_at(self, i0: int, i1: int) -> np.ndarray | None:
        """Контур речи для индексов ``i0…i1``: фраза длиной в базовое окно.

        Фраза растянута на ``n0`` точек — столько, сколько видно в кадре при
        масштабе 1×, — и повторяется дальше. Привязано к номеру точки в
        буфере, а не к ``x``: после прокрутки ``x`` пересобирается от нуля,
        и контур «прыгал» бы по экрану.
        """
        env = self.envelope
        if env is None or env.size == 0:
            return None
        period = max(1, self.n0)
        idx = (np.arange(i0, i1, dtype=np.float64) % period) / max(1, period - 1)
        bins = np.linspace(0.0, 1.0, env.size)
        return np.interp(idx, bins, env)

    def set_voice_envelope(self, envelope) -> bool:
        """Включает/выключает контур речи как форму искажения.

        ``envelope`` — массив 0…1 (или ``None``). Возвращает True, если контур
        принят. Контур, как и процент, действует вперёд — на точки, которые
        будут записаны после него: уже записанный ряд не переписывается.
        Процент искажения при этом не меняется: 0 % так и остаётся нулём,
        а при 25 % громкость фразы решает, где шум будет полным, а где его
        почти нет.
        """
        if envelope is None:
            self.envelope = None
        else:
            arr = np.asarray(envelope, dtype=np.float64).ravel()
            if arr.size == 0 or not np.all(np.isfinite(arr)):
                return False
            self.envelope = np.clip(arr, 0.0, 1.0)
        return True

    def set_distortion(self, percent: float) -> float:
        """Меняет искажение для новых точек. Возвращает применённое значение.

        Ненулевой процент действует вперёд: так, как идёт запись, на графике
        видно, с какого места сигнал испортился, а старое остаётся как было.
        Ноль — это «выключить искажение»: он снимает шум со всего ряда, чтобы
        наложение снова совпало с оригиналом точка в точку.
        """
        value = max(0.0, min(200.0, float(percent)))
        self.distortion = value
        if value <= 0.0:
            self.y[: self.size] = self.clean[: self.size]
        return self.distortion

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
        self.clean[:keep] = self.clean[drop : self.size]
        self.x[:keep] = X_MIN + np.arange(keep, dtype=np.float64) * self.dx
        self.size = keep
        if self.kind == "Meander":
            # Состояние блуждания ведём по чистому ряду — шум в него не входит.
            self._last_y = float(self.clean[keep - 1]) if keep else 0.0
        elif self.kind == "Saw":
            self._phase_base += drop * self.dx * self._periods_per_unit()
        elif self.kind == "Sine":
            self._phase_base += drop * self.dx * self._periods_per_unit_sine()
        return drop

    # ------------------------------------------------------------ доступ
    def _periods_per_unit(self) -> float:
        return 8.0 / (X_MAX - X_MIN)

    def _periods_per_unit_sine(self) -> float:
        return SINE_PERIODS / (X_MAX - X_MIN)

    def _phase_at(self, index: int) -> float:
        return float(max(0, index) * self.dx * self._periods_per_unit())

    def x_view(self) -> np.ndarray:
        return self.x[: self.size]

    def y_view(self) -> np.ndarray:
        return self.y[: self.size]

    def clean_view(self) -> np.ndarray:
        """Срез чистого ряда — эталон для наложения и разницы."""
        return self.clean[: self.size]
