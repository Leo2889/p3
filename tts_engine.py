# ═══ tts_engine.py ═══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : синтез речи из текста, кэш аудио, воспроизведение
# ЗАВИСИТ ОТ  : theme, loguru; pyttsx3, edge-tts, gTTS — необязательные пакеты
# ИСПОЛЬЗУЮТ  : ui_tk, ui_qt, ui_wx, tools/features_check
# ──────────────────────────────────────────────────────────────────────
"""Способы вывода голоса: три синтезатора и три пути проигрывания.

Главное здесь — не поле ввода текста, а способы вывода голоса. Их две
группы, и обе выбираются в сайдбаре:

* синтез: ``pyttsx3`` (системный SAPI5, офлайн), ``edge-tts`` (нейроголос
  Microsoft, онлайн), ``gTTS`` (Google Translate, онлайн);
* вывод готового файла: ``winsound`` (PlaySound), ``mci`` (winmm, умеет и
  wav, и mp3), ``soundplayer`` (PowerShell / .NET SoundPlayer).

Офлайн-способ остаётся способом по умолчанию: без интернета и без ключей.
Сетевые дают заметно более живой голос, но требуют пакета из
``requirements-voice.txt`` и сети; без них окно получает понятное сообщение,
а не трейсбек.

Три правила модуля
------------------
1. GUI не ждёт синтеза. ``Speech.say()`` только кладёт фразу в очередь и
   возвращает управление за микросекунды; разбором очереди занимается
   отдельный поток-демон, а каждая фраза синтезируется в своём коротком
   потоке с таймаутом: pyttsx3/SAPI5 во втором заходе виснет навсегда.
2. Пакет может отсутствовать. Тогда ``say()`` возвращает ``False`` и кладёт
   в очередь событий понятное сообщение — окно показывает его в журнале,
   ровно как ``chart_live`` поступает без plotly.
3. Кэш по тексту и способу. Первая озвучка фразы синтезирует файл в
   ``logs/tts`` (wav для pyttsx3, mp3 для сетевых), повторная — просто
   проигрывает его. Это же и есть «кэш аудио».

Обратная связь с окнами идёт не колбэком из потока (в Tk это небезопасно),
а через ``pop_events()``: поток складывает события, GUI-поток забирает их
в своём обычном таймере и пишет в журнал.
"""

from __future__ import annotations

import hashlib
import importlib.util
import queue
import re
import subprocess
import sys
import threading
import time
import wave
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from loguru import logger

import theme

#: Каталог кэша: по одному wav на фразу. Лежит рядом с остальными логами.
CACHE_DIR = ROOT / "logs" / "tts"

#: Предел длины фразы: синтез длинного текста занимает секунды, а поле ввода
#: в сайдбаре шириной 380 px всё равно не покажет больше.
MAX_TEXT = 300

#: Сколько миллисекунд ``say()`` имеет права занимать в GUI-потоке.
#: Значение проверяет ``tools/features_check.py`` (test_tts_nonblocking).
CALL_BUDGET_MS = 50.0
#: Сколько ждать поток синтеза. pyttsx3 при сбое не отвечает вовсе, и без
#: таймаута очередь речи вставала бы навсегда (звука больше нет).
SYNTH_TIMEOUT = 15.0

#: Пауза опроса очереди в рабочем потоке: короткая, чтобы речь стартовала сразу.
_IDLE_WAIT = 0.05

#: Кириллица: по ней выбирается голос (ru-RU против en-US).
_CYRILLIC = re.compile("[\u0400-\u04ff]")

#: Способы синтеза речи. Первый — офлайн, остальные просят интернет.
ENGINES: tuple[str, ...] = ("pyttsx3", "edge-tts", "gTTS")

#: Способ синтеза → имя пакета, по которому проверяется доступность.
_ENGINE_MODULES: dict[str, str] = {"pyttsx3": "pyttsx3", "edge-tts": "edge_tts", "gTTS": "gtts"}

#: Способ синтеза → подпись в сайдбаре.
ENGINE_LABELS: dict[str, str] = {
    "pyttsx3": theme.TTS_ENGINE_PYTTSX3,
    "edge-tts": theme.TTS_ENGINE_EDGE,
    "gTTS": theme.TTS_ENGINE_GTTS,
}

