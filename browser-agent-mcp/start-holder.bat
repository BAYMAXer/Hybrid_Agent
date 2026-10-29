@echo off
rem Browser Agent MCP 持有实例启动器（计划任务/开机自启用）
rem 已有健康实例时不重复拉起（新实例也会通过 takeover 机制接管旧实例，双保险）
set BAGENT_WS_PORT=17902
set BROWSER_AGENT_EXT_DIR=D:/MCP_SERVER_SF/browser-agent-0.15.76-flat

rem 端口已被同类占用则不重复启动（whoami 是 browser-agent-mcp 才算同类）
powershell -NoProfile -Command "try { $h = Invoke-RestMethod -Uri http://127.0.0.1:17902/__agent_mcp_whoami -TimeoutSec 2; if ($h.name -eq 'browser-agent-mcp') { exit 0 } } catch {}; exit 1" >nul 2>&1
if %ERRORLEVEL%==0 (
  echo holder already running, skip
  exit /b 0
)

start "" /min cmd /c ""D:\node-v21.7.1-win-x64\node.exe" "D:\MCP_SERVER_SF\browser-agent-mcp\browser-agent-mcp.mjs" 2> "D:\MCP_SERVER_SF\browser-agent-mcp\holder.log""
