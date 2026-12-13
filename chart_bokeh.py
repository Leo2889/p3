# ═══ chart_bokeh.py ═════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : интерактивный график на bokeh — колесо = зум, перетаскивание =
#              пан, рамка = зум в область; результат в один автономный HTML
# ЗАВИСИТ ОТ : bokeh, chart_model (ViewPayload)
# ИСПОЛЬЗУЮТ  : chart_interactive (фасад), module_reloader (демо-цель)
# ──────────────────────────────────────────────────────────────────────
"""Bokeh-вариант интерактивного графика.

Тот же контракт, что у plotly::

    render(payload, path, title="") -> Path

Из трёх библиотек bokeh ближе всех к «настоящему» десктопному поведению:
``WheelZoomTool`` включён как активный инструмент колеса, ``PanTool`` тянет
график мышью, ``BoxZoomTool`` зумит в нарисованную рамку, ``ResetTool``
возвращает исходный вид. Ресурсы bokeh встраиваются в файл (``INLINE``),
поэтому HTML открывается без интернета.
"""

from __future__ import annotations

from pathlib import Path

LIBRARY = "bokeh"
TITLE = "Bokeh"
HINT = "колесо — зум, ЛКМ+протяжка — пан, рамка — зум в область, ⟲ — сброс"


def render(payload, path: str | Path, title: str = "") -> Path:
    """Пишет автономный HTML с интерактивным графиком и возвращает путь."""
    from bokeh.embed import file_html
    from bokeh.models import (
        BoxZoomTool,
        HoverTool,
        PanTool,
        ResetTool,
        WheelZoomTool,
    )
    from bokeh.plotting import figure
    from bokeh.resources import INLINE

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    wheel = WheelZoomTool()
    pan = PanTool()
    tools = [pan, wheel, BoxZoomTool(), ResetTool(), HoverTool(tooltips=[
        ("x", "@x{0.0000}"), ("y", "@y{0.0000}"),
    ])]

    plot = figure(
        width=1024,
        height=640,
        title=title or f"{payload.kind} · {payload.points_visible} точек в кадре",
        tools=tools,
        active_scroll=wheel,
        active_drag=pan,
        background_fill_color="#0f141c",
        border_fill_color="#0f141c",
        outline_line_color="#2b3242",
    )
    plot.line("x", "y", source={"x": payload.x, "y": payload.y},
              line_width=1.2, line_color="#4aa3ff", legend_label=payload.kind)
    plot.x_range.start, plot.x_range.end = payload.xlim
    plot.y_range.start, plot.y_range.end = payload.ylim
    plot.xgrid.grid_line_color = "#2b3242"
    plot.ygrid.grid_line_color = "#2b3242"
    plot.axis.axis_line_color = "#5b6472"
    plot.axis.major_label_text_color = "#9aa4b2"
    plot.title.text_color = "#e6edf3"
    plot.legend.visible = False

    html = file_html(plot, INLINE, title or f"Bokeh · {payload.kind}")
    out.write_text(html, encoding="utf-8")
    return out
