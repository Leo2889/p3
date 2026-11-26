# ═══ logging_setup.py ═══════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : единая настройка loguru: цветная консоль, файл с ротацией,
#              перехват стандартного logging (matplotlib, PIL, urllib3)
# ЗАВИСИТ ОТ : loguru
# ИСПОЛЬЗУЮТ  : run.py, ui_launcher, ui_tk, ui_qt, ui_wx, module_reloader
# ──────────────────────────────────────────────────────────────────────
"""Логирование через loguru — одна настройка на весь процесс.

Зачем свой модуль, а не `logger.add()` в каждом файле: приложений четыре
(лаунчер и три окна), каждое живёт отдельным процессом. Настройка должна
быть одинаковой и идемпотентной — повторный вызов не плодит дубли sink'ов.

Что получается после ``setup()``:

* консоль — короткий цветной формат ``12:00:01.123 | INFO  | сообщение``;
* файл ``logs/app_YYYY-MM-DD.log`` — подробный формат с модулем и строкой,
  ротация по 10 МБ, хранится 7 файлов;
* стандартный ``logging`` перехвачен, поэтому «чужие» библиотеки пишут
  в тот же файл, а не в пустоту.

В GUI дополнительно подключается sink-функция (см. ``add_sink``): строки
попадают в панель диагностики окна, не дублируя запись в файл.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from loguru import logger

#: Уровни проекта → уровни loguru. В отчётах живут «OK» и «WARN»,
#: у loguru такого деления нет, поэтому переводим явно.
LEVEL_MAP = {
    "OK": "SUCCESS",
    "INFO": "INFO",
    "WARN": "WARNING",
    "ERROR": "ERROR",
    "DEBUG": "DEBUG",
}

CONSOLE_FORMAT = (
    "<green>{time:HH:mm:ss.SSS}</green> | <level>{level: <7}</level> | "
    "<cyan>{name}</cyan> - <level>{message}</level>"
)
FILE_FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | {name}:{function}:{line} | {message}"
)

_configured = False
#: sink'и GUI: id в loguru → функция. Нужны, чтобы отключать их при закрытии окна.
_gui_sinks: dict[int, str] = {}


class InterceptHandler(logging.Handler):
    """Переводит записи стандартного logging в loguru."""

    def emit(self, record: logging.LogRecord) -> None:  # pragma: no cover - тонкая обвязка
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def setup(
    log_dir: str | Path = "logs",
    level: str = "INFO",
    *,
    console: bool = True,
    file: bool = True,
    colorize: bool | None = None,
) -> "logger.__class__":
    """Настраивает loguru. Идемпотентно: второй вызов меняет только уровень."""
    global _configured

    logger.remove()
    if console:
        # Пишем в stdout, а не в stderr: в PowerShell 5.1 любой вывод в stderr
        # от нативного процесса показывается как NativeCommandError, и обычный
        # INFO-лог выглядит как падение скрипта.
        logger.add(
            sys.stdout,
            level=level.upper(),
            format=CONSOLE_FORMAT,
            colorize=sys.stdout.isatty() if colorize is None else colorize,
            backtrace=False,
            diagnose=False,
        )
    if file:
        path = Path(log_dir)
        path.mkdir(parents=True, exist_ok=True)
        logger.add(
            path / "app_{time:YYYY-MM-DD}.log",
            level="DEBUG",
            format=FILE_FORMAT,
            rotation="10 MB",
            retention=7,
            encoding="utf-8",
            enqueue=True,
            backtrace=True,
            diagnose=False,
        )

    logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)
    for noisy in ("matplotlib", "PIL", "urllib3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _configured = True
    logger.debug("loguru настроен: уровень {}, каталог {}", level.upper(), log_dir)
    return logger


def is_configured() -> bool:
    return _configured


def add_sink(sink, *, level: str = "INFO", name: str = "gui") -> int:
    """Подключает sink-функцию (панель диагностики в окне).

    Возвращает id, который нужно передать в :func:`remove_sink` при закрытии
    окна, иначе loguru будет писать в уже уничтоженный виджет.
    """
    sink_id = logger.add(sink, level=level.upper(), format="{message}", colorize=False)
    _gui_sinks[sink_id] = name
    return sink_id


def remove_sink(sink_id: int | None) -> None:
    if sink_id is None:
        return
    try:
        logger.remove(sink_id)
    except ValueError:
        pass
    _gui_sinks.pop(sink_id, None)


def log_event(level: str, message: str) -> None:
    """Пишет событие проекта («OK»/«WARN»/…) в loguru нужным уровнем."""
    logger.log(LEVEL_MAP.get(level.upper(), "INFO"), message)


#: Готовый логгер для ``from logging_setup import log``.
log = logger
