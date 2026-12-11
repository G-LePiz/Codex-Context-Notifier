@echo off
setlocal
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%runtime%" (
  "%runtime%" -I "%~dp0notify.py"
) else (
  python -I "%~dp0notify.py"
)
exit /b %errorlevel%
