@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\desktop_launcher.ps1" %*
set "cira_result=%errorlevel%"
if not "%cira_result%"=="0" pause
exit /b %cira_result%
