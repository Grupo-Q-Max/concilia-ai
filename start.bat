@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=python"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"
if not exist ".venv\Scripts\python.exe" if exist "backend\.venv\Scripts\python.exe" set "PYTHON=backend\.venv\Scripts\python.exe"
"%PYTHON%" run_system.py %*
if errorlevel 1 pause
