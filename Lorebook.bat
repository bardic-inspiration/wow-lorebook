@echo off
rem WoW Lorebook launcher: double-click to set up, start, check and debug the companion.
rem The first run makes companion\.venv and installs the packages; later runs go straight to the menu.
rem Commands can follow the name, e.g. "Lorebook.bat start" (see README "Install and play").
setlocal
title WoW Lorebook
cd /d "%~dp0companion" || goto :fail
set "PYEXE=%~dp0companion\.venv\Scripts\python.exe"
if exist "%PYEXE%" goto :have_venv

echo First run: making a Python environment for the companion...
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY goto :no_python
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" || goto :old_python
%PY% -m venv .venv || goto :fail

:have_venv
"%PYEXE%" -c "import lorebook.wizard, PyQt6.QtWidgets, mss, numpy, PIL" >nul 2>nul && goto :run
echo Installing the companion's packages (this takes a minute or two)...
"%PYEXE%" -m pip install --upgrade pip >nul
"%PYEXE%" -m pip install -e ".[hotkeys]" || goto :fail

:run
"%PYEXE%" -m lorebook.wizard %*
if errorlevel 1 pause
exit /b

:no_python
echo Python 3.11 or newer isn't installed, or isn't on PATH.
echo Get it from https://www.python.org/downloads/ and tick "Add python.exe to PATH" in the installer.
pause
exit /b 1

:old_python
echo The Python on PATH is older than 3.11. Install Python 3.11 or newer from https://www.python.org/downloads/
pause
exit /b 1

:fail
echo Something went wrong; the lines above say what. Fix it and double-click Lorebook.bat again.
pause
exit /b 1
