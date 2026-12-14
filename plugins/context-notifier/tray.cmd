@echo off
setlocal
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
if exist "%runtime%" (
  start "" "%runtime%" -I -B "%~dp0tray.pyw"
) else (
  start "" pythonw.exe -I -B "%~dp0tray.pyw"
)

