# ═══ tts_budget.py ═══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : считает бюджет Flash для голосового банка (фразы / слова / дифоны)
# ЗАВИСИТ ОТ : только stdlib
# ИСПОЛЬЗУЮТ  : ui_tts, tools/tts_check.py
# ──────────────────────────────────────────────────────────────────────
"""Сколько Flash занимает голосовой банк для встраиваемого устройства.

Модель простая и проверяемая: размер = длительность × битрейт / 8. Всё
остальное — сколько единиц в банке и сколько длится одна единица — задаётся
таблицей вариантов ниже. Отсюда видно главную развилку:

* **фразы целиком** — банк закрыт: чего не записали, того не скажем;
* **слова + слоты** — фраза собирается по шаблону, банк в разы меньше;
* **морфемы (основа + окончание)** — ещё меньше, но стык внутри слова слышно;
* **дифоны** — любой текст, но самая дорогая разработка и самые капризные стыки.

Числа по умолчанию — оценка для набора «GNSS-навигатор + автодиагностика +
ответы GSM»: 310 уникальных фраз по 2 с. Это не замер, а расчёт: реальный
размер зависит от диктора, кодека и того, сколько на самом деле уникальных
фраз в прошивке.
"""

from __future__ import annotations

from dataclasses import dataclass

#: В килобайте 1024 байта — так размеры совпадают с тем, что показывает
#: проводник и таблица разделов флешки.
KB = 1024

#: Кодеки: подпись и битрейт в кбит/с. PCM16 при 16 кГц — 256 кбит/с.
CODECS: tuple[tuple[str, float], ...] = (
    ("PCM16 16 кГц", 256.0),
    ("IMA ADPCM 4 бит", 64.0),
    ("Opus 16 кбит/с", 16.0),
    ("Opus 12 кбит/с", 12.0),
    ("AMR-WB 12,65", 12.65),
    ("Codec2 3200", 3.2),
)

#: Кодеки, которые имеют смысл в таблице окна (иначе она не влезает по ширине).
MAIN_CODECS: tuple[str, ...] = ("IMA ADPCM 4 бит", "Opus 16 кбит/с", "Opus 12 кбит/с")


@dataclass(frozen=True)
class Variant:
    """Один способ собрать фразу и его банк единиц."""

    key: str
    title: str
    units: int
    unit_sec: float
    coverage: str
    note: str

    def seconds(self, scale: float = 1.0) -> float:
        """Сколько всего секунд аудио в банке."""
        return self.units * self.unit_sec * scale

    def size_kb(self, kbps: float, scale: float = 1.0) -> float:
        return size_kb(self.seconds(scale), kbps)


#: Четыре варианта из сравнения. ``coverage`` — что будет, если фразы нет в банке.
VARIANTS: tuple[Variant, ...] = (
    Variant(
        "phrases", "Записанные фразы", 310, 2.0,
        "0 — новой фразы не будет",
        "Закрытый набор: каждая новая фраза = новая запись и новая прошивка.",
    ),
    Variant(
        "words", "Слова + слоты", 240, 0.55,
        "шаблон + подстановка",
        "Фраза собирается из слов: «через {число} {единица} поверните…».",
    ),
    Variant(
        "morph", "Морфемы: основа + окончание", 170, 0.50,
        "все словоформы",
        "Дешевле слов, но ударение плавает: го́род → города́ слышно на стыке.",
    ),
    Variant(
        "diphones", "Дифоны (открытый словарь)", 2500, 0.110,
        "любой текст",
        "Универсально, но 16–24 недели разработки и комби-фильтрация на стыках.",
    ),
)

#: Дифоны появляются только при открытом словаре — это отдельная строка таблицы.
DEFAULT_PHRASES = 310
DEFAULT_PHRASE_SEC = 2.0

#: Оценка трудозатрат, недели (из сравнения вариантов).
EFFORT_WEEKS: dict[str, tuple[int, int]] = {
    "phrases": (2, 4),
    "words": (4, 6),
    "morph": (8, 10),
    "diphones": (16, 24),
}


def size_kb(seconds: float, kbps: float) -> float:
    """Размер в КБ: секунды × кбит/с ÷ 8."""
    if seconds <= 0 or kbps <= 0:
        return 0.0
    return seconds * kbps / 8.0


def size_mb(seconds: float, kbps: float) -> float:
    return size_kb(seconds, kbps) / KB


def fmt_kb(value: float) -> str:
    """КБ до мегабайта, дальше мегабайты — чтобы в таблице читалось."""
    if value >= KB:
        return f"{value / KB:.2f} МБ".replace(".", ",")
    return f"{value:.0f} КБ"


def fmt_num(value: float, digits: int = 1) -> str:
    """Число с запятой вместо точки — так принято в русской записи."""
    return f"{value:.{digits}f}".replace(".", ",")


