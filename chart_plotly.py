# ═══ chart_plotly.py ════════════════════════════════════════════════════
# ЧТО ДЕЛАТЬ : интерактивный график на plotly — колесо = зум, ЛКМ = рамка,
#              двойной клик = сброс; результат в один автономный HTML
# ЗАВИСИТ ОТ : plotly, chart_model (ViewPayload)
# ИСПОЛЬЗУЮТ  : chart_interactive (фасад), module_reloader (демо-цель)
# ──────────────────────────────────────────────────────────────────────
"""Plotly-вариант интерактивного графика.

Контракт модуля одинаков для всех трёх библиотек:

    render(payload, path, title="") -> Path

`payload` — кадр из :class:`chart_model.PlotModel` (видимый срез + пределы
осей), `path` — куда положить HTML. Возвращается фактический путь.

Интерактивность даёт сам plotly в браузере: ``scrollZoom`` включает зум
колесом, ``modeBar`` — панель с зумом/сбросом/сохранением в PNG. Файл
пишется с ``include_plotlyjs="inline"``, поэтому открывается офлайн,
без интернета и без локального сервера.
"""

from __future__ import annotations

from pathlib import Path

LIBRARY = "plotly"
TITLE = "Plotly"
HINT = "колесо — зум, ЛКМ — рамка выделения, двойной клик — сброс"

#: Настройки панели инструментов в браузере.
CONFIG = {
    "scrollZoom": True,
    "displaylogo": False,
    "displayModeBar": True,
    "responsive": True,
    "modeBarButtonsToRemove": ["select2d", "lasso2d"],
}


def render(payload, path: str | Path, title: str = "") -> Path:
    """Пишет автономный HTML с интерактивным графиком и возвращает путь."""
    import plotly.graph_objects as go

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    fig = go.Figure(
        go.Scattergl(
            x=payload.x,
            y=payload.y,
            mode="lines",
            line={"width": 1.2, "color": "#4aa3ff"},
            name=payload.kind,
            hovertemplate="x=%{x:.4f}<br>y=%{y:.4f}<extra></extra>",
        )
    )
    fig.update_layout(
        title=title or f"{payload.kind} · {payload.points_visible} точек в кадре",
        template="plotly_dark",
        margin={"l": 56, "r": 24, "t": 48, "b": 44},
        dragmode="zoom",
        hovermode="closest",
        uirevision=payload.kind,   # перерисовка не сбрасывает зум пользователя
    )
    fig.update_xaxes(range=list(payload.xlim), showgrid=True, gridcolor="#2b3242")
    fig.update_yaxes(range=list(payload.ylim), showgrid=True, gridcolor="#2b3242")

    fig.write_html(
        str(out),
        include_plotlyjs="inline",
        full_html=True,
        config=CONFIG,
        auto_open=False,
    )
    return out