#: Способы вывода готового аудио на устройство.
PLAYBACKS: tuple[str, ...] = ("winsound", "mci", "soundplayer")

#: Способ вывода → подпись в сайдбаре.
PLAYBACK_LABELS: dict[str, str] = {
    "winsound": theme.TTS_PLAY_WINSOUND,
    "mci": theme.TTS_PLAY_MCI,
    "soundplayer": theme.TTS_PLAY_SOUNDPLAYER,
}

#: Способ по умолчанию: офлайн SAPI5 и системный PlaySound.
DEFAULT_ENGINE = ENGINES[0]
DEFAULT_PLAYBACK = PLAYBACKS[0]

#: Голоса сетевых движков: кириллица → русский, латиница → английский.
EDGE_VOICES: dict[str, str] = {"ru": "ru-RU-SvetlanaNeural", "en": "en-US-AriaNeural"}


def engine_for_label(label: str) -> str:
    """Обратный разбор подписи комбобокса: что выбрано, то и синтезирует."""
    for key, text in ENGINE_LABELS.items():
        if text == label:
            return key
    return DEFAULT_ENGINE


def playback_for_label(label: str) -> str:
    """Обратный разбор подписи «Вывод» — способ проигрывания файла."""
    for key, text in PLAYBACK_LABELS.items():
        if text == label:
            return key
    return DEFAULT_PLAYBACK


def engine_available(engine: str = DEFAULT_ENGINE) -> bool:
    """Есть ли пакет выбранного способа. Не бросает — этим пользуется UI."""
    module = _ENGINE_MODULES.get(engine, "")
    if not module:
        return False
    return importlib.util.find_spec(module) is not None


def short_name(engine: str) -> str:
    """Имя способа без рекламной приставки: «pyttsx3», «edge-tts», «gTTS»."""
    return ENGINE_LABELS.get(engine, engine).split(" · ")[0]


def status_text(engine: str = DEFAULT_ENGINE) -> str:
    """Строка состояния движка для сайдбара: одна и та же во всех окнах."""
    if engine == "pyttsx3":
        return theme.TTS_READY if engine_available(engine) else theme.TTS_MISSING
    name = short_name(engine)
    if engine_available(engine):
        return theme.TTS_ENGINE_READY.format(name=name)
    return theme.TTS_ENGINE_MISSING.format(name=name)


def normalize(text: str) -> str:
    """Убирает переводы строк и хвосты: SAPI читает их как паузы и мусор."""
    return " ".join(str(text).split())[:MAX_TEXT]


def cache_path(text: str, engine: str = DEFAULT_ENGINE) -> Path:
    """Путь кэша для фразы. Хеш, а не имя файла: текст бывает кириллицей.

    Офлайн-способ хешируется как раньше (старый кэш wav остаётся годным),
    сетевые добавляют своё имя в хеш и получают mp3: форматы не совпадают.
    """
    raw = normalize(text).lower()
    if engine != "pyttsx3":
        raw = f"{engine}|{raw}"
    key = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    suffix = ".wav" if engine == "pyttsx3" else ".mp3"
    return CACHE_DIR / f"{key}{suffix}"


#: Сколько бинов в контуре громкости. 256 точек на фразу хватает: слоги
#: видны, а буфер ряда (до 16 384 точек) интерполируется по ним без затрат.
ENV_BINS = 256


def envelope_from_wav(path, bins: int = ENV_BINS) -> np.ndarray | None:
    """Контур громкости wav: 0…1 по бинам, 1 — самый громкий слог.

    Читается стандартным ``wave`` без внешних библиотек: файл пишет сам
    движок (16-бит PCM), поэтому формат известен. Тишина между слогами даёт
    почти нули, и на графике в этих местах шум пропадает.
    """
    try:
        with wave.open(str(path), "rb") as wav:
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            frames = wav.readframes(wav.getnframes())
    except (OSError, wave.Error, EOFError):
        return None
    if width != 2 or not frames:
        return None
    data = np.frombuffer(frames, dtype="<i2").astype(np.float64)
    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    # Срезаем тишину по краям: движок пишет wav с длинным хвостом, и без
    # обрезки фраза занимала бы треть строки, а остальное было бы немым.
    loud = np.flatnonzero(np.abs(data) > 0.01 * float(np.abs(data).max() or 1.0))
    if loud.size > 2:
        data = data[loud[0] : loud[-1] + 1]
    if data.size < bins:
        bins = max(1, data.size)
    # RMS по равным кускам — та же величина, что меряет «уровень» звука.
    parts = np.array_split(data, bins)
    rms = np.array([float(np.sqrt(np.mean(part * part))) if part.size else 0.0
                    for part in parts])
    peak = float(rms.max()) if rms.size else 0.0
    if peak <= 0.0:
        return None
    return np.clip(rms / peak, 0.0, 1.0)


