#!/usr/bin/env bash
# ═══ setup.sh ═══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : поднимает окружение в WSL/Linux/macOS: находит Python 3.10+,
#              создаёт .venv, ставит зависимости, проверяет импорты
# ЗАВИСИТ ОТ : python3 + venv (в Debian/Ubuntu — пакет python3-venv)
# ИСПОЛЬЗУЮТ  : человек из терминала, start.sh
# ──────────────────────────────────────────────────────────────────────
# Запуск:
#   bash setup.sh              # создать/переиспользовать .venv
#   bash setup.sh --force      # пересоздать .venv с нуля
#   bash setup.sh --skip-deps  # только окружение, без установки пакетов
#   bash setup.sh --interactive # ещё и plotly/bokeh/altair (браузерные графики)
#   bash setup.sh --python /usr/bin/python3.12
# ──────────────────────────────────────────────────────────────────────
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VENV="$ROOT/.venv"
VENV_PY="$VENV/bin/python"        # Linux/macOS/WSL; для git-bash подставится ниже
FORCE=0
SKIP_DEPS=0
INTERACTIVE=0
BASE_PY=""

while [ $# -gt 0 ]; do
  case "$1" in
    --force)      FORCE=1 ;;
    --skip-deps)  SKIP_DEPS=1 ;;
  --interactive) INTERACTIVE=1 ;;
    --python)     shift; BASE_PY="${1:-}" ;;
    -h|--help)    sed -n '2,20p' "$0"; exit 0 ;;
    *)            echo "Неизвестный ключ: $1 (см. --help)" >&2; exit 2 ;;
  esac
  shift
done

say()  { printf '\033[36m[setup]\033[0m %s\n' "$*"; }
ok()   { printf '\033[32m  [ok]  \033[0m %s\n' "$*"; }
warn() { printf '\033[33m  [warn]\033[0m %s\n' "$*"; }
die()  { printf '\033[31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

# ── 1. интерпретатор ──────────────────────────────────────────────────
py_ok() {
  "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null
}

if [ -n "$BASE_PY" ]; then
  command -v "$BASE_PY" >/dev/null 2>&1 || die "не найден интерпретатор: $BASE_PY"
  py_ok "$BASE_PY" || die "$BASE_PY старее 3.10"
  PY="$BASE_PY"
else
  PY=""
  for cand in python3.13 python3.12 python3.11 python3.10 python3 python; do
    if command -v "$cand" >/dev/null 2>&1 && py_ok "$cand"; then PY="$cand"; break; fi
  done
  [ -n "$PY" ] || die "не найден Python 3.10+. Поставьте: sudo apt install python3 python3-venv"
fi

say "Python: $("$PY" -c 'import sys;print(sys.version.split()[0], sys.executable)')"

# ── 2. venv ───────────────────────────────────────────────────────────
if [ "$FORCE" -eq 1 ] && [ -d "$VENV" ]; then
  say "Пересоздаю .venv (--force)"
  rm -rf "$VENV"
fi

if [ ! -x "$VENV_PY" ] && [ ! -x "$VENV/Scripts/python.exe" ]; then
  say "Создаю .venv"
  if ! "$PY" -m venv "$VENV" 2>/tmp/venv_err.txt; then
    warn "$(tail -n 3 /tmp/venv_err.txt)"
    die "venv не создался. Debian/Ubuntu: sudo apt install python3-venv python3-pip"
  fi
  ok ".venv создан"
else
  ok ".venv уже есть — переиспользую"
fi

# Раскладка venv: bin/python3 в Linux, Scripts/python.exe на Windows.
if [ ! -x "$VENV_PY" ] && [ -x "$VENV/Scripts/python.exe" ]; then
  VENV_PY="$VENV/Scripts/python.exe"
fi
[ -x "$VENV_PY" ] || die "в .venv нет интерпретатора — удалите папку и запустите снова"

# ── 3. зависимости ────────────────────────────────────────────────────
if [ "$SKIP_DEPS" -eq 0 ]; then
  say "Обновляю pip"
  "$VENV_PY" -m pip install --quiet --upgrade pip wheel

  say "Ставлю requirements.txt (это может занять пару минут)"
  if ! "$VENV_PY" -m pip install --quiet -r requirements.txt; then
    warn "Полный набор не встал — доставляю ядро"
    "$VENV_PY" -m pip install --quiet numpy matplotlib psutil loguru \
      || die "зависимости не установились; смотрите вывод выше"
    warn "PyQt6/wxPython пропущены: на Linux для wxPython нужны GTK-заголовки"
  fi

  # Интерактив (plotly/bokeh/altair) — отдельный файл и отдельный флаг.
  if [ "$INTERACTIVE" -eq 1 ]; then
    say "Ставлю requirements-interactive.txt (plotly, bokeh, altair, ~90 МБ)"
    "$VENV_PY" -m pip install --quiet -r requirements-interactive.txt \
      || warn "интерактив не встал: браузерные графики будут недоступны"
  fi
  ok "зависимости установлены"
else
  warn "установка пакетов пропущена (--skip-deps)"
fi

# ── 4. проверка ───────────────────────────────────────────────────────
say "Проверяю импорты"
"$VENV_PY" - <<'PY'
import sys
rows = []
for name in ("numpy", "matplotlib", "psutil", "loguru", "plotly", "bokeh", "altair"):
    try:
        mod = __import__(name)
        rows.append((name, getattr(mod, "__version__", "?"), True))
    except Exception:
        rows.append((name, "-", False))
for name, version, good in rows:
    print(f"  [{'ok' if good else '--'}]  {name:<12} {version}")
print(f"\n  Python {sys.version.split()[0]}")
if not all(r[2] for r in rows):
    raise SystemExit(1)
PY

# Речь: pyttsx3 необязателен — без него окно живёт, просто кнопка TTS
# отвечает подсказкой в журнале (та же логика, что у plotly).
if "$VENV_PY" -c 'import pyttsx3' 2>/dev/null; then
  ok "pyttsx3 доступен (озвучка работает)"
else
  warn "pyttsx3 нет: кнопка озвучки будет недоступна (ставится из requirements.txt)"
fi

# tkinter есть не всегда: без него GUI-окна не запустятся, но CLI работает
if "$VENV_PY" -c 'import tkinter' 2>/dev/null; then
  ok "tkinter доступен"
else
  warn "tkinter нет: sudo apt install python3-tk (CLI-режимы работают и без него)"
fi

echo
say "Готово. Запуск:"
echo "    $VENV_PY run.py                # лаунчер"
echo "    $VENV_PY run.py --dashboard    # три графика в одном окне"
echo "    $VENV_PY run.py --ml-compare   # сравнение с эталоном"
echo
say "WSL: окна требуют WSLg (Windows 11) или X-сервера; без них используйте --interactive и --ml-compare"
