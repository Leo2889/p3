# Архитектура: имя модуля = его работа

Главное правило проекта: **чтобы понять, что делает файл, не нужно знать, где он
лежит**. Все модули лежат в одной папке, имя каждого — это глагол-действие или
предмет, за который он отвечает. Папок с «ядром» и «приложениями» больше нет:
деление на уровни видно по самим именам (`chart_*`, `session_*`, `ui_*`).

Три уровня, и это единственная иерархия, которая осталась:

| Уровень | Что это | Модули |
|---|---|---|
| **Данные и логика** | ничего не знают про окна, работают в консоли | `chart_data`, `chart_model`, `chart_render`, `memory_probe`, `session_diagnostics`, `session_files`, `session_controller`, `signals`, `comparison_report` |
| **Показ** | рисуют и реагируют на мышь | `ui_launcher`, `ui_tk`, `ui_qt`, `ui_wx`, `chart_interactive`, `chart_plotly`, `chart_bokeh`, `chart_altair`, `theme` |
| **Обвязка** | запуск, окружение, журнал, инструменты | `run`, `app_registry`, `cli_options`, `logging_setup`, `module_reloader`, `setup.ps1`, `setup.cmd`, `start.cmd`, `tools/*` |

## Карта модулей

Читать сверху вниз: каждый следующий знает только тех, кто выше.

| Модуль | Что делает | Опирается на |
|---|---|---|
| `chart_data` | генерирует ряды Random / Meander / Saw, хранит число точек и подписи типов | numpy |
| `chart_model` | держит данные и окно зума; считает пределы осей так, что линия не может выйти за рамку | `chart_data`, `signals` |
| `chart_render` | включает клиппинг matplotlib, численно проверяет кадр, оформляет оси | numpy, matplotlib |
| `memory_probe` | снимает RSS/RAM процесса и считает тренд утечки в МБ/час по хвосту сессии | psutil |
| `session_diagnostics` | копит события, тайминги кадров, собирает текст отчёта и вердикт | `signals`, `logging_setup` |
| `session_files` | пишет CSV с замерами, JSON-сводку и TXT-отчёт | `memory_probe` |
| `session_controller` | единственное место, где модель, метрики и окно связаны в одну сессию | `chart_model`, `memory_probe`, `session_diagnostics`, `session_files` |
| `signals` | своя шина «сигнал/слот», чтобы логика не зависела от Qt/Tk/wx | — |
| `comparison_report` | строит сводную таблицу по трём сессиям и пишет `comparison.md` | — |
| `theme` | палитра, подписи, DPI-режим Windows — одинаковый вид всех окон | — |
| `cli_options` | общие ключи командной строки трёх окон | `chart_data` |
| `chart_plotly` | интерактивный график plotly: колесо = зум, рамка = выделение, панель инструментов | plotly |
| `chart_bokeh` | интерактивный график bokeh: колесо = зум, протяжка = пан, рамка = зум в область | bokeh |
| `chart_altair` | интерактив на Vega-Lite: протяжка = пан, Shift+протяжка = рамка (колесо не поддерживается) | altair |
| `chart_interactive` | фасад над тремя библиотеками: выбрать, отрисовать HTML, открыть браузер | три `chart_*` выше (ленивый импорт) |
| `module_reloader` | выгружает модуль из памяти целиком, собирает мусор, импортирует заново, меряет RSS | `logging_setup` |
| `logging_setup` | одна настройка loguru: консоль, файл с ротацией, мост из stdlib `logging`, sink'и для окон | loguru |
| `ui_tk` | окно №1: Tkinter + `FigureCanvasTkAgg`, рамка через `place` | `session_controller`, `chart_render` |
| `ui_qt` | окно №2: PyQt6 + `FigureCanvasQTAgg`, нативные сигналы | `session_controller`, `chart_render` |
| `ui_wx` | окно №3: wxPython + `FigureCanvasWxAgg`, sizer-раскладка | `session_controller`, `chart_render` |
| `ui_launcher` | лаунчер: три окна, интерактивный график, кнопка горячей перезагрузки | `app_registry`, `chart_interactive`, `module_reloader`, `logging_setup` |
| `app_registry` | метаданные приложений и сборка команды их запуска | `chart_data` |
| `run` | точка входа: лаунчер, `--app`, `--interactive`, `--reload`, `--compare` | `app_registry`, `comparison_report`, `ui_launcher` |
| `tools/smoke_test` | 10 быстрых проверок ядра и окон | `chart_model`, `session_controller`, … |
| `tools/soak_test` | headless-прогон кадрового конвейера на Agg | `session_controller` |
| `tools/interactive_check` | проверяет, что все три интерактивные библиотеки рисуют HTML | `chart_interactive` |
| `setup.ps1` + `setup.cmd` | находят Python, создают `.venv`, ставят зависимости, проверяют импорты | python.org Python 3.10+ |
| `start.cmd` | запускает проект, поднимая окружение, если `.venv` нет | `setup.ps1`, `run.py` |

