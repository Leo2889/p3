# ═══ tools/make_screenshots.py ═══════════════════════════════════════════
# ЧТО ДЕЛАЕТ : снимает скриншоты всех окон и складывает их в docs/screenshots
#              чтобы интерфейс было видно в README без запуска программы
# ЗАВИСИТ ОТ : pillow, tkinter, PyQt6, wxPython
# ИСПОЛЬЗУЮТ  : человек перед публикацией, README
# ──────────────────────────────────────────────────────────────────────
"""Скриншоты интерфейса для GitHub.

    python tools/make_screenshots.py            # все окна
    python tools/make_screenshots.py --only qt  # только одно

Каждое окно запускается по-настоящему, какое-то время живёт с потоком точек,
ставится зум и прокрутка (чтобы на снимке были видны полосы и ползунки),
затем снимается и закрывается. Картинки обрезаются по границам окна и
сохраняются в ``docs/screenshots``.
"""

from __future__ import annotations

import argparse
import ctypes
import sys
import time
from pathlib import Path

from PIL import Image, ImageGrab

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "docs" / "screenshots"

#: Сколько секунд держать окно до снимка (успеть накопить точки).
WARMUP = 1.6

#: Максимальная ширина картинки в пикселях (для веса файла).
MAX_WIDTH = 1200


# ───────────────────────────────────────────────────────────── утилиты
def _rect(hwnd: int) -> tuple[int, int, int, int]:
    """Прямоугольник окна на экране."""
    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    box = RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(box))
    return box.left, box.top, box.right, box.bottom


def _raise_window(hwnd: int) -> None:
    """Поднять окно поверх остальных перед снимком.

    ``SetForegroundWindow`` из фонового процесса Windows игнорирует, если
    пользователь только что работал в другом окне — и тогда в кадр попадало
    чужое окно вместо графика. Поэтому сначала временно ставим окно topmost.
    """
    user32 = ctypes.windll.user32
    flags = 0x0001 | 0x0002 | 0x0040          # NOSIZE | NOMOVE | SHOWWINDOW
    user32.ShowWindow(hwnd, 9)                # SW_RESTORE
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, flags)   # HWND_TOPMOST
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.2)
    user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, flags)   # HWND_NOTOPMOST


def snap(hwnd: int, name: str, whole_window: Image.Image | None = None) -> Path:
    """Снимок окна: либо готовый кадр (Qt grab), либо с экрана по координатам."""
    OUT.mkdir(parents=True, exist_ok=True)
    if whole_window is not None:
        image = whole_window
    else:
        _raise_window(hwnd)
        time.sleep(0.25)
        image = ImageGrab.grab(bbox=_rect(hwnd), all_screens=True)

    if image.width > MAX_WIDTH:
        ratio = MAX_WIDTH / image.width
        image = image.resize((MAX_WIDTH, int(image.height * ratio)), Image.LANCZOS)

    path = OUT / f"{name}.png"
    image.save(path, optimize=True)
    size_kb = path.stat().st_size / 1024
    print(f"  сохранено {path.relative_to(ROOT)} ({image.width}×{image.height}, {size_kb:.0f} КБ)")
    return path


def _trim_borders(image: Image.Image, background=(255, 255, 255), tolerance: int = 8) -> Image.Image:
    """Обрезает однотонные поля вокруг картинки (браузер рисует белое тело)."""
    from PIL import ImageChops

    flat = Image.new("RGB", image.size, background)
    diff = ImageChops.difference(image, flat).convert("L")
    box = diff.point(lambda v: 255 if v > tolerance else 0).getbbox()
    return image.crop(box) if box else image



def _pump(step, seconds: float) -> None:
    """Крутит цикл событий окна заданное время."""
    end = time.time() + seconds
    while time.time() < end:
        step()
        time.sleep(0.01)


# ───────────────────────────────────────────────────────────── Tkinter
def shot_tk() -> None:
    import logging_setup

    logging_setup.setup(ROOT / "logs", level="ERROR", file=False)
    import ui_tk

    win = ui_tk.TkCompareApp(ui_tk.make_options(_args()))
    win.geometry("1280x800")
    win.update()
    _pump(win.update, WARMUP)
    win.ctrl.zoom_in()
    win.ctrl.zoom_in()
    win._scroll("x", "moveto", "0.25")
    win.update()
    hwnd = int(win.wm_frame(), 16)
    snap(hwnd, "01-tkinter")
    win.ctrl.finish()
    win.destroy()


