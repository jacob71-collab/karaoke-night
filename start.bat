@echo off
setlocal
cd /d "%~dp0"
title Karaoke Night

rem ---- find Python (3.10 or newer) ----
set "PY="
for %%v in (3.12 3.13 3.14 3.11 3.10) do (
  if not defined PY (
    py -%%v -c "import sys" >nul 2>nul && set "PY=py -%%v"
  )
)
if not defined PY (
  python -c "import sys" >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo  Python isn't installed.
  echo  Install Python from https://www.python.org/downloads/
  echo  and tick "Add python.exe to PATH" during setup. Then double-click start.bat again.
  echo.
  pause
  exit /b 1
)

rem ---- first run: create a private Python environment ----
if not exist ".venv\Scripts\python.exe" (
  echo.
  echo  First run: setting up Karaoke Night.
  echo  This downloads about 1 GB and takes a few minutes. Later starts are quick.
  echo.
  %PY% -m venv .venv || goto :fail
)

:run
rem ---- install or update the libraries when the requirement lists change (also after an update) ----
set "NEEDS="
fc /b requirements.txt ".venv\requirements.txt" >nul 2>nul || set "NEEDS=1"
fc /b requirements-nodeps.txt ".venv\requirements-nodeps.txt" >nul 2>nul || set "NEEDS=1"
if defined NEEDS (
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
  ".venv\Scripts\python.exe" -m pip install --no-deps -r requirements-nodeps.txt || goto :fail
  copy /y requirements.txt ".venv\requirements.txt" >nul
  copy /y requirements-nodeps.txt ".venv\requirements-nodeps.txt" >nul
)

".venv\Scripts\python.exe" main.py %*
rem Exit code 3 = restart (after an in-app update)
if "%errorlevel%"=="3" goto run
if errorlevel 1 pause
exit /b 0

:fail
echo.
echo  Setup failed. Check the internet connection and run start.bat again.
echo  If it keeps failing, delete the .venv folder and try once more.
pause
exit /b 1
