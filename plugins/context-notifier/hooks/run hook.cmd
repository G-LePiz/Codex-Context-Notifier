@echo off
setlocal
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%runtime%" (
  "%runtime%" -I -B "%~dp0notify.py"
) else (
  python -I -B "%~dp0notify.py"
)
exit /b %errorlevel%