# ───────────────────────────────────────────────────────────── PyQt6
def shot_qt() -> None:
    import sys

    import logging_setup

    logging_setup.setup(ROOT / "logs", level="ERROR", file=False)
    from PyQt6.QtWidgets import QApplication

    import ui_qt

    app = QApplication.instance() or QApplication(sys.argv)
    win = ui_qt.QtCompareWindow(ui_qt.make_options(_args()))
    win.resize(1280, 800)
    win.show()
    _pump(app.processEvents, WARMUP)
    win._on_zoom_in()
    win._on_zoom_in()
    win._scroll_to("x", 0.25)
    _pump(app.processEvents, 0.4)
    # Qt умеет отдать собственный кадр окна — без зависимости от экрана.
    raw = OUT / "_tmp_qt.png"
    OUT.mkdir(parents=True, exist_ok=True)
    win.grab().save(str(raw))
    snap(int(win.winId()), "02-pyqt6", whole_window=Image.open(raw).convert("RGB"))
    raw.unlink(missing_ok=True)
    win.close()
    _pump(app.processEvents, 0.2)


# ───────────────────────────────────────────────────────────── wxPython
def shot_wx() -> None:
    import wx

    import logging_setup

    logging_setup.setup(ROOT / "logs", level="ERROR", file=False)
    import ui_wx

    app = wx.App(False)
    win = ui_wx.WxCompareFrame(ui_wx.make_options(_args()))
    # Чуть выше остальных: в wx сайдбар прокручивается (848 px контента), и на
    # 800 px последняя карточка обрезалась — в кадре это читалось как баг вёрстки.
    win.SetSize((1280, 900))
    win.Show()
    _pump(app.Yield, WARMUP)
    win._on_zoom_in()
    win._on_zoom_in()
    win._scroll_to("x", 0.25)
    _pump(app.Yield, 0.4)
    # GenButton рисует себя сам, и до первого EVT_PAINT в кадр попадает
    # белая заготовка: без явного Refresh кнопки на снимке пустые.
    win.Refresh()
    win.Update()
    _pump(app.Yield, 0.8)
    snap(int(win.GetHandle()), "03-wxpython")
    win.Destroy()


# ─────────────────────────────────────────── режим «один график + разница»
def shot_one() -> None:
    """Второй режим того же окна: один график, оба сигнала и полоса разницы."""
    import logging_setup

    logging_setup.setup(ROOT / "logs", level="ERROR", file=False)
    import chart_grid
    import ui_tk

    win = ui_tk.TkCompareApp(ui_tk.make_options(_args()))
    win.geometry("1280x800")
    win.update()
    _pump(win.update, WARMUP)
    win.ctrl.zoom_in()
    win.ctrl.zoom_in()
    win._scroll("x", "moveto", 0.25)
    win.var_view.set(chart_grid.label_for(chart_grid.MODE_ONE))
    win._on_view_changed()
    win.update()
    hwnd = int(win.wm_frame(), 16)
    snap(hwnd, "07-one-chart")
    win.ctrl.finish()
    win.destroy()


# ───────────────────────────────────────────────────────────── осциллограф
def shot_scope() -> None:
    import logging_setup

    logging_setup.setup(ROOT / "logs", level="ERROR", file=False)
    import ui_scope

    win = ui_scope.ScopeWindow()
    win.geometry("1280x820")
    win.update()
    _pump(win.update, WARMUP)
    win.panels[1]._zoom_axis("x", 60.0, 0.4)
    win.update()
    hwnd = int(win.wm_frame(), 16)
    snap(hwnd, "04-scope")
    win._on_close()


def _args() -> argparse.Namespace:
    """Параметры окна: точки идут потоком, чтобы снимок был живым."""
    return argparse.Namespace(
        points=4096, interval=1000, stress_interval=200, stress=True,
        duration=0.0, log_dir=str(ROOT / "logs"), seed=11, growth=True,
        # Искажение не ноль: иначе все три графика совпадают и на снимке
        # не видно, что нового появилось в интерфейсе.
        growth_step=0.07, distortion=25.0, log_level="ERROR",
    )


