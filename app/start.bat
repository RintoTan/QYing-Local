@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
title 清影 · 开发模式（源码 venv）

if not exist ".venv\Scripts\python.exe" (
  echo.
  echo [缺少环境] 找不到 .venv\Scripts\python.exe
  echo 请先执行：python -m venv .venv ^&^& .venv\Scripts\python.exe -m pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" "qingying_run.py"
echo.
pause