def kind_phrase(kind: str) -> str:
    """Фраза «сигнал такой-то» для привязки к переключению графика."""
    return theme.TTS_EVENT_KIND.format(kind=kind)


def diff_phrase(payload) -> str:
    """Фраза с числом разницы кадра для привязки к остановке.

    Значения берутся из ``ViewPayload.diff_stats()`` — того же метода, что
    печатает подпись «наложения» на графике. При 0% искажения там нули, и
    фраза честно говорит «0.000», а не молчит.
    """
    if payload is None:
        return theme.TTS_EVENT_NO_DIFF
    rms, peak = payload.diff_stats()
    return theme.TTS_EVENT_DIFF.format(rms=rms, peak=peak)


class Speech:
    """Очередь озвучки: свой поток, кэш аудио, ничего не блокирует в GUI.

    Parameters
    ----------
    silent : bool
        Ничего не синтезировать и не проигрывать (режим проверок): очередь,
        счётчики и события работают как обычно, звука нет.
    play : bool
        Синтезировать, но не проигрывать. Так проверки убеждаются, что движок
        жив и файл пишется, не включая звук на машине пользователя.
    engine : str
        Способ синтеза: ``pyttsx3`` (офлайн), ``edge-tts`` или ``gTTS``.
    playback : str
        Чем выводить готовый файл: ``winsound``, ``mci`` или ``soundplayer``.
    """

    def __init__(self, *, silent: bool = False, play: bool = True,
                 engine: str = DEFAULT_ENGINE, playback: str = DEFAULT_PLAYBACK) -> None:
        self._silent = bool(silent)
        self._play_enabled = bool(play)
        self._engine = engine if engine in ENGINES else DEFAULT_ENGINE
        self._playback = playback if playback in PLAYBACKS else DEFAULT_PLAYBACK
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._events: deque[tuple[str, str]] = deque(maxlen=50)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._speaking = False
        self._count = 0
        self._errors = 0
        self._last = ""
        self._warned = False
        self._envelope: np.ndarray | None = None
        self._pending: np.ndarray | None = None
        if not self._silent:
            self._thread = threading.Thread(target=self._loop, name="tts", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------- состояние
    @property
    def enabled(self) -> bool:
        """Может ли этот экземпляр реально говорить (пакет есть и не silent)."""
        return not self._silent and engine_available(self._engine)

    @property
    def engine(self) -> str:
        """Текущий способ вывода голоса (синтез)."""
        return self._engine

    @property
    def playback(self) -> str:
        """Текущий путь вывода готового файла на устройство."""
        return self._playback

    def set_engine(self, engine: str) -> str:
        """Выбрать способ синтеза. Возвращает то, что реально установлено.

        Поток речи уже работает, поэтому переключение мгновенное: следующая
        фраза уйдёт новым способом, уже начатая доскажеться старым.
        """
        if engine not in ENGINES:
            return self._engine
        with self._lock:
            self._engine = engine
            self._warned = False
        name = ENGINE_LABELS[engine]
        if engine_available(engine):
            self._emit("INFO", theme.TTS_ENGINE_SET.format(name=name))
        else:
            self._emit("WARN", theme.TTS_ENGINE_MISSING.format(name=short_name(engine)))
        return engine

    def set_playback(self, playback: str) -> str:
        """Выбрать, чем проигрывать готовый файл (winsound / MCI / SoundPlayer)."""
        if playback not in PLAYBACKS:
            return self._playback
        with self._lock:
            self._playback = playback
        self._emit("INFO", theme.TTS_PLAYBACK_SET.format(name=PLAYBACK_LABELS[playback]))
        return playback

    @property
    def is_speaking(self) -> bool:
        with self._lock:
            return self._speaking

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    @property
    def count(self) -> int:
        return self._count

    @property
    def errors(self) -> int:
        return self._errors

    @property
    def last_text(self) -> str:
        return self._last

    @property
    def envelope(self) -> np.ndarray | None:
        """Контур громкости последней фразы (0…1) или None, если ещё молчали."""
        return self._envelope

    def pop_envelope(self) -> np.ndarray | None:
        """Отдать контур новой фразы один раз — его забирает окно в своём таймере.

        Один раз, а не на каждом опросе: пересчёт всего ряда на каждый тик
        таймера — лишняя работа ради того же результата.
        """
        with self._lock:
            env, self._pending = self._pending, None
        return env

    def pop_events(self) -> list[tuple[str, str]]:
        """Забрать накопленные события (GUI-поток, из таймера окна)."""
        with self._lock:
            if not self._events:
                return []
            items = list(self._events)
            self._events.clear()
            return items

    # ---------------------------------------------------------------- команды
    def say(self, text: str) -> bool:
        """Поставить фразу в очередь. Возвращает False, если сказать нечем.

        Метод не блокирует: ни синтеза, ни проигрывания здесь нет.
        """
        phrase = normalize(text)
        if not phrase:
            self._emit("WARN", theme.TTS_EMPTY)
            return False
        if self._silent:
            if not self._warned:              # одно предупреждение, не спам
                self._warned = True
                self._emit("WARN", theme.TTS_MISSING)
            return False
        if not engine_available(self._engine):
            if not self._warned:
                self._warned = True
                text = (theme.TTS_MISSING if self._engine == "pyttsx3"
                        else theme.TTS_ENGINE_MISSING.format(name=short_name(self._engine)))
                self._emit("WARN", text)
            return False
        # Новая фраза важнее очереди: набранное десять раз подряд не должно
        # звучать десятикратно. В очереди остаётся только последняя заявка.
        self._drop_pending()
        self._queue.put_nowait(phrase)
        return True

    def wait(self, timeout: float = 15.0) -> bool:
        """Дождаться, пока очередь опустеет. Нужно проверкам, не окну."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._queue.empty() and not self.is_speaking:
                return True
            time.sleep(0.01)
        return False

    def stop(self) -> None:
        """Сбросить очередь: ещё не начатые фразы не будут сказаны."""
        self._drop_pending()

    def _drop_pending(self) -> None:
        """Убрать из очереди всё, что рабочий поток ещё не взял."""
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is None:                  # метка конца работы — вернём назад
                self._queue.put_nowait(None)
                break

    def close(self) -> None:
        """Остановить поток. Окно вызывает это при закрытии."""
        self._stop.set()
        self._queue.put_nowait(None)
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)

    # ------------------------------------------------------------ внутреннее
    def _emit(self, level: str, message: str) -> None:
        with self._lock:
            self._events.append((level, message))

    def _loop(self) -> None:
        """Рабочий поток: инициализация COM, затем разбор очереди."""
        self._init_com()
        while not self._stop.is_set():
            try:
                phrase = self._queue.get(timeout=_IDLE_WAIT)
            except queue.Empty:
                continue
            if phrase is None:
                break
            self._speak(phrase)

    @staticmethod
    def _init_com() -> None:
        """SAPI5 работает через COM: в своём потоке его нужно поднять.

        Без этого pyttsx3 падает на ``CoCreateInstance`` при первой фразе —
        именно так «озвучка не работает» выглядит в отдельном потоке.
        """
        try:
            from comtypes import CoInitialize
        except ImportError:
            return
        try:
            CoInitialize()
        except OSError:
            pass

    @staticmethod
    def _pick_voice(engine, phrase: str) -> None:
        """Русский голос для кириллицы, английский для латиницы.

        В системе обычно стоят оба (Irina и Zira). Если выбрать неверный,
        «привет» читается как набор букв — а это первое, что замечают.
        """
        want = "ru" if _CYRILLIC.search(phrase) else "en"
        try:
            voices = engine.getProperty("voices")
        except Exception:                     # noqa: BLE001
            return
        for voice in voices:
            langs = [str(lang).lower() for lang in (getattr(voice, "languages", None) or [])]
            if any(lang.startswith(want) for lang in langs):
                try:
                    engine.setProperty("voice", voice.id)
                except Exception:             # noqa: BLE001
                    pass
                return

    def _speak(self, phrase: str) -> None:
        with self._lock:
            self._speaking = True
        try:
            engine = self._engine
            path = self._synth(phrase)
            # Контур отдаём окну до проигрывания: пока фраза звучит, окно уже
            # перестраивает шум по её громкости, и график «дышит» вместе с речью.
            # Сетевые способы пишут mp3 — контура для них нет, и это честно.
            env = envelope_from_wav(path)
            if env is not None:
                with self._lock:
                    self._envelope = env
                    self._pending = env
            if self._play_enabled and not self._play(path):
                if engine == "pyttsx3":
                    self._say_direct(phrase)
                else:
                    raise RuntimeError(theme.TTS_NOT_PLAYED.format(name=short_name(engine)))
            self._count += 1
            self._last = phrase
            logger.info("Речь: озвучено «{}»", phrase)
            self._emit("OK", theme.TTS_SAID.format(text=phrase))
        except Exception as exc:              # noqa: BLE001
            self._errors += 1
            logger.warning("Речь: синтез не удался — {}", exc)
            self._emit("ERROR", theme.TTS_FAIL.format(error=exc))
        finally:
            with self._lock:
                self._speaking = False

    def _synth(self, phrase: str) -> Path:
        """Синтез в кэш выбранным способом. Возвращает путь к файлу.

        Каждая фраза синтезируется в своём коротком потоке со своим движком:
        pyttsx3/SAPI5 во втором ``runAndWait`` в том же потоке не дожидается
        конца потока и висит навсегда — «озвучено» уже есть, а звука и новых
        фраз нет. Своими потоками проверено: по фразе на поток — все готовы.
        """
        engine = self._engine
        path = cache_path(phrase, engine)
        if path.is_file() and path.stat().st_size > 1024:
            return path
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if engine == "pyttsx3":
            return self._synth_pyttsx3(phrase, path)
        if engine == "edge-tts":
            return self._synth_limited("tts-edge", engine, path,
                                       lambda: self._edge_save(phrase, path))
        return self._synth_limited("tts-gtts", engine, path,
                                   lambda: self._gtts_save(phrase, path))

    def _synth_pyttsx3(self, phrase: str, path: Path) -> Path:
        """Офлайн-способ: системный SAPI5 через pyttsx3, результат — wav."""
        failed: list[BaseException] = []

        def work() -> None:
            try:
                self._init_com()
                import pyttsx3

                engine = pyttsx3.init()
                # Темп чуть выше системного: интерфейсные фразы короткие.
                try:
                    engine.setProperty("rate", 175)
                except Exception:             # noqa: BLE001
                    pass
                self._pick_voice(engine, phrase)
                engine.save_to_file(phrase, str(path))
                engine.runAndWait()
            except BaseException as exc:      # noqa: BLE001
                failed.append(exc)

        thread = threading.Thread(target=work, name="tts-synth", daemon=True)
        thread.start()
        thread.join(SYNTH_TIMEOUT)
        if thread.is_alive():
            raise TimeoutError(f"синтез не ответил за {SYNTH_TIMEOUT:.0f} с")
        if failed:
            raise failed[0]
        if not path.is_file() or path.stat().st_size <= 1024:
            raise RuntimeError("движок не записал wav")
        return path

    def _synth_limited(self, name: str, engine: str, path: Path, work) -> Path:
        """Сетевой синтез в отдельном потоке с тем же таймаутом.

        Любая неудача сервиса (нет сети, обрыв, таймаут) превращается в одну
        понятную строку для журнала окна: подробность остаётся в loguru, а не
        расползается простынёй английского текста по сайдбару. Недописанный
        файл удаляется — обрывок не должен притворяться кэшем.
        """
        failed: list[BaseException] = []

        def runner() -> None:
            try:
                work()
            except BaseException as exc:      # noqa: BLE001
                failed.append(exc)

        thread = threading.Thread(target=runner, name=name, daemon=True)
        thread.start()
        thread.join(SYNTH_TIMEOUT)
        try:
            if thread.is_alive():
                raise TimeoutError(f"синтез не ответил за {SYNTH_TIMEOUT:.0f} с")
            if failed:
                raise failed[0]
            if not path.is_file() or path.stat().st_size <= 1024:
                raise RuntimeError("сервис не прислал аудио")
        except Exception as exc:
            logger.debug("Речь: {} не смог — {}", engine, exc)
            try:
                if path.is_file() and path.stat().st_size <= 1024:
                    path.unlink(missing_ok=True)
            except OSError:                   # файл ещё держит поток синтеза
                pass
            raise RuntimeError(theme.TTS_NO_NET.format(name=short_name(engine))) from exc
        return path

    @staticmethod
    def _lang(phrase: str) -> str:
        """Язык фразы: кириллица → ru, иначе en."""
        return "ru" if _CYRILLIC.search(phrase) else "en"

    def _edge_save(self, phrase: str, path: Path) -> None:
        """Онлайн-способ: нейроголос Microsoft через edge-tts (mp3)."""
        import asyncio

        import edge_tts

        voice = EDGE_VOICES[self._lang(phrase)]
        asyncio.run(edge_tts.Communicate(phrase, voice).save(str(path)))

    def _gtts_save(self, phrase: str, path: Path) -> None:
        """Онлайн-способ: Google Translate TTS через gTTS (mp3)."""
        from gtts import gTTS

        gTTS(text=phrase, lang=self._lang(phrase)).save(str(path))

    # ------------------------------------------------------------ вывод звука
    def _play(self, path: Path) -> bool:
        """Вывести готовый файл выбранным способом, с запасным путём.

        ``winsound`` играет только wav, поэтому mp3 сетевых способов уходит
        на MCI; если выбранный путь не смог — пробуем следующий, а не молчим.
        """
        if not path.is_file() or path.stat().st_size <= 1024:
            return False
        order = {
            "winsound": (self._play_winsound, self._play_mci),
            "mci": (self._play_mci, self._play_winsound),
            "soundplayer": (self._play_soundplayer, self._play_mci),
        }.get(self._playback, (self._play_mci,))
        for method in order:
            try:
                if method(path):
                    return True
            except Exception:                 # noqa: BLE001
                continue
        return False

    @staticmethod
    def _play_winsound(path: Path) -> bool:
        """winsound.PlaySound: только wav, синхронно, без внешних процессов."""
        if path.suffix.lower() != ".wav":
            return False
        try:
            import winsound
        except ImportError:
            return False
        winsound.PlaySound(str(path), winsound.SND_FILENAME)
        return True

    @staticmethod
    def _play_mci(path: Path) -> bool:
        """MCI через winmm: единственный путь, который играет и mp3, и wav."""
        try:
            import ctypes

            winmm = ctypes.WinDLL("winmm")
        except Exception:                     # noqa: BLE001
            return False
        kind = "waveaudio" if path.suffix.lower() == ".wav" else "mpegvideo"
        alias = "mathplot_tts"
        winmm.mciSendStringW(f"close {alias}", None, 0, None)
        err = winmm.mciSendStringW(f'open "{path}" type {kind} alias {alias}', None, 0, None)
        if err != 0:
            return False
        try:
            err = winmm.mciSendStringW(f"play {alias} wait", None, 0, None)
        finally:
            winmm.mciSendStringW(f"close {alias}", None, 0, None)
        return err == 0

    @staticmethod
    def _play_soundplayer(path: Path) -> bool:
        """PowerShell/.NET SoundPlayer: wav без winsound, через отдельный процесс."""
        if path.suffix.lower() != ".wav":
            return False
        escaped = str(path).replace("'", "''")
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"(New-Object Media.SoundPlayer '{escaped}').PlaySync()"],
            capture_output=True, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return completed.returncode == 0

    def _say_direct(self, phrase: str) -> None:
        """Запасной путь: если wav не записался — говорим напрямую движком."""
        failed: list[BaseException] = []

        def work() -> None:
            try:
                self._init_com()
                import pyttsx3

                engine = pyttsx3.init()
                self._pick_voice(engine, phrase)
                engine.say(phrase)
                engine.runAndWait()
            except BaseException as exc:      # noqa: BLE001
                failed.append(exc)

        thread = threading.Thread(target=work, name="tts-say", daemon=True)
        thread.start()
        thread.join(SYNTH_TIMEOUT)
        if thread.is_alive():
            raise TimeoutError(f"речь не ответила за {SYNTH_TIMEOUT:.0f} с")
        if failed:
            raise failed[0]
