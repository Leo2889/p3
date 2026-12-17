# ═══ chart_model.py ══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : ряд данных, окно просмотра и пределы осей; вид не зависит от кадров
# ЗАВИСИТ ОТ : chart_data, signals
# ИСПОЛЬЗУЮТ  : session_controller, интерактивные графики, ui_scope
# ──────────────────────────────────────────────────────────────────────
"""Модель графика: данные, окно просмотра (зум) и жёсткие границы кадра.

Два инварианта, и они важнее любых украшений:

1. **Все точки кадра лежат внутри ``(xlim, ylim)``.** Пределы считаются так,
   чтобы данные физически не могли выйти за рамку.
2. **Вид не зависит от обновления данных.** Пределы берутся от *полного*
   домена (``x_domain``, ``y_domain``) и зума, а не от текущего среза данных.
   Поэтому подписи делений не «прыгают», а зум не сбрасывается на новом кадре —
   именно этого не хватало в первых версиях.

Домен по X — вся ёмкость буфера (``4 × n`` точек), поэтому линия растёт слева
направо по неподвижной сетке. Домен по Y фиксируется по стартовым данным и
только расширяется, если новые точки вышли за него: сужение сдвигало бы шкалу.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

import chart_data as data_mod
from signals import Signal

#: Во сколько раз окно просмотра сокращается за один шаг ZOOM IN.
ZOOM_FACTOR = 2.0

#: Максимум шагов зума.
MAX_ZOOM_STEPS = 14

#: Минимальная ширина окна в точках — защита от «зума в один пиксель».
MIN_WINDOW_POINTS = 64

#: Отступ по Y (доля размаха), чтобы линия не касалась рамки.
Y_PADDING = 0.06


@dataclass(frozen=True)
class ViewPayload:
    """Готовый к отрисовке кадр: видимый срез данных + стабильные пределы осей.

    ``y`` — искажённый сигнал (как и раньше: его получают живой график,
    plotly/bokeh/altair и методы сравнения). ``y_clean`` — тот же участок без
    шума: он нужен, чтобы наложить оригинал и искажение друг на друга и
    показать их разницу. Поле необязательное, чтобы старый код, создающий
    кадр без него, продолжал работать.
    """

    kind: str
    x: np.ndarray
    y: np.ndarray
    xlim: tuple[float, float]
    ylim: tuple[float, float]
    points_total: int
    points_visible: int
    zoom_steps: int
    distortion: float = 0.0
    y_clean: np.ndarray | None = None
    #: Искажение повторяет громкость сказанной фразы (контур речи включён).
    voice: bool = False

    @property
    def zoom_label(self) -> str:
        return "1×" if self.zoom_steps == 0 else f"{ZOOM_FACTOR ** self.zoom_steps:.0f}×"

    @property
    def distortion_label(self) -> str:
        tail = " по речи" if self.voice else ""
        return f"искажение {self.distortion:.0f}%{tail}"

    def clean(self) -> np.ndarray:
        """Чистый сигнал; если кадр его не несёт — сам сигнал (нулевой шум)."""
        if self.y_clean is None or self.y_clean.size != self.y.size:
            return self.y
        return self.y_clean

    @property
    def y_diff(self) -> np.ndarray:
        """Разница «искажение − оригинал»: то, что добавил шум."""
        return self.y - self.clean()

    def diff_stats(self) -> tuple[float, float]:
        """``(RMS, пик)`` разницы — по ним видно, насколько сигнал испорчен."""
        diff = self.y_diff
        if diff.size == 0:
            return 0.0, 0.0
        return float(np.sqrt(np.mean(diff * diff))), float(np.max(np.abs(diff)))


class PlotModel:
    """Данные + окно просмотра. Один экземпляр на окно приложения."""

    def __init__(
        self,
        n_points: int = data_mod.N_POINTS,
        seed: int | None = None,
        max_factor: int = data_mod.GROWTH_MAX_FACTOR,
        distortion: float = data_mod.DISTORTION_DEFAULT,
    ) -> None:
        self.n_points = int(n_points)
        self.rng = np.random.default_rng(seed)
        #: Искажение в процентах — общее для всего ряда, меняется на лету.
        self.distortion = max(0.0, float(distortion))

        self.data_changed = Signal("data_changed")   # (ViewPayload)
        self.view_changed = Signal("view_changed")   # (ViewPayload)

        self.kind: str = data_mod.GRAPH_TYPES[0]
        # Буфер выделяется один раз; рост = запись в свободный хвост.
        self.series = data_mod.GrowingSeries(
            self.kind, self.n_points, self.rng, max_factor, self.distortion
        )
        self._sync_views()

        # Полный домен по X — постоянный: он задан ёмкостью буфера, а не данными.
        self.x_domain: tuple[float, float] = (
            data_mod.X_MIN,
            data_mod.X_MIN + (self.series.capacity - 1) * self.series.dx,
        )
        # Домен по Y: берём теоретический диапазон генератора (чтобы шкала не
        # расширялась на первых же новых точках) и расширяем под фактические данные.
        self.y_domain: tuple[float, float] = self._merge_domain(
            data_mod.expected_range(self.kind, self.distortion), self._domain_from(self._y)
        )

        # Окно просмотра в долях домена: центр по X и по Y, плюс зум.
        # Это состояние НЕ меняется при приходе новых точек — иначе зум «слетал».
        # Окно в абсолютных координатах; None → «весь ряд» (зум 1×).
        self._xview: tuple[float, float] | None = None
        self._yview: tuple[float, float] | None = None
        self.zoom_steps: int = 0

        # Камера идёт за концом линии. Ручная прокрутка выключает следование,
        # иначе посмотреть историю было бы невозможно: окно тут же уехало бы.
        self.follow: bool = True

    # ------------------------------------------------------------- данные
    def _sync_views(self) -> None:
        """Срезы-виды на заполненную часть буфера (без копирования)."""
        self._x = self.series.x_view()
        self._y = self.series.y_view()
        # Чистый ряд для наложения и разницы — тот же участок индексов.
        self._clean = self.series.clean_view()

    @staticmethod
    def _domain_from(values: np.ndarray) -> tuple[float, float]:
        lo = float(np.min(values))
        hi = float(np.max(values))
        span = hi - lo
        if span < 1e-9:                    # плоский ряд — искусственный зазор
            span = 1.0 if abs(hi) < 1.0 else abs(hi) * 0.1
            lo -= span / 2.0
            hi += span / 2.0
            span = hi - lo
        pad = span * Y_PADDING
        return lo - pad, hi + pad

    @staticmethod
    def _merge_domain(a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
        """Наименьший домен, покрывающий оба."""
        return min(a[0], b[0]), max(a[1], b[1])

    def _widen_y_domain(self) -> bool:
        """Расширяет домен по Y, если данные вышли за него. Сужения нет."""
        lo, hi = float(np.min(self._y)), float(np.max(self._y))
        d0, d1 = self.y_domain
        pad = (d1 - d0) * Y_PADDING
        changed = False
        if lo < d0:
            d0 = lo - pad
            changed = True
        if hi > d1:
            d1 = hi + pad
            changed = True
        if changed:
            self.y_domain = (d0, d1)
        return changed

    def generate(self, kind: str | None = None) -> ViewPayload:
        """Новый ряд (кнопка «Показать график»).

        Это осознанная замена данных: домен по Y пересчитывается, зум и центр
        окна сохраняются.
        """
        if kind is not None:
            self.kind = kind
        self.series.reset(self.kind)
        self._sync_views()
        self.y_domain = self._merge_domain(
            data_mod.expected_range(self.kind, self.distortion), self._domain_from(self._y)
        )
        payload = self.payload()
        self.data_changed.emit(payload)
        return payload

    def set_distortion(self, percent: float) -> ViewPayload:
        """Меняет искажение в процентах, не переписывая историю.

        Уже нарисованные точки остаются такими, какими были: шум появляется
        на новых. Это видно на графике — линия меняет «толщину» с этого места,
        и сразу понятно, откуда началось ухудшение сигнала. Ноль — отдельный
        случай: он снимает уже записанный шум целиком.
        """
        self.distortion = self.series.set_distortion(percent)
        # Диапазон по Y расширяем под новый размах шума, но не сужаем:
        # иначе шкала «дёргалась» бы при каждом изменении искажения.
        self.y_domain = self._merge_domain(
            self.y_domain, data_mod.expected_range(self.kind, self.distortion)
        )
        return self._emit_view()

    def set_voice_envelope(self, envelope) -> ViewPayload:
        """Отдаёт форме искажения контур громкости сказанной фразы.

        Процент не трогаем: речь лишь решает, где шум будет полным, а где
        почти нулевым. Контур действует вперёд, на записываемый хвост, —
        записанное не переписывается. ``None`` — дальше шум ровный.
        """
        self.series.set_voice_envelope(envelope)
        return self._emit_view()

    def advance(self, fraction: float = data_mod.GROWTH_STEP) -> ViewPayload | None:
        """Дописывает точки в конец ряда. Перегенерации нет никогда.

        Когда буфер заполнен, старые точки прокручиваются за левый край
        (``GrowingSeries.roll``), а новые дописываются справа: график едет
        дальше, память остаётся на месте.
        """
        if self.series.full:
            # Освобождаем ~10% буфера; хватает на несколько шагов вперёд.
            self.series.roll(max(1, int(self.series.capacity * 0.10)))
            self._sync_views()

        added = self.series.append(fraction)
        if added <= 0:
            return None
        self._sync_views()
        self._widen_y_domain()
        if self.follow and self._xview is not None:
            self._follow_edge()
        payload = self.payload()
        self.data_changed.emit(payload)
        return payload

    def _follow_edge(self) -> None:
        """Придвигает окно к последней точке: камера смотрит на новый участок."""
        if self._xview is None or self._x.size == 0:
            return
        x0, x1 = self._xview
        span = max(x1 - x0, self._min_span())
        right = float(self._x[-1])
        self._xview = (right - span, right)

    @property
    def grown(self) -> bool:
        return self._x.size > self.n_points

    @property
    def capacity_reached(self) -> bool:
        return self.series.full

    # --------------------------------------------------------------- зум
    def _data_span(self) -> tuple[float, float]:
        """Текущий диапазон данных по X — от первой точки до последней."""
        if self._x.size == 0:
            return data_mod.X_MIN, data_mod.X_MIN + self.n_points * self.series.dx
        return float(self._x[0]), float(self._x[-1])

    def _min_span(self) -> float:
        """Минимальная ширина окна — 64 точки данных."""
        return MIN_WINDOW_POINTS * self.series.dx

    @property
    def zoomed(self) -> bool:
        return self._xview is not None

    def x_window(self) -> tuple[float, float]:
        """Окно по X.

        При зуме 1× — весь ряд (данные растут, шкала едет вместе с ними).
        При зуме — зафиксированный в координатах участок: новые точки его не
        сдвигают, двигаете его вы — колесом, мышью или полосой прокрутки.
        """
        if self._xview is None:
            return self._data_span()
        d0, d1 = self._data_span()
        lo, hi = self._xview
        span = min(max(hi - lo, self._min_span()), max(d1 - d0, self._min_span()))
        lo = min(max(lo, d0), max(d0, d1 - span))
        return lo, lo + span

    def y_window(self) -> tuple[float, float]:
        """Окно по Y: либо весь домен, либо зафиксированный участок."""
        if self._yview is None:
            return self.y_domain
        d0, d1 = self.y_domain
        lo, hi = self._yview
        span = min(hi - lo, d1 - d0)
        lo = min(max(lo, d0), d1 - span)
        return lo, lo + span

    def view_frac(self, axis: str = "x") -> tuple[float, float]:
        """Положение окна в долях диапазона — то, что показывают скроллбары."""
        if axis == "x":
            d0, d1 = self._data_span()
            w0, w1 = self.x_window()
        else:
            d0, d1 = self.y_domain
            w0, w1 = self.y_window()
        total = d1 - d0
        if total <= 0:
            return 0.0, 1.0
        span = min(1.0, (w1 - w0) / total)
        lo = min(max((w0 - d0) / total, 0.0), 1.0 - span)
        return lo, lo + span

    def set_view_frac(self, axis: str, lo: float) -> ViewPayload:
        """Прокрутка: ставит окно так, чтобы его край был в доле ``lo``.

        Данные при этом не трогаются вообще — двигается только окно.
        """
        lo = float(lo)
        if axis == "x":
            d0, d1 = self._data_span()
        else:
            d0, d1 = self.y_domain
        total = d1 - d0
        if total <= 0:
            return self.payload()

        span_frac = self.view_frac(axis)[1] - self.view_frac(axis)[0]
        span = max(span_frac * total, self._min_span() if axis == "x" else total * 0.01)
        lo = min(max(lo, 0.0), max(0.0, 1.0 - span / total))
        new_lo = d0 + lo * total
        window = (new_lo, new_lo + span)

        # Ручная прокрутка означает «я смотрю историю» — следование выключаем.
        self.follow = False
        if axis == "x":
            self._xview = window if self.zoomed else None
        else:
            self._yview = window if (window[1] - window[0]) < total - 1e-9 else None
        return self._emit_view()

    def zoom_in(self) -> ViewPayload | None:
        if self.zoom_steps >= MAX_ZOOM_STEPS:
            return None
        x0, x1 = self.x_window()
        y0, y1 = self.y_window()
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        span_x = max((x1 - x0) / ZOOM_FACTOR, self._min_span())
        span_y = max((y1 - y0) / ZOOM_FACTOR, (self.y_domain[1] - self.y_domain[0]) * 0.01)
        self._xview = (cx - span_x / 2.0, cx + span_x / 2.0)
        self._yview = (cy - span_y / 2.0, cy + span_y / 2.0)
        self.zoom_steps += 1
        return self._emit_view()

    def zoom_out(self) -> ViewPayload | None:
        if self.zoom_steps <= 0:
            return None
        self.zoom_steps -= 1
        if self.zoom_steps == 0:
            self._xview = None
            self._yview = None
            return self._emit_view()

        x0, x1 = self.x_window()
        y0, y1 = self.y_window()
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        span_x = (x1 - x0) * ZOOM_FACTOR
        span_y = (y1 - y0) * ZOOM_FACTOR
        self._xview = (cx - span_x / 2.0, cx + span_x / 2.0)
        self._yview = (cy - span_y / 2.0, cy + span_y / 2.0)
        return self._emit_view()

    def reset_zoom(self, emit: bool = True) -> ViewPayload | None:
        if self.zoom_steps == 0 and self._xview is None and self._yview is None:
            return None
        self.zoom_steps = 0
        self._xview = None
        self._yview = None
        return self._emit_view() if emit else None

    # ------------------------------------------------------------ кадр
    def _visible_indices(self, x0: float, x1: float) -> tuple[int, int]:
        """Индексы [i0, i1) точек, попавших в окно. Всегда внутри массива."""
        n = self._x.size
        i0 = int(np.searchsorted(self._x, x0, side="left"))
        i1 = int(np.searchsorted(self._x, x1, side="right"))
        i0 = max(0, min(i0, n - 1))
        i1 = max(i0 + 1, min(i1, n))
        return i0, i1

    def payload(self) -> ViewPayload:
        """Видимый срез + пределы осей."""
        x0, x1 = self.x_window()
        i0, i1 = self._visible_indices(x0, x1)
        xv = self._x[i0:i1]
        yv = self._y[i0:i1]
        cv = self._clean[i0:i1]

        y0, y1 = self.y_window()

        # Данные обязаны быть внутри кадра: если окно по Y сдвинули в сторону,
        # расширяем его до данных, иначе линия «уйдёт» за рамку. Проверяем оба
        # ряда: наложение рисует и оригинал, и искажение на одних осях.
        if yv.size:
            lo = float(min(np.min(yv), np.min(cv)))
            hi = float(max(np.max(yv), np.max(cv)))
            guard = (self.y_domain[1] - self.y_domain[0]) * 0.005
            if lo < y0:
                y0 = lo - guard
            if hi > y1:
                y1 = hi + guard

        return ViewPayload(
            kind=self.kind,
            x=xv,
            y=yv,
            xlim=(x0, x1),
            ylim=(y0, y1),
            points_total=int(self._x.size),
            points_visible=int(xv.size),
            zoom_steps=self.zoom_steps,
            distortion=self.distortion,
            y_clean=cv,
            voice=self.series.envelope is not None,
        )

    def _emit_view(self) -> ViewPayload:
        payload = self.payload()
        self.view_changed.emit(payload)
        return payload
