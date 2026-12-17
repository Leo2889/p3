# ═══ setup.ps1 ══════════════════════════════════════════════════════════
# ЧТО ДЕЛАЕТ : поднимает окружение с нуля: находит Python, создаёт .venv,
#              ставит зависимости (ядро + GUI), проверяет импорты и печатает итог;
#              интерактив plotly/bokeh/altair — по флагу -Interactive
# ЗАВИСИТ ОТ : python.org Python 3.10+ (или py-лаунчер)
# ИСПОЛЬЗУЮТ  : человек, setup.cmd, start.cmd (при отсутствии .venv)
# ──────────────────────────────────────────────────────────────────────
# Запуск:  powershell -ExecutionPolicy Bypass -File setup.ps1
#          setup.cmd                      (то же самое двойным кликом)
#          powershell -File setup.ps1 -Force          # пересоздать .venv
#          powershell -File setup.ps1 -SkipDeps       # только создать окружение
#          powershell -File setup.ps1 -Python C:\Python312\python.exe
#          powershell -File setup.ps1 -Interactive   # + plotly/bokeh/altair (~90 МБ)
[CmdletBinding()]
param(
    [string]$Python = "",
    [switch]$Force,
    [switch]$SkipDeps,
    [switch]$Quiet,
    [switch]$Interactive
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$venvPath = Join-Path $root ".venv"
$venvPy = Join-Path $venvPath "Scripts\python.exe"
$requirements = Join-Path $root "requirements.txt"
$requirementsInteractive = Join-Path $root "requirements-interactive.txt"

function Say([string]$message, [string]$color = "Gray") {
    if (-not $Quiet) { Write-Host $message -ForegroundColor $color }
}

function Die([string]$message) {
    Write-Host ""
    Write-Host "ОШИБКА: $message" -ForegroundColor Red
    Write-Host "Подсказка: поставьте Python 3.12 с python.org — winget install Python.Python.3.12" -ForegroundColor Yellow
    exit 1
}

Say ""
Say "══ Matplotlib GUI Compare — подготовка окружения ══" "Cyan"
Say "папка проекта : $root"

# ---------------------------------------------------------------- 1. Python
function Test-Interpreter {
    param([string]$Exe, [string[]]$Pre = @())
    try {
        $out = & $Exe @Pre -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        $text = ($out | Out-String).Trim()
        $parts = $text.Split(".")
        if ($parts.Count -lt 2) { return $null }
        if ([int]$parts[0] -lt 3) { return $null }
        if ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10) { return $null }
        return $text
    } catch { return $null }
}

$baseExe = $null
$basePre = @()
$baseVersion = ""

if ($Python) {
    if (-not (Test-Path $Python)) { Die "не найден интерпретатор: $Python" }
    $baseVersion = Test-Interpreter -Exe $Python
    if (-not $baseVersion) { Die "указанный интерпретатор не подходит (нужен 3.10+): $Python" }
    $baseExe = $Python
    Say "интерпретатор: $Python (Python $baseVersion) — задан вручную" "Green"
} else {
    $candidates = @(
        @{ Exe = "py";     Pre = @("-3.12") },
        @{ Exe = "py";     Pre = @("-3") },
        @{ Exe = "python"; Pre = @() },
        @{ Exe = "python3";Pre = @() }
    )
    foreach ($candidate in $candidates) {
        $version = Test-Interpreter -Exe $candidate.Exe -Pre $candidate.Pre
        if ($version) {
            $baseExe = $candidate.Exe
            $basePre = $candidate.Pre
            $baseVersion = $version
            Say "интерпретатор: $($candidate.Exe) $($candidate.Pre -join ' ') → Python $version" "Green"
            break
        }
    }
    if (-not $baseExe) { Die "не найден рабочий Python 3.10+ (проверены py -3.12, py -3, python, python3)" }
}

# ---------------------------------------------------------------- 2. venv
if ($Force -and (Test-Path $venvPath)) {
    Say "пересоздаю окружение: удаляю .venv" "Yellow"
    Remove-Item -Recurse -Force $venvPath
}

if (Test-Path $venvPy) {
    $venvVersion = & $venvPy -c "import sys;print('%d.%d' % sys.version_info[:2])"
    Say "окружение    : .venv уже есть (Python $venvVersion) — переиспользую" "Green"
} else {
    Say "создаю .venv ..." "Gray"
    & $baseExe @basePre -m venv $venvPath
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) { Die "не удалось создать .venv" }
    Say "окружение    : .venv создан (Python $baseVersion)" "Green"
}

