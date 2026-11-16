@echo off
setlocal enableextensions
rem Start the Delphi agent dashboard (web UI + API) with one command.
rem Windows counterpart of start_dashboard.sh.

rem Always run from the folder this script lives in (the repo root).
cd /d "%~dp0"

if "%PORT%"=="" set "PORT=8000"
if "%DB%"=="" set "DB=data\batch.db"
set "URL=http://127.0.0.1:%PORT%"

echo ==^> Delphi agent dashboard

rem 1) Python side (the harness + the dashboard's FastAPI/uvicorn extra).
where uv >nul 2>nul
if errorlevel 1 (
  echo ERROR: 'uv' is not installed.>&2
  echo        Install it from https://docs.astral.sh/uv/ then run this again.>&2
  exit /b 1
)
echo ==^> Installing Python dependencies...
uv sync --extra dashboard
if errorlevel 1 exit /b 1

rem 2) Web UI - rebuild when missing or when src is newer than the last build (needs
rem    Node.js ^>= 22). PowerShell compares the timestamps; if it can't, the UI is rebuilt.
set "NEED_UI_BUILD=0"
if not exist "services\dashboard-ui\dist\index.html" set "NEED_UI_BUILD=1"
if "%NEED_UI_BUILD%"=="0" powershell -NoProfile -Command "$built = (Get-Item 'services\dashboard-ui\dist\index.html').LastWriteTime; if (Get-ChildItem 'services\dashboard-ui\src' -Recurse -File | Where-Object { $_.LastWriteTime -gt $built } | Select-Object -First 1) { exit 1 }" >nul 2>nul
if "%NEED_UI_BUILD%"=="0" if errorlevel 1 set "NEED_UI_BUILD=1"
if "%NEED_UI_BUILD%"=="1" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo WARNING: Node.js/npm not found - the visual UI can't be built.>&2
    echo          The API will still run at %URL%/api, but install Node ^>= 22 for the UI.>&2
  ) else (
    echo ==^> Building the web UI ^(~30s^)...
    pushd services\dashboard-ui
    call npm install
    call npm run build
    popd
  )
)

rem 3) Sidecar dependencies - the dashboard's Start sidecar button runs services\delphi-svc
rem    and refuses to start without node_modules. Reinstall when the lockfile is newer than the
rem    last install (e.g. after a pull that changed dependencies). PowerShell compares the
rem    timestamps; if it can't, dependencies are reinstalled. A failure only warns: the
rem    dashboard still opens, it just can't start the sidecar yet.
set "NEED_SVC_INSTALL=0"
if not exist "services\delphi-svc\node_modules" set "NEED_SVC_INSTALL=1"
if "%NEED_SVC_INSTALL%"=="0" powershell -NoProfile -Command "$lock = 'services\delphi-svc\package-lock.json'; $installed = 'services\delphi-svc\node_modules\.package-lock.json'; if (-not (Test-Path $installed) -or (Get-Item $lock).LastWriteTime -gt (Get-Item $installed).LastWriteTime) { exit 1 }" >nul 2>nul
if "%NEED_SVC_INSTALL%"=="0" if errorlevel 1 set "NEED_SVC_INSTALL=1"
if "%NEED_SVC_INSTALL%"=="1" (
  where npm >nul 2>nul
  if errorlevel 1 (
    echo WARNING: Node.js/npm not found - the sidecar can't be installed.>&2
    echo          Install Node ^>= 22, or the dashboard won't be able to start the sidecar.>&2
  ) else (
    echo ==^> Installing sidecar dependencies...
    pushd services\delphi-svc
    call npm install
    if errorlevel 1 echo WARNING: sidecar npm install failed - the dashboard can't start the sidecar until it succeeds.>&2
    popd
  )
)

rem 4) Load secrets from .env if present (lets the dashboard start the sidecar and
rem    launch agents). Each process only reads the variables it needs.
set "ENVFLAG="
if exist ".env" set "ENVFLAG=--env-file .env"

rem 5) Open the browser once the server is up (best-effort - ignored if unavailable).
start "" /min powershell -NoProfile -Command "Start-Sleep -Seconds 2; Start-Process '%URL%'" >nul 2>nul

echo.
echo ==^> Dashboard starting at:  %URL%
echo     (your browser should open automatically - press Ctrl+C here to stop)
echo.
uv run %ENVFLAG% --extra dashboard harness dashboard --db "%DB%" --port "%PORT%"
