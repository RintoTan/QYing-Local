@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
title 清影 · 开发模式（热重载）
echo.
echo [提示] 运行期间请不要关闭这个窗口；关闭后清影服务会停止（网页里的解析和下载会用不了）。
echo.

if not exist ".venv\Scripts\python.exe" (
  echo.
  echo [缺少环境] 找不到 .venv\Scripts\python.exe
  echo 请先执行：python -m venv .venv ^&^& .venv\Scripts\python.exe -m pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" "qingying_dev.py"
echo.
pause
