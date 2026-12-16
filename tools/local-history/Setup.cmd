@echo off
setlocal
where py >nul 2>nul
if errorlevel 1 (
  echo Python 3.11 or later with the py launcher is required. No system setting was changed.
  exit /b 2
)
py -3 -X utf8 -B "%~dp0..\..\scripts\setup_history_local.py" %*
exit /b %ERRORLEVEL%
