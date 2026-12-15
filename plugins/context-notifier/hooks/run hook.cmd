@echo off
setlocal
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%runtime%" (
  "%runtime%" -I -S -B "%~dp0notify.py"
) else (
  python -I -S -B "%~dp0notify.py"
)
exit /b %errorlevel%
