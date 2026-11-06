@echo off
setlocal
rem Optional standalone MCP holder. Normal installs use the MCP client.
rem The holder inherits its launching environment, not the client's private JSON.
if not defined BAGENT_WS_PORT set "BAGENT_WS_PORT=17902"
if not defined BROWSER_AGENT_EXT_DIR set "BROWSER_AGENT_EXT_DIR=%~dp0..\browser-agent-flat"
for %%V in (BAGENT_DECISION_URL BAGENT_DECISION_HW_APPKEY BAGENT_DECISION_HW_ID BAGENT_GROUNDING_URL BAGENT_VERIFICATION_URL BAGENT_CLOUD_AUTHORIZATION BAGENT_CLOUD_HW_APPKEY BAGENT_CLOUD_HW_ID) do (
  if not defined %%V (
    echo Missing %%V. Configure the launching environment or start the service through your MCP client.
    exit /b 1
  )
)
where node >nul 2>nul
if errorlevel 1 (
  echo Node.js is required on PATH.
  exit /b 1
)
powershell -NoProfile -Command "try { $h = Invoke-RestMethod -Uri ('http://127.0.0.1:' + $env:BAGENT_WS_PORT + '/__agent_mcp_whoami') -TimeoutSec 2; if ($h.name -eq 'browser-agent-mcp') { exit 0 } } catch {}; exit 1" >nul 2>&1
if not errorlevel 1 (
  echo An MCP service is already listening.
  exit /b 0
)
rem Keep STDIN open for the lifetime of the holder.
node "%~dp0browser-agent-mcp.mjs" 2>>"%~dp0holder.log"