def fmt_sec(seconds: float) -> str:
    """Секунды в минуты, если их больше 90."""
    if seconds >= 90:
        return f"{seconds / 60:.1f} мин".replace(".", ",")
    return f"{seconds:.0f} с"


def phrase_bank(phrases: int = DEFAULT_PHRASES,
                phrase_sec: float = DEFAULT_PHRASE_SEC) -> Variant:
    """Вариант «фразы целиком» с текущими числами из полей окна."""
    return Variant(
        "phrases", "Записанные фразы", int(phrases), float(phrase_sec),
        "0 — новой фразы не будет",
        "Закрытый набор: каждая новая фраза = новая запись и новая прошивка.",
    )


def variant(key: str, phrases: int = DEFAULT_PHRASES,
            phrase_sec: float = DEFAULT_PHRASE_SEC) -> Variant:
    """Вариант по ключу; у «фраз» числа берутся из аргументов."""
    if key == "phrases":
        return phrase_bank(phrases, phrase_sec)
    for item in VARIANTS:
        if item.key == key:
            return item
    raise KeyError(key)


def table(codec: str, phrases: int = DEFAULT_PHRASES,
          phrase_sec: float = DEFAULT_PHRASE_SEC) -> list[dict]:
    """Строки таблицы для одного кодека.

    Ключи: ``key``, ``title``, ``units``, ``audio``, ``size``, ``coverage``,
    ``effort`` — ровно то, что показывает окно.
    """
    kbps = dict(CODECS)[codec]
    rows = []
    for item in VARIANTS:
        spec = variant(item.key, phrases, phrase_sec)
        low, high = EFFORT_WEEKS[spec.key]
        rows.append({
            "key": spec.key,
            "title": spec.title,
            "units": spec.units,
            "audio": fmt_sec(spec.seconds()),
            "size": fmt_kb(spec.size_kb(kbps)),
            "size_kb": spec.size_kb(kbps),
            "coverage": spec.coverage,
            "effort": f"{low}–{high} нед.",
            "note": spec.note,
        })
    return rows


def hybrid_kb(kbps_name: str = "Opus 16 кбит/с",
              phrases: int = DEFAULT_PHRASES,
              phrase_sec: float = DEFAULT_PHRASE_SEC,
              gsm_phrases: int = 40, core_phrases: int = 20) -> float:
    """Рекомендованная конфигурация: GSM-фразы + частые фразы + слова.

    Слой 0 — готовые файлы для модема (он не умеет микшировать),
    слой 2 — самые частые цельные сообщения, слой 1 — словарь со слотами.
    """
    kbps = dict(CODECS)[kbps_name]
    words = variant("words", phrases, phrase_sec)
    return (gsm_phrases + core_phrases) * float(phrase_sec) * kbps / 8.0 + words.size_kb(kbps)


def cheapest(codec: str, phrases: int = DEFAULT_PHRASES,
             phrase_sec: float = DEFAULT_PHRASE_SEC) -> dict:
    """Самая дешёвая по Flash строка таблицы (для подписи в окне)."""
    rows = table(codec, phrases, phrase_sec)
    return min(rows, key=lambda row: row["size_kb"])


def recommendation(codec: str = "Opus 16 кбит/с",
                   phrases: int = DEFAULT_PHRASES,
                   phrase_sec: float = DEFAULT_PHRASE_SEC,
                   flash_kb: float = 1024.0) -> str:
    """Текст вывода под таблицей: что брать и почему."""
    kbps = dict(CODECS)[codec]
    rows = {row["key"]: row for row in table(codec, phrases, phrase_sec)}
    hybrid = hybrid_kb(codec, phrases, phrase_sec)
    fits = "влезает" if hybrid <= flash_kb else "не влезает"
    return (
        f"Для {phrases} фраз по {fmt_num(phrase_sec, 1)} с в {codec}: фразы целиком — "
        f"{rows['phrases']['size']}, слова со слотами — {rows['words']['size']}, "
        f"дифоны — {rows['diphones']['size']}.\n"
        f"Рекомендация: слова + слоты плюс готовые файлы для GSM-модема — "
        f"{fmt_kb(hybrid)} ({fits} в {fmt_kb(flash_kb)}). Дифоны дороже в разработке "
        f"и не дают выигрыша в размере, пока словарь фраз закрыт."
    )


def summary_line(codec: str = "Opus 16 кбит/с",
                 phrases: int = DEFAULT_PHRASES,
                 phrase_sec: float = DEFAULT_PHRASE_SEC) -> str:
    """Короткая строка для заголовка окна."""
    rows = {row["key"]: row for row in table(codec, phrases, phrase_sec)}
    return (f"{phrases} фраз · фразы {rows['phrases']['size']} · "
            f"слова {rows['words']['size']} · дифоны {rows['diphones']['size']}")
