@echo off
setlocal
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\pythonw.exe"
if exist "%runtime%" (
  start "" /D "%TEMP%" "%runtime%" -I -B "%~dp0tray.pyw"
) else (
  start "" /D "%TEMP%" pythonw.exe -I -B "%~dp0tray.pyw"
)
