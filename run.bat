@echo off
rem Start the whole RaaS application with one command (Windows).
rem
rem   run.bat              infrastructure in Docker; api, worker and web with hot reload
rem   run.bat --live       the web app uses the real API instead of demo data
rem   run.bat --no-infra   use the Postgres/Qdrant/Redis already configured in .env
rem   run.bat --docker     everything in containers
rem   run.bat stop         stop the infrastructure containers
rem   run.bat --help       all options
rem
rem All logic lives in scripts\run.py; uv runs it on the Python pinned in .python-version and
rem downloads that interpreter on first use.
setlocal
cd /d "%~dp0"

where uv >nul 2>nul
if errorlevel 1 (
  echo uv is required ^(it also installs the pinned Python^). Install it with: 1>&2
  echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex" 1>&2
  exit /b 1
)

set /p RAAS_PYTHON=<.python-version
uv run --no-project --python %RAAS_PYTHON% python scripts\run.py %*
exit /b %ERRORLEVEL%
