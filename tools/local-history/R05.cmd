@echo off
setlocal
set "ROOT=%~dp0..\.."
set "PY=%LOCALAPPDATA%\IsegyeHistoryRepairLocal\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Run tools\local-history\Setup.cmd first. No hosting connection was attempted.
  exit /b 2
)
"%PY%" -X utf8 -B "%ROOT%\scripts\album_history_local.py" %*
exit /b %ERRORLEVEL%
