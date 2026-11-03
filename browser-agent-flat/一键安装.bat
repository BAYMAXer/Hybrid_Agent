@echo off
rem Browser Agent one-click setup (ASCII only: cmd decodes batch as GBK on zh-CN)
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] python not found in PATH. Install Python 3.10+ first.
  pause
  exit /b 1
)
python "%~dp0setup_all.py"
pause