# ───────────────────────────────────────────── интерактивный график
#: Где искать браузер для headless-снимка (Chromium-совместимый).
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def shot_plotly() -> None:
    """Снимок plotly-графика: HTML рисуется кодом, снимается headless-браузером."""
    import subprocess
    import tempfile

    import chart_interactive
    from chart_model import PlotModel

    browser = next((b for b in BROWSERS if Path(b).exists()), None)
    if not browser:
        print("  пропущено: не найден Chrome/Edge для headless-снимка")
        return

    model = PlotModel(n_points=4096, seed=3)
    payload = model.generate("Meander")

    html = Path(tempfile.mkdtemp(prefix="shot_")) / "chart.html"
    chart_interactive.render(payload, "plotly", log_dir=html.parent,
                             open_browser=False, out_dir=html.parent)
    produced = sorted(html.parent.glob("interactive_plotly_*.html"))
    if not produced:
        print("  пропущено: HTML не сгенерировался")
        return

    png = html.parent / "plotly.png"
    subprocess.run(
        [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars",
         "--window-size=1280,820", f"--screenshot={png}", produced[-1].as_uri()],
        check=False, timeout=120, capture_output=True,
    )
    if not png.exists():
        print("  пропущено: браузер не сделал снимок")
        return

    from PIL import Image as _Image

    image = _trim_borders(_Image.open(png).convert("RGB"))
    snap(0, "05-plotly", whole_window=image)


def shot_live() -> None:
    """Снимок живой страницы: сервер работает, пока браузер её снимает."""
    import subprocess

    import chart_live
    import logging_setup
    from chart_model import PlotModel

    logging_setup.setup(ROOT / "logs", level="ERROR", file=False)
    browser = next((b for b in BROWSERS if Path(b).exists()), None)
    if not browser:
        print("  пропущено: не найден Chrome/Edge для headless-снимка")
        return

    model = PlotModel(n_points=1024, seed=7, distortion=10.0)
    model.generate("Sine")
    for _ in range(6):
        model.advance(0.07)

    live = chart_live.LiveChart(title="Sine · живой график", interval_ms=350)
    url = live.start()
    live.update(model.payload())
    try:
        png = OUT / "_live_tmp.png"
        OUT.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars",
             "--window-size=1280,800", "--virtual-time-budget=6000",
             f"--screenshot={png}", url],
            check=False, timeout=120, capture_output=True,
        )
        if not png.exists():
            print("  пропущено: браузер не сделал снимок")
            return
        snap(0, "06-live", whole_window=Image.open(png).convert("RGB"))
        png.unlink(missing_ok=True)
    finally:
        live.stop()


# ───────────────────────────────────────────────────────────── главное
SHOTS = {
    "tk": ("Tkinter", shot_tk),
    "qt": ("PyQt6", shot_qt),
    "wx": ("wxPython", shot_wx),
    "one": ("Один график: оригинал, искажение и разница", shot_one),
    "scope": ("Осциллограф", shot_scope),
    "plotly": ("Интерактивный plotly", shot_plotly),
    "live": ("Живой график в браузере", shot_live),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Скриншоты интерфейса для README")
    parser.add_argument("--only", choices=sorted(SHOTS), default=None,
                        help="снять только одно окно")
    args = parser.parse_args(argv)

    if args.only:
        title, func = SHOTS[args.only]
        print(f"→ {title}")
        func()
        return 0

    # Один процесс на окно: tkinter, Qt и wx вместе не уживаются в одном
    # интерпретаторе (падают на закрытии), поэтому запускаем себя же с --only.
    import subprocess

    failures = []
    for key, (title, _func) in SHOTS.items():
        print(f"→ {title}")
        result = subprocess.run(
            [sys.executable, str(Path(__file__)), "--only", key],
            cwd=str(ROOT), capture_output=True, text=True, timeout=180,
        )
        if result.returncode != 0:
            failures.append(title)
            tail = (result.stdout + result.stderr).strip().splitlines()[-3:]
            print("  ОШИБКА: " + " / ".join(tail))

    if failures:
        print("Не снято: " + ", ".join(failures))
        return 1
    print("Готово. Картинки в docs/screenshots")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
