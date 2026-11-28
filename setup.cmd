@echo off
rem Oxifide-Assistant: установка двойным кликом (и из portable zip релиза).
rem Аргументы передаются в scripts\setup.ps1 (например: setup.cmd -Cpu -SkipXtts).
rem Для XTTS-v2 (лицензия Coqui CPML, только некоммерческое использование):
rem   setup.cmd -AgreeCpml
rem   или заранее задайте COQUI_TOS_AGREED=1
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup.ps1" %*
set "RC=%ERRORLEVEL%"
echo.
if not "%OXIFIDE_NO_PAUSE%"=="1" pause
exit /b %RC%
