# ═══ chart_live.py ═══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : живой график в браузере — локальный сервер + страница на plotly,
#              которая сама подтягивает новые точки, пока окно их рисует
# ЗАВИСИТ ОТ : numpy, plotly (только для JS-файла), chart_model.ViewPayload
# ИСПОЛЬЗУЮТ  : ui_tk, ui_qt, ui_wx, ui_launcher, run.py (--live)
# ──────────────────────────────────────────────────────────────────────
"""Живой график в браузере.

Обычный интерактивный HTML — это снимок: он открылся и застыл. Здесь другой
режим: программа поднимает HTTP-сервер на ``127.0.0.1`` со случайным портом,
страница раз в ``interval_ms`` забирает ``/data`` и обновляет линию через
``Plotly.react``. Браузер открывается **один раз**, дальше график растёт сам.

Почему так, а не «перегенерировать файл и переоткрывать»:

* переоткрытие вкладки каждый кадр — это мигание и потеря зума;
* у сервера нет записи HTML на диск, поэтому 4 000 кадров не оставят
  4 000 файлов в ``logs/``;
* ``uirevision`` в layout не даёт plotly сбросить зум и панораму, которые
  пользователь выставил руками, — то же правило, что и в окне программы.

Файл ``plotly.min.js`` отдаётся с этого же сервера из установленного пакета,
поэтому страница работает без интернета.
"""

from __future__ import annotations

import json
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
from loguru import logger

#: Сколько миллионов символов JS держим в памяти после первого запроса.
_PLOTLY_JS: bytes | None = None

#: Что отдать вместо plotly.min.js, если пакета нет: страница скажет об этом сама.
_NO_PLOTLY_JS = """document.addEventListener("DOMContentLoaded", function () {
  document.body.innerHTML =
    '<pre style="color:#e6e9ef;background:#0f141b;font:14px monospace;padding:24px">' +
    'plotly не установлен, поэтому график не нарисовать.\\n\\n' +
    'Поставьте интерактивные библиотеки:\\n' +
    '    python -m pip install -r requirements-interactive.txt</pre>';
});"""


def _plotly_js() -> bytes:
    """Файл plotly.min.js из установленного пакета (кешируется).

    plotly теперь ставится отдельно (``requirements-interactive.txt``), поэтому
    пакета может не быть. Тогда отдаём короткий скрипт с объяснением: страница
    откроется и скажет, чего не хватает, вместо пустого экрана.
    """
    global _PLOTLY_JS
    if _PLOTLY_JS is None:
        try:
            from plotly.offline import get_plotlyjs
        except ImportError:
            _PLOTLY_JS = _NO_PLOTLY_JS.encode("utf-8")
        else:
            _PLOTLY_JS = get_plotlyjs().encode("utf-8")
    return _PLOTLY_JS


