# ═══ chart_altair.py ════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : интерактивный график на altair (Vega-Lite) — протяжка = пан,
#              Shift+протяжка = зум в рамку; результат в HTML со спецификацией
# ЗАВИСИТ ОТ : altair, chart_model (ViewPayload)
# ИСПОЛЬЗУЮТ  : chart_interactive (фасад), module_reloader (демо-цель)
# ──────────────────────────────────────────────────────────────────────
"""Altair-вариант интерактивного графика.

Тот же контракт::

    render(payload, path, title="") -> Path

Отличие altair от двух других библиотек — принципиальное, и его лучше
называть вслух, а не прятать:

* altair не рисует график сам, он генерирует **описание** (Vega-Lite JSON),
  а рисует его JavaScript в браузере;
* колесо мыши в Vega-Lite не масштабирует — масштаб привязан к протяжке
  (`selection_interval(bind="scales")`): тянешь мышью — пан, Shift+протяжка —
  рамка зума, двойной клик — сброс;
* страница подтягивает vega/vega-lite/vega-embed с CDN, то есть для
  просмотра нужен интернет (в отличие от plotly и bokeh, где JS встроен).

Поэтому для «покрутить колесом» в проекте выбраны plotly и bokeh, а altair
оставлен как третий вариант — он честно показывает ту же модель данных в
декларативном виде.
"""

from __future__ import annotations

from pathlib import Path

LIBRARY = "altair"
TITLE = "Altair (Vega-Lite)"
HINT = "протяжка — пан, Shift+протяжка — рамка зума, двойной клик — сброс"


def _records(payload) -> list[dict]:
    """Данные в виде списка записей — формат, который понимает Vega-Lite."""
    xs = payload.x.tolist() if hasattr(payload.x, "tolist") else list(payload.x)
    ys = payload.y.tolist() if hasattr(payload.y, "tolist") else list(payload.y)
    return [{"x": float(x), "y": float(y)} for x, y in zip(xs, ys, strict=False)]


def build_chart(payload, title: str = ""):
    """Собирает объект ``alt.Chart`` — вынесено отдельно, чтобы тестировать без файлов."""
    import altair as alt

    chart = (
        alt.Chart(alt.Data(values=_records(payload)))
        .mark_line(color="#4aa3ff", strokeWidth=1.2)
        .encode(
            x=alt.X("x:Q", scale=alt.Scale(domain=list(payload.xlim), zero=False),
                    axis=alt.Axis(grid=True, title="x")),
            y=alt.Y("y:Q", scale=alt.Scale(domain=list(payload.ylim), zero=False),
                    axis=alt.Axis(grid=True, title="y")),
            tooltip=[alt.Tooltip("x:Q", format=".4f"), alt.Tooltip("y:Q", format=".4f")],
        )
        .properties(
            width=1000,
            height=620,
            title=title or f"{payload.kind} · {payload.points_visible} точек в кадре",
            background="#0f141c",
        )
        .configure_view(stroke="#2b3242")
        .configure_axis(labelColor="#9aa4b2", titleColor="#9aa4b2",
                        gridColor="#2b3242", domainColor="#5b6472")
        .configure_title(color="#e6edf3", anchor="start")
    )
    # bind="scales" — масштаб привязан к мыши: пан и рамка зума.
    zoom = alt.selection_interval(bind="scales", encodings=["x", "y"])
    return chart.add_params(zoom)


def render(payload, path: str | Path, title: str = "") -> Path:
    """Пишет HTML со спецификацией Vega-Lite и возвращает путь."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    html = build_chart(payload, title).to_html()
    out.write_text(html, encoding="utf-8")
    return out
