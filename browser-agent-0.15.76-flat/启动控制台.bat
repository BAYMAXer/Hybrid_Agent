@echo off
rem Browser Agent command bridge launcher (ASCII only: cmd decodes batch as GBK on zh-CN)
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] python not found in PATH. Install Python 3.10+ first.
  pause
  exit /b 1
)
python -c "import websockets" 2>nul
if errorlevel 1 (
  echo Installing dependency: websockets ...
  python -m pip install --quiet websockets
)
rem start daemon only if not already listening (double-bind breaks WS on Windows)
netstat -ano | findstr ":17901 .*LISTENING" >nul 2>nul
if errorlevel 1 (
  start "bagent-daemon" /min python bagent_daemon.py --port 17901 --ws-port 17902
  timeout /t 1 >nul
)
python bridge_console.py --start-daemon
if errorlevel 1 (
  echo.
  echo Console exited with an error. Check messages above.
  pause
)