PAGE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<title>__TITLE__</title>
<script src="/plotly.min.js"></script>
<style>
  html, body { margin:0; padding:0; height:100%; background:#10151d; color:#c9d6e6;
               font:13px/1.45 "Segoe UI", system-ui, sans-serif; }
  #bar { display:flex; gap:14px; align-items:center; padding:8px 14px;
         border-bottom:1px solid #2b3242; }
  #bar b { color:#4aa3ff; font-weight:600; }
  #stat { color:#7f8ea3; }
  button { background:#1a2230; color:#c9d6e6; border:1px solid #2b3242;
           border-radius:6px; padding:4px 12px; cursor:pointer; font:inherit; }
  button:hover { background:#232d3d; }
  #chart { width:100%; height:calc(100% - 42px); }
</style></head>
<body>
<div id="bar">
  <b>живой график</b>
  <span id="stat">подключение…</span>
  <button id="pause">Пауза</button>
</div>
<div id="chart"></div>
<script>
const POLL = __INTERVAL__;
let paused = false, version = -1, inited = false;

const layout = {
  paper_bgcolor: '#10151d', plot_bgcolor: '#10151d',
  font: {color: '#c9d6e6', size: 12},
  margin: {l: 58, r: 22, t: 38, b: 42},
  showlegend: false,
  // Один и тот же uirevision → plotly сохраняет зум и панораму пользователя.
  uirevision: 'live-chart',
  title: {text: '', font: {size: 13}},
};
const config = {scrollZoom: true, displaylogo: false, responsive: true};

function trace(d) {
  return {x: d.x, y: d.y, type: 'scattergl', mode: 'lines',
          line: {width: 1.2, color: '#4aa3ff'},
          hovertemplate: 'x=%{x:.3f}<br>y=%{y:.4f}<extra></extra>'};
}

async function tick() {
  if (paused) return;
  try {
    const r = await fetch('/data', {cache: 'no-store'});
    const d = await r.json();
    if (d.version === version) { return; }
    version = d.version;
    layout.title.text = d.kind + ' · ' + d.visible + ' точек в кадре · искажение ' + d.distortion + '%';
    layout.xaxis = {range: d.xlim, gridcolor: '#2b3242', zerolinecolor: '#2b3242'};
    layout.yaxis = {range: d.ylim, gridcolor: '#2b3242', zerolinecolor: '#2b3242'};
    if (!inited) { await Plotly.newPlot('chart', [trace(d)], layout, config); inited = true; }
    else { await Plotly.react('chart', [trace(d)], layout, config); }
    document.getElementById('stat').textContent =
      'кадр #' + d.version + ' · ' + d.total + ' точек всего · обновление ' + POLL + ' мс';
  } catch (e) {
    document.getElementById('stat').textContent = 'нет связи с программой — окно закрыто?';
  }
}

document.getElementById('pause').onclick = (ev) => {
  paused = !paused;
  ev.target.textContent = paused ? 'Продолжить' : 'Пауза';
};

setInterval(tick, POLL);
tick();
</script>
</body></html>
"""


class _Handler(BaseHTTPRequestHandler):
    """Три маршрута: страница, данные кадра, JS plotly."""

    server_version = "LiveChart/1.0"
    #: Ссылка на LiveChart — выставляется при создании сервера.
    chart: LiveChart | None = None

    def log_message(self, fmt: str, *args) -> None:
        """Молчим: базовый класс пишет каждый запрос в stderr."""
        logger.trace("live http: " + fmt, *args)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # вкладку закрыли — это норма, а не ошибка

    def do_GET(self) -> None:
        chart = self.chart
        if chart is None:
            self._send(500, b"no chart", "text/plain; charset=utf-8")
            return

        path = self.path.split("?", 1)[0]
        if path == "/":
            html = (
                PAGE.replace("__TITLE__", chart.title or "живой график")
                    .replace("__INTERVAL__", str(int(chart.interval_ms)))
            )
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        elif path == "/data":
            body = json.dumps(chart.snapshot(), separators=(",", ":")).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8")
        elif path in ("/plotly.min.js", "/plotly.js"):
            self._send(200, _plotly_js(), "application/javascript; charset=utf-8")
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")


class LiveChart:
    """Живой график: сервер + последний кадр.

    Использование в окне:

        self.live = LiveChart(title="Random")
        self.live.start(); self.live.open()      # один раз, по кнопке
        self.live.update(payload)                # на каждом кадре
        self.live.stop()                         # при закрытии окна
    """

    def __init__(self, title: str = "", interval_ms: int = 350) -> None:
        self.title = title
        self.interval_ms = max(100, int(interval_ms))
        self._lock = threading.Lock()
        self._frame: dict | None = None
        self._version = 0
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.url: str = ""

    # ------------------------------------------------------------- сервер
    def start(self) -> str:
        """Поднимает сервер. Возвращает адрес страницы (идемпотентно)."""
        if self._server is not None:
            return self.url

        handler = type("_BoundHandler", (_Handler,), {"chart": self})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever, name="live-chart-http", daemon=True
        )
        self._thread.start()
        self.url = f"http://127.0.0.1:{server.server_port}/"
        logger.info("Живой график: сервер на {}", self.url)
        return self.url

    def stop(self) -> None:
        """Останавливает сервер. Повторный вызов безопасен."""
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)
        if server is not None:
            logger.info("Живой график остановлен")

    @property
    def running(self) -> bool:
        return self._server is not None

    # -------------------------------------------------------------- данные
    def update(self, payload) -> None:
        """Кладёт кадр для страницы. Копия обязательна: буфер живёт дальше."""
        x = np.array(payload.x, dtype=np.float64, copy=True)
        y = np.array(payload.y, dtype=np.float64, copy=True)
        frame = {
            "kind": payload.kind,
            "x": np.round(x, 5).tolist(),
            "y": np.round(y, 5).tolist(),
            "xlim": [float(payload.xlim[0]), float(payload.xlim[1])],
            "ylim": [float(payload.ylim[0]), float(payload.ylim[1])],
            "total": int(payload.points_total),
            "visible": int(payload.points_visible),
            "distortion": float(getattr(payload, "distortion", 0.0)),
        }
        with self._lock:
            self._frame = frame
            self._version += 1

    def snapshot(self) -> dict:
        """Кадр + номер версии для страницы."""
        with self._lock:
            frame = dict(self._frame or {"kind": "", "x": [], "y": [],
                                         "xlim": [0, 1], "ylim": [-1, 1],
                                         "total": 0, "visible": 0, "distortion": 0.0})
            frame["version"] = self._version
            frame["ts"] = time.time()
        return frame

    # ------------------------------------------------------------- браузер
    def open(self) -> bool:
        """Открывает страницу в браузере по умолчанию."""
        if not self.url:
            self.start()
        try:
            ok = webbrowser.open(self.url)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Не удалось открыть браузер: {}", exc)
            return False
        logger.info("Живой график открыт в браузере: {}", self.url)
        return ok


# ──────────────────────────────────────────────────────────────────────
#  Автономный запуск: демонстрация без GUI
# ──────────────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    """``python -m chart_live`` — живой синус в браузере из консоли."""
    import argparse

    import chart_data as data_mod
    from chart_model import PlotModel
    from logging_setup import setup

    p = argparse.ArgumentParser(description="Живой график в браузере (без GUI)")
    p.add_argument("--kind", default="Sine", choices=list(data_mod.GRAPH_TYPES))
    p.add_argument("--points", type=int, default=1024)
    p.add_argument("--distortion", type=float, default=10.0)
    p.add_argument("--interval", type=int, default=350, help="мс между кадрами")
    p.add_argument("--duration", type=float, default=0.0, help="0 — до Ctrl+C")
    p.add_argument("--no-open", action="store_true")
    args = p.parse_args(argv)

    setup(log_dir=Path("logs"), console=True, file=True)
    model = PlotModel(n_points=args.points, distortion=args.distortion)
    model.generate(args.kind)
    live = LiveChart(title=f"{args.kind} (консольный режим)", interval_ms=args.interval)
    url = live.start()
    live.update(model.payload())
    print(f"Открой в браузере: {url}")
    if not args.no_open:
        live.open()

    started = time.perf_counter()
    try:
        while args.duration <= 0 or time.perf_counter() - started < args.duration:
            time.sleep(args.interval / 1000.0)
            model.advance(0.07)
            live.update(model.payload())
    except KeyboardInterrupt:
        print("\nОстановлено пользователем")
    finally:
        live.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
