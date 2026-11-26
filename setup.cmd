@echo off
rem ==========================================================================
rem  setup.cmd - one-click environment bootstrap (delegates to setup.ps1)
rem  usage:  setup.cmd                 create/reuse .venv and install deps
rem          setup.cmd -Force          recreate .venv from scratch
rem          setup.cmd -SkipDeps       only create the venv
rem ==========================================================================
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PS_EXE=powershell"
where pwsh >nul 2>nul
if not errorlevel 1 set "PS_EXE=pwsh"

%PS_EXE% -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
set "RC=%ERRORLEVEL%"

echo.
if "%RC%"=="0" (
  echo [setup] environment is ready.
) else (
  echo [setup] finished with errors, code %RC%.
)
if "%~1"=="" pause
exit /b %RC%