# tkinter проверяем отдельно: он нужен лаунчеру и Tkinter-окну,
# но не мешает запуску Qt/wx-вариантов.
$hasTk = $true
& $venvPy -c "import tkinter" 2>$null
if ($LASTEXITCODE -ne 0) {
    $hasTk = $false
    Say "внимание     : в этом Python нет tkinter — лаунчер и ui_tk не запустятся," "Yellow"
    Say "               остальное работает: run.py --app qt | --app wx | --interactive plotly" "Yellow"
}

# ---------------------------------------------------------------- 3. зависимости
if ($SkipDeps) {
    Say "зависимости  : пропущены (-SkipDeps)" "Yellow"
} else {
    Say "обновляю pip ..." "Gray"
    & $venvPy -m pip install --disable-pip-version-check --quiet --upgrade pip wheel
    if ($LASTEXITCODE -ne 0) { Say "pip не обновился — продолжаю с тем, что есть" "Yellow" }

    if (-not (Test-Path $requirements)) { Die "нет requirements.txt" }
    Say "ставлю зависимости из requirements.txt (первый раз это несколько минут) ..." "Gray"
    & $venvPy -m pip install --disable-pip-version-check -r $requirements
    if ($LASTEXITCODE -ne 0) {
        Say "полный набор не встал (обычно это PyQt6/wxPython) — ставлю ядро" "Yellow"
        & $venvPy -m pip install --disable-pip-version-check numpy matplotlib psutil loguru
        if ($LASTEXITCODE -ne 0) { Die "не удалось поставить даже базовые пакеты (проверьте интернет/прокси)" }
        Say "поставлено без PyQt6/wxPython: работают run.py --app tk и отчёты" "Yellow"
    }

    # Интерактив (plotly/bokeh/altair) — отдельный файл на ~90 МБ и один флаг.
    if ($Interactive) {
        if (-not (Test-Path $requirementsInteractive)) { Die "нет requirements-interactive.txt" }
        Say "ставлю интерактив из requirements-interactive.txt (plotly, bokeh, altair) ..." "Gray"
        & $venvPy -m pip install --disable-pip-version-check -r $requirementsInteractive
        if ($LASTEXITCODE -ne 0) {
            Say "интерактив не встал: графики в браузере будут недоступны, остальное работает" "Yellow"
        }
    }
}

# ---------------------------------------------------------------- 4. проверка
Say ""
Say "── проверка импортов ──" "Cyan"
$probe = @"
import importlib, sys
core = ["numpy", "matplotlib", "psutil", "loguru"]
interactive = ["plotly", "bokeh", "altair"]
gui = ["PyQt6", "wx"]
tts = ["pyttsx3"]
def row(label, names):
    for name in names:
        try:
            mod = importlib.import_module(name)
            version = getattr(mod, "__version__", "?")
            print(f"  [ok]   {label:12s} {name:10s} {version}")
        except Exception as exc:
            print(f"  [--]   {label:12s} {name:10s} {type(exc).__name__}")
print(f"Python {sys.version.split()[0]}  ({sys.executable})")
row("ядро", core)
row("интерактив", interactive)
row("GUI", gui)
row("речь", tts)
try:
    import tkinter
    print(f"  [ok]   GUI          tkinter    {tkinter.TkVersion}")
except Exception as exc:
    print(f"  [--]   GUI          tkinter    {type(exc).__name__}")
"@
$probePath = Join-Path $env:TEMP "gcompare_probe.py"
Set-Content -Path $probePath -Value $probe -Encoding UTF8
& $venvPy $probePath
Remove-Item $probePath -ErrorAction SilentlyContinue

# ---------------------------------------------------------------- 5. итог
Say ""
Say "── готово ──" "Cyan"
Say "  python run.py                  лаунчер (Tk)"
Say "  python run.py --interactive plotly   интерактив в браузере (нужен setup.ps1 -Interactive)"
Say "  python run.py --reload 10      10 циклов горячей перезагрузки"
Say "  python tools/smoke_test.py     проверки ядра"
Say "  start.cmd                      то же, но с автопоиском интерпретатора"
Say ""
exit 0
