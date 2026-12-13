@echo off
rem Digital Twin: double-click to start. First run creates .venv and installs packages.
setlocal
cd /d "%~dp0"
title Digital Twin

if exist ".venv\Scripts\python.exe" goto run

echo Ilk kurulum: Python sanal ortami olusturuluyor...
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY goto nopython
%PY% -m venv .venv
if errorlevel 1 goto nopython
if not exist ".venv\Scripts\python.exe" goto nopython

:run
".venv\Scripts\python.exe" scripts\launch.py %*
if errorlevel 1 pause
exit /b %errorlevel%

:nopython
echo.
echo Python 3.11 veya daha yenisi bulunamadi.
echo https://www.python.org/downloads/ adresinden kurun; kurulumda
echo "Add python.exe to PATH" kutusunu isaretleyin, sonra bu dosyayi tekrar calistirin.
echo.
pause
exit /b 1
