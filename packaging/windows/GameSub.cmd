@echo off
setlocal
set "GAMESUB_CLI_ONLY=1"
if "%~1"=="" (
  "%~dp0runtime\python.exe" -X utf8 -m gamesub --help
  pause
  exit /b 0
)
"%~dp0runtime\python.exe" -X utf8 -m gamesub --db "%~dp0library.sqlite" --config "%~dp0engine.json" %*
exit /b %errorlevel%
