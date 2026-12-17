# ═══ theme.py ════════════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : палитра, подписи и DPI-осведомлённость Windows — общий вид всех окон
# ЗАВИСИТ ОТ : -
# ИСПОЛЬЗУЮТ  : все окна, soak_test
# ──────────────────────────────────────────────────────────────────────
"""Единая палитра и подписи для трёх приложений.

Вынесено в отдельный модуль, чтобы сравнение библиотек шло «при прочих
равных»: одинаковые цвета, одинаковые подписи, одинаковая сетка окна.
"""

from __future__ import annotations

# --- палитра -------------------------------------------------------------
BG = "#12141a"
PANEL = "#191c23"
PANEL_ALT = "#20242c"
BORDER = "#2e3440"
FG = "#e6e9ef"
MUTED = "#9aa4b2"
ACCENT = "#4da3ff"
OK = "#3ddc84"
WARN = "#ffb020"
ERR = "#ff5c5c"
PLOT_BG = "#0d0f13"
GRID = "#262b35"
LINE = "#58b6ff"

# --- цвета трёх графиков ------------------------------------------------
#: Оригинал (чистый сигнал) — светлый, почти белый: серый терялся под синим
#: искажением, и «оригинал» на наложении приходилось угадывать.
ORIG = "#eef3fb"
#: Искажённый сигнал — акцентный синий, как и раньше (LINE).
DIST = LINE
#: Разница «искажение − оригинал» — оранжевый: шум читается на тёмном фоне.
DIFF = "#ffb020"

# --- подписи -------------------------------------------------------------
APP_TITLE = "Matplotlib GUI Compare"
SEC_MEM = "ПАМЯТЬ ПРОЦЕССА"
SEC_RAM = "СИСТЕМНАЯ RAM"
SEC_GRAPH = "ГРАФИК"
SEC_ZOOM = "МАСШТАБ"
SEC_SESSION = "СЕССИЯ"
SEC_DIAG = "ДИАГНОСТИКА · ДЕФЕКТЫ И СОБЫТИЯ"

BTN_SHOW = "Показать график"
BTN_ZOOM_IN = "Zoom In"
BTN_ZOOM_OUT = "Zoom Out"
BTN_RESET = "Сброс"
BTN_REPORT = "Сформировать отчёт"
BTN_LOGS = "Папка логов"
BTN_LIVE = "В браузере (живой)"
CHK_STRESS = "Стресс-тест (авто-перерисовка)"

# --- речь (TTS) ---------------------------------------------------------
SEC_TTS = "РЕЧЬ (TTS)"
TTS_ROW_STATUS = "Движок"
BTN_TTS = "Озвучить"
CHK_TTS_EVENTS = "Озвучивать события графика"
TTS_DEFAULT = "привет"
TTS_HINT = "Ctrl+Enter — озвучить введённое"
TTS_READY = "pyttsx3 готов"
TTS_MISSING = "pyttsx3 не установлен · pip install -r requirements.txt"
TTS_SPEAKING = "говорит…"
TTS_EMPTY = "Пустая строка — нечего озвучивать"
TTS_SAID = "Озвучено: {text}"
TTS_FAIL = "Синтез не удался: {error}"
TTS_EVENTS_ON = "Озвучка событий включена: сигнал при переключении, разница при паузе"
TTS_EVENTS_OFF = "Озвучка событий выключена"
TTS_EVENT_KIND = "Сигнал {kind}"
TTS_EVENT_DIFF = "Разница: RMS {rms:.3f}, пик {peak:.3f}"
TTS_EVENT_NO_DIFF = "Кадра ещё нет"
CHK_TTS_VOICE = "Искажение по речи (громкость фразы)"
TTS_VOICE_ON = "Искажение по речи: шум в новом хвосте повторяет громкость сказанного"
TTS_VOICE_OFF = "Искажение по речи выключено: дальше шум ровный"
TTS_VOICE_WAIT = "Скажите фразу — её громкость станет формой шума на новых точках"
TTS_VOICE_ZERO = "Искажение 0 % — шуму нечего менять: выберите искажение больше 0"

# --- способы вывода голоса ----------------------------------------------
#: Строки выбора способа: чем синтезируем и чем выводим готовый файл.
TTS_ROW_ENGINE = "Способ"
TTS_ROW_PLAYBACK = "Вывод"
TTS_ENGINE_PYTTSX3 = "pyttsx3 · офлайн SAPI5"
TTS_ENGINE_EDGE = "edge-tts · онлайн"
TTS_ENGINE_GTTS = "gTTS · онлайн"
TTS_PLAY_WINSOUND = "winsound"
TTS_PLAY_MCI = "MCI (wav/mp3)"
TTS_PLAY_SOUNDPLAYER = "SoundPlayer"
TTS_ENGINE_READY = "{name} готов"
TTS_ENGINE_MISSING = "{name} не установлен · pip install -r requirements-voice.txt"
TTS_ENGINE_SET = "Способ вывода голоса: {name}"
TTS_PLAYBACK_SET = "Вывод звука: {name}"
TTS_NO_NET = "{name}: нет ответа — онлайн-способу нужен интернет"
TTS_NOT_PLAYED = "способ вывода {name} не смог проиграть файл"

HINT_CLIP = "clip = ON · линия ограничена рамкой axes"


#: Прямоугольник осей внутри Figure: (left, bottom, width, height).
#: Тип указан явно — matplotlib ожидает именно tuple, а не list
#: (иначе Pylance ругается на несоответствие типов в add_axes).
AXES_RECT: tuple[float, float, float, float] = (0.085, 0.115, 0.895, 0.855)


def title_for(toolkit: str) -> str:
    return f"{APP_TITLE} — {toolkit}"


def fmt_uptime(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def enable_windows_dpi_awareness() -> str:
    """Резкий текст на HiDPI-экранах (Tk и wx этого сами не делают).

    Оставлено ради совместимости с прежними вызовами; настоящая работа —
    в :mod:`ui_dpi`, где режим Per-Monitor V2 выбирается с откатами.
    """
    import ui_dpi

    return ui_dpi.enable_awareness()
