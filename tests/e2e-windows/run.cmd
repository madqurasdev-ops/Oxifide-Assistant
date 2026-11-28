@echo off
rem Oxifide e2e: один запуск на Windows. Двойной клик или: tests\e2e-windows\run.cmd [параметры run_all.ps1]
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run_all.ps1" %*
echo.
echo Отчёт: папка tests\e2e-windows\runs\ (последний run-*\report.md)
pause