## Путь одного кадра

```
кнопка «Показать график»
        ↓ сигнал
session_controller.show_graph()
        ↓
chart_model.generate()  ── новый массив ──►  chart_model.payload()
        ↓                                        (видимый срез + xlim/ylim)
render_request(payload)
        ↓
ui_tk / ui_qt / ui_wx: line.set_data → set_xlim/ylim → draw()
        ↓
chart_render.check_bounds()  ── 0 нарушений ──►  session_diagnostics.track_render()
        ↓
session_controller.tick() раз в секунду → memory_probe.sample()
        ↓
панель окна + logs/*.csv + logs/app_YYYY-MM-DD.log
```

## Где что менять

| Хочу изменить | Иду в |
|---|---|
| форму графиков Random/Meander/Saw | `chart_data` |
| поведение зума (шаг, минимум точек) | `chart_model` |
| цвет, шрифт, рамку, подписи | `theme` |
| пороги «утечка / норма» в отчёте | `session_diagnostics` (константы в начале файла) |
| набор колонок в CSV | `session_files` |
| вид панели и кнопок в конкретном окне | `ui_tk` / `ui_qt` / `ui_wx` |
| состав лаунчера | `ui_launcher` |
| формат и адреса логов | `logging_setup` |
| что именно выгружается при перезагрузке | `module_reloader` |
| оформление интерактивного графика | соответствующий `chart_plotly` / `chart_bokeh` / `chart_altair` |

## Как устроена горячая перезагрузка

`importlib.reload()` не выгружает модуль: старый объект остаётся в `sys.modules`
вместе со всем, что держал. `module_reloader` делает иначе:

1. запоминает `id()` текущего объекта и список его подмодулей;
2. удаляет их из `sys.modules`;
3. вызывает `gc.collect()`;
4. импортирует заново и проверяет, что появился **новый** объект и что у него
   есть обязательный `render`;
5. считает RSS до и после, пишет всё в loguru.

Честное ограничение: `gc` освободит только то, на что не осталось ссылок. Если
кто-то держит модуль в атрибуте, старая версия останется жить — `ReloadResult`
возвращает список таких держателей (`stale_refs`), а не делает вид, что память
освободилась. Поэтому фасад `chart_interactive` не хранит объекты библиотек, а
каждый раз берёт их через `importlib.import_module`.

## Три адреса одного сообщения

`logging_setup` настраивает loguru один раз на процесс:

```
logger.info("...")  ─┬─► консоль (stdout, цветной короткий формат)
                     ├─► logs/app_YYYY-MM-DD.log (ротация 10 МБ, 7 файлов)
                     └─► панель диагностики окна (sink-функция, если подключена)
```

События сессии (`«Клиппинг нарушен»`, `«Достигнут максимальный зум»`) идут через
`session_diagnostics.note()`, который дополнительно вызывает `log_event()`,
поэтому история сессии остаётся в файле даже если окно закрыли.

## Новые модули (итерация 2)

| Модуль | Что делает | От кого зависит |
|---|---|---|
| `chart_data` | генераторы + `GrowingSeries`: буфер фиксированной ёмкости, дописывание в хвост | numpy |
| `signal_ml` | сравнение с эталоном: lag, corr, RMSE, DTW, аномалии, score | numpy (scikit-learn — опционально) |
| `ui_dashboard` | окно с тремя графиками; селекторы типа и библиотеки | chart_model, chart_interactive, module_reloader |
| `setup.sh` | окружение в WSL/Linux: поиск Python, venv, зависимости, проверки | python3 + venv |

### Рост данных: почему отдельный класс

`GrowingSeries` — единственное место, где решается «сколько точек и куда писать»:

* `reset()` — стартовый отрезок ровно `n` точек (как раньше);
* `append(0.07)` — дописать 7% в свободный хвост буфера;
* `x_view()` / `y_view()` — срезы-виды для matplotlib, без копирования.

`PlotModel` не хранит собственных массивов: `self._x` и `self._y` — это виды
на буфер серии, обновляемые в `_sync_views()`. Поэтому `generate()` и
`advance()` отличаются только тем, что первый перезапускает серию, а второй
дописывает точки.

Проверки (`tools/growth_check.py`): старые точки не меняются, шаг по X
постоянный, стык без разрыва (для пилы — сверка с фазовой формулой), все точки
внутри пределов после 6 шагов зума, предел ёмкости, адрес буфера не меняется.
