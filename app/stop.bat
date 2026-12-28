@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo 找不到 .venv\Scripts\python.exe，无需停止。
  pause
  exit /b 0
)
".venv\Scripts\python.exe" "qingying_run.py" --stop
pause
