@echo off
setlocal
set "PY=%LOCALAPPDATA%\IsegyeHistoryRepairLocal\.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Run Setup.cmd first.
  exit /b 2
)
"%PY%" -X utf8 -B "%~dp0..\..\scripts\test_history_local_offline.py" %*
exit /b %ERRORLEVEL%
